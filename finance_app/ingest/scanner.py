# Copyright 2026 Rishin Kumar
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Scan the inbox, import every new file, and keep the ledger consistent.

For each new file (by SHA-256 content hash, so renamed copies are not
re-imported):

1. Parse it (PDF/CSV/Excel/OFX/QFX/QIF or manual YAML/JSON/CSV).
2. Identify the institution and account (creating the account if new).
3. Skip transactions already present (same account/date/amount/description,
   or a near-identical transaction from another source such as Plaid).
4. Categorize (learned rules first), detect refunds, and record balances.
5. Reconcile: opening balance + transactions must equal the closing balance.
6. Archive the original file encrypted in ``.vault/archive``.

After all files: match transfers between accounts (including credit-card
payments) so they are never counted as spending, then back up.

Edited files: when a file at the same place (folder + name) comes back with
different content, the earlier version's records are removed and the new
version is imported in their place, keeping manual category changes and notes.
``rescan_all`` rebuilds every file-derived record from the source files.

Provenance: every transaction, balance and holding records the file it came
from (``statement_id``) and where in it (``source_ref``).
"""
from __future__ import annotations

import hashlib
import logging
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from ..config import FOLDER_TYPE_HINTS, SUPPORTED_EXTENSIONS, DataPaths
from ..engine import categories as cat
from ..engine.categorize import categorize, infer_kind, normalize_merchant
from ..engine.models import LIABILITY_TYPES, TAX_TREATMENT_DEFAULTS, Txn
from ..engine.transactions import dedupe_key, find_cross_source_duplicate, pair_transfers, transfer_category_for
from ..storage.db import Store
from .common import ParsedStatement, last4_from_filename
from .manual import import_manual_file
from .ofx_qif import parse_ofx, parse_qif
from .pdf import parse_pdf
from .tabular import parse_tabular

log = logging.getLogger(__name__)

TYPE_LABELS = {'checking': 'Checking', 'savings': 'Savings', 'credit_card': 'Credit Card', 'brokerage': 'Brokerage',
               '401k': '401(k)', 'roth_ira': 'Roth IRA', 'traditional_ira': 'IRA', 'hsa': 'HSA', 'mortgage': 'Mortgage',
               'auto_loan': 'Auto Loan', 'student_loan': 'Student Loan', 'money_market': 'Money Market', 'loan': 'Loan',
               '529': '529 Plan', 'roth_401k': 'Roth 401(k)', 'heloc': 'HELOC', 'cd': 'CD'}


@dataclass
class FileResult:
    name: str
    folder: str
    status: str                 # imported | skipped | error
    message: str
    new_txns: int = 0
    duplicates: int = 0
    reconciled: bool | None = None


@dataclass
class ScanResult:
    files: list[FileResult] = field(default_factory=list)
    transfers_matched: int = 0
    edits_restored: int = 0      # rescan: manual category changes / notes re-applied
    accounts_removed: int = 0    # rescan: accounts whose only source file is gone

    @property
    def imported(self) -> list[FileResult]:
        return [f for f in self.files if f.status == 'imported']

    @property
    def errors(self) -> list[FileResult]:
        return [f for f in self.files if f.status == 'error']


def file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def inbox_files(paths: DataPaths) -> list[Path]:
    files = []
    for path in paths.inbox.rglob('*'):
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS and not path.name.startswith(('.', '~$')):
            files.append(path)
    # Manual data (profile, accounts) first: statements use it to attribute paychecks and match accounts.
    return sorted(files, key=lambda f: (f.relative_to(paths.inbox).parts[0] != 'Manual Data', str(f)))


@dataclass
class SourceFile:
    folder: str
    name: str
    data: bytes
    path: Path | None = None    # None: read back from the encrypted archive


def _inbox_sources(paths: DataPaths) -> list[SourceFile]:
    sources = []
    for path in inbox_files(paths):
        parts = path.relative_to(paths.inbox).parts
        sources.append(SourceFile(parts[0] if len(parts) > 1 else '', path.name, path.read_bytes(), path))
    return sources


def scan_inbox(store: Store, paths: DataPaths, progress=None) -> ScanResult:
    store.require('editor')
    return _import_sources(store, _inbox_sources(paths), progress)


def _import_sources(store: Store, sources: list[SourceFile], progress=None, rebuilding: bool = False,
                    edits: list[dict] | None = None) -> ScanResult:
    result = ScanResult()
    known = {r['file_hash']: r for r in store.rows('imported_files', 'file_hash')}
    # Earlier imported versions of each file, by place in the inbox.
    versions: dict[tuple[str, str], list[str]] = {}
    for r in known.values():
        if r['status'] == 'imported':
            versions.setdefault((r['folder'] or '', r['file_name']), []).append(r['file_hash'])
    seen: set[str] = set()
    with tempfile.TemporaryDirectory(prefix='finance-import-') as scratch:
        for index, src in enumerate(sources):
            if progress:
                progress(index, len(sources), src.name)
            digest = file_hash(src.data)
            previous = known.get(digest)
            if digest in seen or (previous and previous['status'] == 'imported'):
                result.files.append(FileResult(src.name, src.folder, 'skipped', 'Already imported.'))
                continue
            seen.add(digest)
            replaces = [h for h in versions.get((src.folder, src.name), []) if h != digest]
            path = src.path
            if path is None:  # an archived original: the parsers need a file with its real name
                path = Path(scratch) / f'{index}' / src.name
                path.parent.mkdir()
                path.write_bytes(src.data)
            try:
                outcome = import_file(store, path, src.folder, src.data, digest, replaces)
            except Exception as exc:  # report every failure; never stop the whole scan
                log.exception('Import failed for %s', src.name)
                outcome = FileResult(src.name, src.folder, 'error', str(exc) or exc.__class__.__name__)
            with store.tx() as conn:
                conn.execute('INSERT OR REPLACE INTO imported_files(file_hash, file_name, folder, imported_at, status, '
                             'message, kind) VALUES (?,?,?,?,?,?,?)',
                             (digest, src.name, src.folder, datetime.now().isoformat(timespec='seconds'), outcome.status,
                              outcome.message, Path(src.name).suffix.lower()))
            if outcome.status == 'imported':
                versions[(src.folder, src.name)] = [digest]
                if src.path is not None and store.get_setting('remove_originals_after_import'):
                    src.path.unlink(missing_ok=True)
            result.files.append(outcome)
    if edits:
        result.edits_restored = reapply_edits(store, edits)
    if result.imported or rebuilding:
        result.transfers_matched = reconcile_transfers(store)
        store.apply_retention()
        store.backup('rescan' if rebuilding else 'import')
    return result


def import_file(store: Store, path: Path, folder: str, data: bytes, digest: str,
                replaces: list[str] | tuple = ()) -> FileResult:
    """Import one file. ``replaces``: hashes of earlier versions of the same file,
    whose records are removed so edits and deletions in the file take effect."""
    suffix = path.suffix.lower()
    if folder == 'Manual Data' or suffix in ('.yaml', '.yml', '.json'):
        outcome = _import_manual(store, path, folder, data, digest)
        if replaces:
            # Manual entries are upserts, so the old version is dropped only after the new one
            # succeeded; what is left of it (balances no longer in the file) goes with it.
            forget_files(store, replaces)
            outcome.message = 'Replaced the earlier version of this file. ' + outcome.message
        return outcome
    hint = FOLDER_TYPE_HINTS.get(folder)
    if suffix in ('.csv', '.tsv', '.xlsx', '.xlsm', '.xls'):
        parsed = parse_tabular(path, hint)
    elif suffix in ('.ofx', '.qfx'):
        parsed = parse_ofx(path, hint)
    elif suffix == '.qif':
        parsed = parse_qif(path, hint)
    elif suffix == '.pdf':
        parsed = parse_pdf(path, hint)
    else:
        raise ValueError(f'Unsupported file type {suffix}')
    # Parsed without error: now it is safe to drop the earlier version.
    edits = forget_files(store, replaces) if replaces else []
    outcome = store_statement(store, parsed, path.name, folder, data, digest)
    if replaces:
        reapply_edits(store, edits)
        outcome.message = 'Replaced the earlier version of this file. ' + outcome.message
    return outcome


def _import_manual(store: Store, path: Path, folder: str, data: bytes, digest: str) -> FileResult:
    """Manual files get a ``statements`` row too, so every source file is listed in
    one place and balances read from it can point back to it."""
    with store.tx() as conn:
        statement_id = conn.execute(
            'INSERT INTO statements(file_hash, file_name, folder, file_type, txn_count, imported_at, status) '
            'VALUES (?,?,?,?,?,?,?)', (digest, path.name, folder, 'manual-' + path.suffix.lower().lstrip('.'), 0,
                                       datetime.now().isoformat(timespec='seconds'), 'imported')).lastrowid
    try:
        message = import_manual_file(store, path, statement_id)
    except Exception:
        with store.tx() as conn:
            conn.execute('DELETE FROM statements WHERE id = ?', (statement_id,))
        raise
    archive_name = store.archive_file(digest, data)
    with store.tx() as conn:
        conn.execute('UPDATE statements SET message = ?, archive_name = ? WHERE id = ?', (message, archive_name, statement_id))
    return FileResult(path.name, folder, 'imported', message)


# --------------------------------------------------------------------------- replacing & rebuilding
_EDIT_COLUMNS = ('category', 'kind', 'category_source', 'notes', 'review_flag')


def _drop_records(conn, txn_where: str, params: list, statement_ids: list[int]) -> list[dict]:
    """Delete file-derived records; return the user's edits to those transactions
    (manual categories, notes) keyed by dedupe key, to re-apply after re-import."""
    edits = [dict(r) for r in conn.execute(
        f'SELECT dedupe_key, {", ".join(_EDIT_COLUMNS)} FROM transactions WHERE ({txn_where}) '
        "AND (category_source = 'manual' OR IFNULL(notes, '') != '' OR review_flag IS NOT NULL)", params).fetchall()]
    groups = [r[0] for r in conn.execute(
        f'SELECT DISTINCT transfer_group FROM transactions WHERE ({txn_where}) AND transfer_group IS NOT NULL',
        params).fetchall()]
    conn.execute(f'DELETE FROM transactions WHERE {txn_where}', params)
    for group in groups:  # the other leg of a transfer may live in a file that stays
        conn.execute('UPDATE transactions SET transfer_group = NULL WHERE transfer_group = ?', (group,))
    if statement_ids:
        marks = ','.join('?' * len(statement_ids))
        for table in ('balances', 'holdings', 'investment_txns'):
            conn.execute(f'DELETE FROM {table} WHERE statement_id IN ({marks})', statement_ids)
        conn.execute(f'DELETE FROM statements WHERE id IN ({marks})', statement_ids)
    return edits


def forget_files(store: Store, hashes: list[str]) -> list[dict]:
    """Remove everything imported from these files (earlier versions of an edited file)."""
    marks = ','.join('?' * len(hashes))
    with store.tx() as conn:
        rows = conn.execute(f'SELECT id, archive_name FROM statements WHERE file_hash IN ({marks})', hashes).fetchall()
        ids = [r['id'] for r in rows]
        edits = _drop_records(conn, f'statement_id IN ({",".join("?" * len(ids))})', ids, ids) if ids else []
        conn.execute(f"UPDATE imported_files SET status = 'replaced', message = 'Replaced by a newer version of this file.' "
                     f'WHERE file_hash IN ({marks})', hashes)
        store.audit(conn, 'replace', 'statement', None, {'files': hashes, 'statements': ids})
    for r in rows:
        if r['archive_name']:
            (store.paths.archive / r['archive_name']).unlink(missing_ok=True)
    return edits


def reapply_edits(store: Store, edits: list[dict]) -> int:
    if not edits:
        return 0
    restored = 0
    with store.tx() as conn:
        for e in edits:
            restored += conn.execute(f'UPDATE transactions SET {", ".join(f"{c} = ?" for c in _EDIT_COLUMNS)} '
                                     'WHERE dedupe_key = ?', [e[c] for c in _EDIT_COLUMNS] + [e['dedupe_key']]).rowcount
    return restored


def rescan_sources(store: Store, paths: DataPaths) -> list[SourceFile]:
    """The files a full rescan rebuilds from: everything in the inbox, plus (when
    originals are removed after import) the archived copy of each file no longer
    there, latest version only."""
    sources = _inbox_sources(paths)
    if store.get_setting('remove_originals_after_import'):
        present = {(s.folder, s.name) for s in sources}
        latest: dict[tuple[str, str], dict] = {}
        for r in store.rows('imported_files', 'imported_at'):
            if r['status'] == 'imported':
                latest[(r['folder'] or '', r['file_name'])] = r
        for (folder, name), r in latest.items():
            archive = paths.archive / f'{r["file_hash"]}.bin'
            if (folder, name) not in present and archive.exists():
                sources.append(SourceFile(folder, name, store.read_archived(archive.name)))
    return sorted(sources, key=lambda s: (s.folder != 'Manual Data', s.folder, s.name))


def rescan_all(store: Store, paths: DataPaths, progress=None) -> ScanResult:
    """Rebuild every file-derived record from the source files, so edits and
    deletions inside files take effect everywhere.

    Kept: accounts and their settings, manual transactions and balances typed into
    the app, bank-connection data, budgets, goals, rules, profile and settings.
    Manual category changes and notes are re-applied to the same transactions.
    A backup is made first."""
    store.require('editor')
    sources = rescan_sources(store, paths)
    store.backup('pre-rescan')
    with store.tx() as conn:
        file_ids = [r['id'] for r in conn.execute("SELECT id FROM statements WHERE IFNULL(file_type, '') != 'plaid'")]
        marks = ','.join('?' * len(file_ids)) or 'NULL'
        edits = _drop_records(conn, f"source LIKE 'statement%' OR statement_id IN ({marks})", file_ids, file_ids)
        # Records from files imported before provenance was tracked carry no file link.
        conn.execute("DELETE FROM balances WHERE statement_id IS NULL AND source IN ('statement', 'holdings', 'running')")
        conn.execute("DELETE FROM holdings WHERE statement_id IS NULL AND source LIKE 'statement%'")
        conn.execute('DELETE FROM investment_txns WHERE statement_id IS NULL')
        conn.execute('DELETE FROM imported_files')
        store.audit(conn, 'rescan', 'database', None, {'files': len(sources), 'statements_removed': len(file_ids)})
    result = _import_sources(store, sources, progress, rebuilding=True, edits=edits)
    with store.tx() as conn:
        # Accounts that only existed because of a file that is gone.
        result.accounts_removed = conn.execute(
            "DELETE FROM accounts WHERE IFNULL(source, '') LIKE 'statement%' "
            'AND id NOT IN (SELECT account_id FROM transactions) AND id NOT IN (SELECT account_id FROM balances) '
            'AND id NOT IN (SELECT account_id FROM holdings)').rowcount
    referenced = {r['archive_name'] for r in store.query('SELECT archive_name FROM statements WHERE archive_name IS NOT NULL')}
    for archived in paths.archive.glob('*.bin'):
        if archived.name not in referenced:
            archived.unlink(missing_ok=True)
    return result


def _resolve_account_type(parsed: ParsedStatement, folder: str) -> str:
    acct_type = parsed.account_type or FOLDER_TYPE_HINTS.get(folder) or 'checking'
    if folder == 'Credit Cards':
        return 'credit_card'
    if folder == 'Loans' and acct_type not in LIABILITY_TYPES:
        return 'loan'
    if folder == 'Investments' and acct_type in ('checking', 'savings', 'credit_card'):
        return 'brokerage'
    return acct_type


def store_statement(store: Store, parsed: ParsedStatement, file_name: str, folder: str, data: bytes, digest: str,
                    source: str = 'statement') -> FileResult:
    acct_type = _resolve_account_type(parsed, folder)
    # Tag the source with the file format, so the same activity arriving as both a
    # PDF statement and a CSV export is caught by the cross-source duplicate check.
    if source == 'statement':
        source = f'statement:{parsed.file_type.split("-")[0]}'
    last4 = parsed.last4 or last4_from_filename(Path(file_name).stem)
    institution = parsed.institution
    learned = store.merchant_rules()
    employers = employer_map(store.get_profile())
    cash_is_spending = bool(store.get_setting('cash_withdrawals_are_spending'))
    archive_name = store.archive_file(digest, data) if data else None
    with store.tx() as conn:
        existing = store.find_account(institution, acct_type, last4)
        if existing is None and last4:
            # Same account type and last four digits = same account, even if one source
            # names the bank and another does not (e.g. OFX <ORG> vs. a plain CSV export).
            matches = conn.execute('SELECT * FROM accounts WHERE type = ? AND last4 = ?', (acct_type, last4)).fetchall()
            existing = dict(matches[0]) if len(matches) == 1 else None
            if existing and institution and not existing['institution']:
                conn.execute('UPDATE accounts SET institution = ? WHERE id = ?', (institution, existing['id']))
        if existing:
            account_id, owner = existing['id'], existing['owner']
        else:
            label = TYPE_LABELS.get(acct_type, acct_type.replace('_', ' ').title())
            prefix = institution or _name_from_file(file_name)
            name = parsed.account_name or f'{prefix} {label}{" ••" + last4 if last4 else ""}'
            account_id = store.upsert_account({'name': name, 'institution': institution, 'type': acct_type, 'last4': last4,
                                               'tax_treatment': TAX_TREATMENT_DEFAULTS.get(acct_type, 'none'),
                                               'source': source}, conn)
            owner = 'Joint'
        cur = conn.execute('INSERT INTO statements(file_hash, file_name, folder, file_type, institution, account_id, '
                           'period_start, period_end, opening_cents, closing_cents, txn_count, imported_at, archive_name, '
                           'status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                           (digest, file_name, folder, parsed.file_type, institution, account_id,
                            parsed.period_start.isoformat() if parsed.period_start else None,
                            parsed.period_end.isoformat() if parsed.period_end else None,
                            parsed.opening_cents, parsed.closing_cents, len(parsed.txns),
                            datetime.now().isoformat(timespec='seconds'), archive_name, 'imported'))
        statement_id = cur.lastrowid
        # Only transactions inside this statement's own period can be its twins; two
        # consecutive statements never absorb each other's (possibly genuine) repeats.
        window_start = parsed.period_start.isoformat() if parsed.period_start else '1900-01-01'
        window_end = parsed.period_end.isoformat() if parsed.period_end else '2999-12-31'
        # Transactions that arrived from a *different* source (manual entry, Plaid sync, ...)
        # are candidates for cross-source duplicates even when descriptions differ.
        other_source = [_row_to_txn(r) for r in conn.execute(
            "SELECT * FROM transactions WHERE account_id = ? AND date >= ? AND date <= ? AND IFNULL(source, '') != ?",
            (account_id, window_start, window_end, source)).fetchall()]
        occurrences: Counter = Counter()
        new_count = dup_count = 0
        for p in parsed.txns:
            signature = (p.date, p.cents, ' '.join(p.description.upper().split()))
            occurrences[signature] += 1
            key = dedupe_key(account_id, p.date, p.cents, p.description, occurrences[signature])
            if p.external_id:
                key = f'ext:{account_id}:{p.external_id}'
            if conn.execute('SELECT 1 FROM transactions WHERE dedupe_key = ?', (key,)).fetchone():
                dup_count += 1
                continue
            merchant = normalize_merchant(p.description)
            candidate = Txn(0, account_id, p.date, p.description, merchant, p.cents, '', '')
            twin = find_cross_source_duplicate(candidate, other_source) if other_source else None
            if twin:
                other_source.remove(twin)  # one twin absorbs one incoming transaction
                dup_count += 1
                continue
            category, cat_source = categorize(p.description, p.cents, merchant, learned, p.statement_category, acct_type)
            category = attribute_income(category, cat_source, p.description, p.cents, employers)
            kind = infer_kind(category, p.cents, acct_type, cash_is_spending)
            conn.execute('INSERT INTO transactions(account_id, statement_id, date, description, merchant, cents, category, '
                         'kind, status, external_id, dedupe_key, source, category_source, member, review_flag, created_at, '
                         'source_ref) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                         (account_id, statement_id, p.date.isoformat(), p.description, merchant, p.cents, category, kind,
                          p.status, p.external_id, key, source, cat_source, owner, None,
                          datetime.now().isoformat(timespec='seconds'), p.location))
            new_count += 1
        # Balances: closing at period end; opening the day before the period.
        reconciled, diff, note = None, None, None
        if parsed.holdings:
            conn.execute('DELETE FROM holdings WHERE account_id = ?', (account_id,))
            as_of = (parsed.as_of or parsed.period_end or date.today()).isoformat()
            for h in parsed.holdings:
                conn.execute('INSERT OR REPLACE INTO holdings(account_id, symbol, name, asset_class, quantity, price, '
                             'value_cents, cost_basis_cents, as_of, source, statement_id, source_ref) '
                             'VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                             (account_id, h.symbol, h.name, h.asset_class, h.quantity, h.price, h.value_cents,
                              h.cost_basis_cents, as_of, source, statement_id, h.location))
            store.set_balance(account_id, as_of, sum(h.value_cents for h in parsed.holdings), 'holdings', conn,
                              statement_id, 'Sum of the positions listed')
        for it in parsed.investment_txns:
            key = dedupe_key(account_id, it.date, it.cents, f'{it.symbol}{it.action}{it.quantity}', 1)
            conn.execute('INSERT OR IGNORE INTO investment_txns(account_id, date, symbol, action, quantity, cents, '
                         'realized_gain_cents, dedupe_key, statement_id) VALUES (?,?,?,?,?,?,?,?,?)',
                         (account_id, it.date.isoformat(), it.symbol, it.action, it.quantity, it.cents,
                          it.realized_gain_cents, key, statement_id))
        if parsed.closing_cents is not None and not parsed.holdings:
            end = parsed.as_of or parsed.period_end or (parsed.txns[-1].date if parsed.txns else date.today())
            store.set_balance(account_id, end.isoformat(), parsed.closing_cents, 'statement', conn, statement_id,
                              parsed.closing_ref or 'Closing balance')
            if parsed.opening_cents is not None and parsed.txns:
                start = (parsed.period_start or parsed.txns[0].date) - timedelta(days=1)
                store.set_balance(account_id, start.isoformat(), parsed.opening_cents, 'statement', conn, statement_id,
                                  parsed.opening_ref or 'Opening balance')
                flow = sum(t.cents for t in parsed.txns if t.status == 'posted')
                expected = parsed.opening_cents - flow if acct_type in LIABILITY_TYPES else parsed.opening_cents + flow
                diff = parsed.closing_cents - expected
                reconciled = abs(diff) <= 1
                note = 'Statement totals reconcile.' if reconciled else \
                    f'Opening + transactions differs from the closing balance by ${diff / 100:,.2f}.'
        elif parsed.txns and parsed.txns[-1].balance_cents is not None and not parsed.holdings:
            last = parsed.txns[-1]
            store.set_balance(account_id, last.date.isoformat(), last.balance_cents, 'running', conn, statement_id,
                              f'Running balance at {last.location}' if last.location else 'Running balance')
        conn.execute('UPDATE statements SET new_txn_count = ?, duplicate_count = ?, reconciled = ?, reconcile_diff_cents = ?, '
                     'reconcile_note = ?, message = ? WHERE id = ?',
                     (new_count, dup_count, None if reconciled is None else int(reconciled), diff, note,
                      '; '.join(parsed.warnings) or None, statement_id))
        store.audit(conn, 'import', 'statement', statement_id, {'file': file_name, 'new': new_count, 'duplicates': dup_count})
    parts = [f'{new_count} new transactions' if parsed.txns else f'{len(parsed.holdings)} positions']
    if dup_count:
        parts.append(f'{dup_count} already present (skipped)')
    if note:
        parts.append(note)
    parts += parsed.warnings
    return FileResult(file_name, folder, 'imported', '; '.join(parts), new_count, dup_count, reconciled)


def employer_map(profile: dict) -> list[tuple[str, str]]:
    """(EMPLOYER NAME, relationship) pairs from the household profile."""
    from ..engine.categorize import normalize_text
    result = []
    for member in (profile or {}).get('members', []):
        employer = normalize_text(member.get('employer') or '')
        if len(employer) >= 3:
            result.append((employer.split(' INC')[0].split(' CORP')[0].split(' LLC')[0].strip() or employer,
                           member.get('relationship') or 'self'))
    return result


def attribute_income(category: str, source: str, description: str, cents: int, employers: list[tuple[str, str]]) -> str:
    """Route paychecks to primary vs. spouse employment using the profile's employer names."""
    if cents <= 0 or source == 'learned' or not employers:
        return category
    from ..engine.categorize import normalize_text
    text = normalize_text(description)
    for employer, relationship in employers:
        if employer and employer in text:
            if category == 'Income > Bonuses and incentives':
                return category
            if category.startswith('Income >') or category == cat.UNCATEGORIZED:
                return 'Income > Spouse employment' if relationship in ('spouse', 'partner') else 'Income > Primary employment'
    return category


def _name_from_file(file_name: str) -> str:
    import re
    words = [w for w in re.split(r'[\s_\-.]+', Path(file_name).stem) if w and not any(c.isdigit() for c in w)]
    generic = {'statement', 'statements', 'activity', 'export', 'transactions', 'holdings', 'checking', 'savings',
               'credit', 'card', 'visa', 'mastercard', 'account', 'brokerage', 'positions', 'download'}
    words = [w for w in words if w.lower() not in generic]
    return words[0].title() if words else 'Account'


def _row_to_txn(r) -> Txn:
    return Txn(id=r['id'], account_id=r['account_id'], date=date.fromisoformat(r['date']), description=r['description'],
               merchant=r['merchant'] or '', cents=r['cents'], category=r['category'], kind=r['kind'],
               status=r['status'] or 'posted', category_source=r['category_source'] or 'rule', review_flag=r['review_flag'])


def reconcile_transfers(store: Store) -> int:
    """Pair transfers across accounts and mark both legs as transfers so they
    never count as income or spending. Manual categorizations are respected."""
    rows = store.transactions()
    txns = []
    for r in rows:
        t = _row_to_txn(r)
        t.account_type = r['account_type']
        t.transfer_group = r['transfer_group']
        txns.append(t)
    unpaired = [t for t in txns if not t.transfer_group]
    groups = pair_transfers(unpaired)
    by_id = {t.id: t for t in txns}
    partners: dict[str, list[int]] = {}
    for txn_id, group in groups.items():
        partners.setdefault(group, []).append(txn_id)
    updated = 0
    with store.tx() as conn:
        for group, ids in partners.items():
            if len(ids) != 2:
                continue
            a, b = by_id[ids[0]], by_id[ids[1]]
            for t, other in ((a, b), (b, a)):
                if t.category_source == 'manual':
                    conn.execute('UPDATE transactions SET transfer_group = ? WHERE id = ?', (group, t.id))
                    continue
                category = transfer_category_for(t, other)
                if t.cents > 0 and category in (cat.INVESTMENT_CONTRIB, cat.RETIREMENT_CONTRIB):
                    category = cat.INTERNAL_TRANSFER  # receiving leg inside the investment account
                kind = cat.NON_SPENDING_CATEGORIES.get(category, cat.TRANSFER)
                if t.cents > 0 and kind == cat.SAVINGS:
                    kind = cat.TRANSFER
                conn.execute('UPDATE transactions SET transfer_group = ?, category = ?, kind = ?, category_source = ? '
                             'WHERE id = ?', (group, category, kind, 'transfer-match', t.id))
            updated += 1
        if updated:
            store.audit(conn, 'match', 'transfers', None, {'pairs': updated})
    return updated


def recategorize(store: Store, txn_id: int, category: str, learn: bool = True, apply_to_existing: bool = True) -> int:
    """Manual correction. Learns a merchant rule so future (and, optionally,
    existing non-manual) transactions from this merchant follow it."""
    row = store.one('SELECT t.*, a.type AS account_type FROM transactions t JOIN accounts a ON a.id = t.account_id '
                    'WHERE t.id = ?', (txn_id,))
    if row is None:
        return 0
    cash_is_spending = bool(store.get_setting('cash_withdrawals_are_spending'))
    changed = 0
    with store.tx() as conn:
        kind = infer_kind(category, row['cents'], row['account_type'], cash_is_spending)
        conn.execute('UPDATE transactions SET category = ?, kind = ?, category_source = ? WHERE id = ?',
                     (category, kind, 'manual', txn_id))
        store.audit(conn, 'recategorize', 'transaction', txn_id, {'from': row['category'], 'to': category})
        changed = 1
        if learn and row['merchant']:
            store.learn_merchant_rule(row['merchant'], category, conn)
            if apply_to_existing:
                others = conn.execute('SELECT t.id, t.cents, a.type AS account_type FROM transactions t JOIN accounts a '
                                      'ON a.id = t.account_id WHERE t.merchant = ? AND t.id != ? AND '
                                      "IFNULL(t.category_source, '') NOT IN ('manual', 'transfer-match')",
                                      (row['merchant'], txn_id)).fetchall()
                for other in others:
                    conn.execute('UPDATE transactions SET category = ?, kind = ?, category_source = ? WHERE id = ?',
                                 (category, infer_kind(category, other['cents'], other['account_type'], cash_is_spending),
                                  'learned', other['id']))
                changed += len(others)
    return changed


def add_manual_transaction(store: Store, account_id: int, when: date, description: str, cents: int,
                           category: str | None = None, status: str = 'posted') -> int:
    account = store.one('SELECT * FROM accounts WHERE id = ?', (account_id,))
    merchant = normalize_merchant(description)
    if category is None:
        category, _ = categorize(description, cents, merchant, store.merchant_rules(), None, account['type'])
    kind = infer_kind(category, cents, account['type'], bool(store.get_setting('cash_withdrawals_are_spending')))
    with store.tx() as conn:
        count = conn.execute('SELECT COUNT(*) FROM transactions WHERE account_id = ? AND date = ? AND cents = ?',
                             (account_id, when.isoformat(), cents)).fetchone()[0]
        cur = conn.execute('INSERT INTO transactions(account_id, date, description, merchant, cents, category, kind, status, '
                           'dedupe_key, source, category_source, member, review_flag, created_at) VALUES '
                           '(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                           (account_id, when.isoformat(), description, merchant, cents, category, kind, status,
                            dedupe_key(account_id, when, cents, description, count + 1) + ':m', 'manual', 'manual',
                            account['owner'], None, datetime.now().isoformat(timespec='seconds')))
        store.audit(conn, 'create', 'transaction', cur.lastrowid, {'description': description, 'cents': cents})
    reconcile_transfers(store)
    return cur.lastrowid
