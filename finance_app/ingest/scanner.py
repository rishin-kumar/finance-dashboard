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
"""
from __future__ import annotations

import hashlib
import logging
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


def scan_inbox(store: Store, paths: DataPaths, progress=None) -> ScanResult:
    store.require('editor')
    result = ScanResult()
    known = {r['file_hash']: r for r in store.rows('imported_files', 'file_hash')}
    files = inbox_files(paths)
    for index, path in enumerate(files):
        folder = path.relative_to(paths.inbox).parts[0] if len(path.relative_to(paths.inbox).parts) > 1 else ''
        if progress:
            progress(index, len(files), path.name)
        data = path.read_bytes()
        digest = file_hash(data)
        previous = known.get(digest)
        if previous and previous['status'] == 'imported':
            result.files.append(FileResult(path.name, folder, 'skipped', 'Already imported.'))
            continue
        try:
            outcome = import_file(store, path, folder, data, digest)
        except Exception as exc:  # report every failure; never stop the whole scan
            log.exception('Import failed for %s', path)
            outcome = FileResult(path.name, folder, 'error', str(exc) or exc.__class__.__name__)
        with store.tx() as conn:
            conn.execute('INSERT OR REPLACE INTO imported_files(file_hash, file_name, folder, imported_at, status, message, kind) '
                         'VALUES (?,?,?,?,?,?,?)', (digest, path.name, folder, datetime.now().isoformat(timespec='seconds'),
                                                    outcome.status, outcome.message, path.suffix.lower()))
        if outcome.status == 'imported' and store.get_setting('remove_originals_after_import'):
            path.unlink(missing_ok=True)
        result.files.append(outcome)
    if result.imported:
        result.transfers_matched = reconcile_transfers(store)
        store.apply_retention()
        store.backup('import')
    return result


def import_file(store: Store, path: Path, folder: str, data: bytes, digest: str) -> FileResult:
    suffix = path.suffix.lower()
    if folder == 'Manual Data' or suffix in ('.yaml', '.yml', '.json'):
        message = import_manual_file(store, path)
        store.archive_file(digest, data)
        return FileResult(path.name, folder, 'imported', message)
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
    return store_statement(store, parsed, path.name, folder, data, digest)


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
        cur = conn.execute('INSERT INTO statements(file_hash, file_name, file_type, institution, account_id, period_start, '
                           'period_end, opening_cents, closing_cents, txn_count, imported_at, archive_name, status) '
                           'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                           (digest, file_name, parsed.file_type, institution, account_id,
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
                         'kind, status, external_id, dedupe_key, source, category_source, member, review_flag, created_at) '
                         'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                         (account_id, statement_id, p.date.isoformat(), p.description, merchant, p.cents, category, kind,
                          p.status, p.external_id, key, source, cat_source, owner, None,
                          datetime.now().isoformat(timespec='seconds')))
            new_count += 1
        # Balances: closing at period end; opening the day before the period.
        reconciled, diff, note = None, None, None
        if parsed.holdings:
            conn.execute('DELETE FROM holdings WHERE account_id = ?', (account_id,))
            as_of = (parsed.as_of or parsed.period_end or date.today()).isoformat()
            for h in parsed.holdings:
                conn.execute('INSERT OR REPLACE INTO holdings(account_id, symbol, name, asset_class, quantity, price, '
                             'value_cents, cost_basis_cents, as_of, source) VALUES (?,?,?,?,?,?,?,?,?,?)',
                             (account_id, h.symbol, h.name, h.asset_class, h.quantity, h.price, h.value_cents,
                              h.cost_basis_cents, as_of, source))
            store.set_balance(account_id, as_of, sum(h.value_cents for h in parsed.holdings), 'holdings', conn)
        for it in parsed.investment_txns:
            key = dedupe_key(account_id, it.date, it.cents, f'{it.symbol}{it.action}{it.quantity}', 1)
            conn.execute('INSERT OR IGNORE INTO investment_txns(account_id, date, symbol, action, quantity, cents, '
                         'realized_gain_cents, dedupe_key) VALUES (?,?,?,?,?,?,?,?)',
                         (account_id, it.date.isoformat(), it.symbol, it.action, it.quantity, it.cents,
                          it.realized_gain_cents, key))
        if parsed.closing_cents is not None and not parsed.holdings:
            end = parsed.as_of or parsed.period_end or (parsed.txns[-1].date if parsed.txns else date.today())
            store.set_balance(account_id, end.isoformat(), parsed.closing_cents, 'statement', conn)
            if parsed.opening_cents is not None and parsed.txns:
                start = (parsed.period_start or parsed.txns[0].date) - timedelta(days=1)
                store.set_balance(account_id, start.isoformat(), parsed.opening_cents, 'statement', conn)
                flow = sum(t.cents for t in parsed.txns if t.status == 'posted')
                expected = parsed.opening_cents - flow if acct_type in LIABILITY_TYPES else parsed.opening_cents + flow
                diff = parsed.closing_cents - expected
                reconciled = abs(diff) <= 1
                note = 'Statement totals reconcile.' if reconciled else \
                    f'Opening + transactions differs from the closing balance by ${diff / 100:,.2f}.'
        elif parsed.txns and parsed.txns[-1].balance_cents is not None and not parsed.holdings:
            store.set_balance(account_id, parsed.txns[-1].date.isoformat(), parsed.txns[-1].balance_cents, 'running', conn)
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
