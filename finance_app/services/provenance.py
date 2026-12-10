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

"""Where every number comes from.

Two questions, answered without touching the UI so they stay testable:

* **Which records make up this number?** ``breakdown`` returns the
  transactions behind an income, spending, savings or category figure for a
  month or year, using exactly the definitions in ``engine/cashflow.py``, so
  the rows always add up to the number shown.
* **Where did this record come from?** ``txn_sources`` / ``file_records`` /
  ``balance_sources`` link each transaction, balance and holding to the
  imported file and the spot in it ("Row 14", "Page 2, line 31"), or say it
  was typed into the app or arrived from a bank connection.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from ..config import DataPaths
from ..engine import categories as cat
from ..engine.budget import month_label
from ..engine.models import Txn
from ..storage.db import Store
from .analytics import Analytics

MEASURES = {
    'income': 'Income',
    'expenses': 'Spending',
    'net': 'Net cash flow',
    'savings': 'Saved & invested',
    'category': 'Category spending',
}

FILE_TYPE_LABELS = {'csv': 'CSV', 'excel': 'Excel', 'pdf': 'PDF', 'ofx': 'OFX/QFX', 'qif': 'QIF', 'plaid': 'Bank connection',
                    'csv-holdings': 'CSV (holdings)', 'excel-holdings': 'Excel (holdings)', 'manual-yaml': 'Manual data (YAML)',
                    'manual-yml': 'Manual data (YAML)', 'manual-json': 'Manual data (JSON)', 'manual-csv': 'Manual data (CSV)',
                    'manual-tsv': 'Manual data (TSV)'}


@dataclass
class Breakdown:
    title: str
    total_cents: int
    txns: list[Txn]
    definition: str
    sections: dict[str, list[Txn]] = field(default_factory=dict)   # e.g. {'Income': [...], 'Spending': [...]}


def _in_period(t: Txn, month: str | None, year: int | None) -> bool:
    if month is not None:
        return t.month == month
    if year is not None:
        return t.date.year == year
    return True


def breakdown(a: Analytics, measure: str, month: str | None = None, year: int | None = None,
              category: str | None = None) -> Breakdown:
    """The transactions behind a figure, with a total computed the same way as the figure."""
    period = month_label(month) if month else str(year) if year else 'all time'
    txns = [t for t in a.posted if _in_period(t, month, year)]
    income = [t for t in txns if t.kind == cat.INCOME]
    spending = [t for t in txns if t.kind in (cat.EXPENSE, cat.REFUND)]
    reimbursed = [t for t in txns if t.kind == cat.REIMBURSEMENT]
    income_total = sum(t.cents for t in income)
    spend_total = sum(t.spend_cents for t in spending) - sum(t.cents for t in reimbursed)
    if measure == 'income':
        return Breakdown(f'Income · {period}', income_total, _by_date(income),
                         'Deposits categorized as income (pay, interest, dividends…). Transfers between your own '
                         'accounts, refunds and reimbursements are not income.')
    if measure == 'expenses':
        rows = _by_date(spending + reimbursed)
        return Breakdown(f'Spending · {period}', spend_total, rows,
                         'Expenses minus refunds and reimbursements. Transfers, card payments and savings contributions '
                         'are not spending (no double counting).')
    if measure == 'net':
        return Breakdown(f'Net cash flow · {period}', income_total - spend_total, _by_date(income + spending + reimbursed),
                         'Income minus spending.',
                         {'Income': _by_date(income), 'Spending': _by_date(spending + reimbursed)})
    if measure == 'savings':
        rows = [t for t in txns if t.kind == cat.SAVINGS and t.cents < 0]
        return Breakdown(f'Saved & invested · {period}', -sum(t.cents for t in rows), _by_date(rows),
                         'Transfers out to savings, investment and retirement accounts.')
    if measure == 'category':
        rows = [t for t in spending if t.category == category]
        return Breakdown(f'{category} · {period}', sum(t.spend_cents for t in rows), _by_date(rows),
                         'Expenses in this category minus refunds in it.')
    raise ValueError(f'Unknown measure {measure!r}')


def merchant_breakdown(a: Analytics, merchant: str, income: bool) -> Breakdown:
    rows = [t for t in a.posted if t.merchant == merchant and (t.cents > 0) == income]
    return Breakdown(f'{merchant.title()} · all payments', sum(abs(t.cents) for t in rows), _by_date(rows),
                     'Every payment from this merchant or payer; the recurring pattern is detected from these.')


def _by_date(txns: list[Txn]) -> list[Txn]:
    return sorted(txns, key=lambda t: (t.date, t.id), reverse=True)


# --------------------------------------------------------------------------- record -> source
def origin_label(source: str | None) -> str:
    if not source:
        return 'Unknown'
    if source.startswith('statement'):
        return 'Imported file'
    return {'manual': 'Typed into the app', 'plaid': 'Bank connection'}.get(source, source)


def txn_sources(store: Store, ids: list[int] | None = None) -> dict[int, dict]:
    """{transaction id: {statement_id, file_name, folder, location, origin}}."""
    sql = ('SELECT t.id, t.source, t.source_ref, t.statement_id, s.file_name, s.folder, s.file_type '
           'FROM transactions t LEFT JOIN statements s ON s.id = t.statement_id')
    params: list = []
    if ids is not None:
        if not ids:
            return {}
        sql += f' WHERE t.id IN ({",".join("?" * len(ids))})'
        params = list(ids)
    result = {}
    for r in store.query(sql, params):
        result[r['id']] = {'statement_id': r['statement_id'], 'file_name': r['file_name'], 'folder': r['folder'],
                           'location': r['source_ref'], 'origin': origin_label(r['source']),
                           'label': source_text(r['file_name'], r['source_ref'], r['source'])}
    return result


def source_text(file_name: str | None, location: str | None, source: str | None) -> str:
    if file_name:
        return f'{file_name} · {location}' if location else file_name
    return origin_label(source)


def list_sources(store: Store) -> list[dict]:
    """Every imported file with what it contributed (newest first). Files that failed
    or were replaced by a newer version come from the import history."""
    counts = {}
    for table in ('transactions', 'balances', 'holdings'):
        for r in store.query(f'SELECT statement_id, COUNT(*) AS n FROM {table} WHERE statement_id IS NOT NULL '
                             'GROUP BY statement_id'):
            counts.setdefault(r['statement_id'], {})[table] = r['n']
    rows = []
    for s in store.query('SELECT s.*, a.name AS account_name FROM statements s LEFT JOIN accounts a ON a.id = s.account_id '
                         'ORDER BY s.imported_at DESC, s.id DESC'):
        c = counts.get(s['id'], {})
        rows.append({'id': s['id'], 'file_hash': s['file_hash'], 'file_name': s['file_name'], 'folder': s['folder'] or '',
                     'type': FILE_TYPE_LABELS.get(s['file_type'] or '', s['file_type'] or ''),
                     'account': s['account_name'] or '', 'period_start': s['period_start'], 'period_end': s['period_end'],
                     'transactions': c.get('transactions', 0), 'balances': c.get('balances', 0),
                     'holdings': c.get('holdings', 0), 'imported_at': s['imported_at'] or '', 'status': 'in use',
                     'message': s['message'] or s['reconcile_note'] or ''})
    in_use = {r['file_hash'] for r in rows}
    for f in store.query('SELECT * FROM imported_files ORDER BY imported_at DESC'):
        if f['file_hash'] not in in_use and f['status'] != 'imported':
            rows.append({'id': None, 'file_hash': f['file_hash'], 'file_name': f['file_name'], 'folder': f['folder'] or '',
                         'type': (f['kind'] or '').lstrip('.').upper(), 'account': '', 'period_start': None,
                         'period_end': None, 'transactions': 0, 'balances': 0, 'holdings': 0,
                         'imported_at': f['imported_at'] or '',
                         'status': {'replaced': 'replaced', 'error': 'error'}.get(f['status'], f['status']),
                         'message': f['message'] or ''})
    return rows


def file_records(store: Store, statement_id: int) -> dict:
    statement = store.one('SELECT s.*, a.name AS account_name FROM statements s LEFT JOIN accounts a '
                          'ON a.id = s.account_id WHERE s.id = ?', (statement_id,))
    if statement is None:
        return {}
    txns = [dict(r) for r in store.query(
        'SELECT t.id, t.date, t.description, t.cents, t.category, t.kind, t.source_ref, a.name AS account '
        'FROM transactions t JOIN accounts a ON a.id = t.account_id WHERE t.statement_id = ? ORDER BY t.date, t.id',
        (statement_id,))]
    balances = [dict(r) for r in store.query(
        'SELECT b.date, b.cents, b.source, b.source_ref, a.name AS account FROM balances b JOIN accounts a '
        'ON a.id = b.account_id WHERE b.statement_id = ? ORDER BY a.name, b.date', (statement_id,))]
    holdings = [dict(r) for r in store.query(
        'SELECT h.symbol, h.name, h.quantity, h.value_cents, h.source_ref, a.name AS account FROM holdings h '
        'JOIN accounts a ON a.id = h.account_id WHERE h.statement_id = ? ORDER BY h.value_cents DESC', (statement_id,))]
    return {'statement': dict(statement), 'transactions': txns, 'balances': balances, 'holdings': holdings}


def balance_sources(store: Store, account_id: int) -> list[dict]:
    """Recorded balances (anchors) of an account, newest first, with their source."""
    return [dict(r) for r in store.query(
        'SELECT b.date, b.cents, b.source, b.source_ref, b.statement_id, s.file_name FROM balances b '
        'LEFT JOIN statements s ON s.id = b.statement_id WHERE b.account_id = ? ORDER BY b.date DESC', (account_id,))]


def balance_source_text(row: dict) -> str:
    if row.get('file_name'):
        return source_text(row['file_name'], row.get('source_ref'), row.get('source'))
    if row.get('source') == 'manual':
        return 'Typed into the app'
    return {'plaid': 'Bank connection'}.get(row.get('source') or '', 'Imported file (before source tracking)')


def transactions_after(a: Analytics, account_id: int, after: date) -> list[Txn]:
    return [t for t in a.posted if t.account_id == account_id and t.date > after]


# --------------------------------------------------------------------------- the original file
def inbox_copy(paths: DataPaths, statement: dict) -> Path | None:
    """The original in the inbox, if it is still there and unchanged."""
    from ..ingest.scanner import file_hash
    if not statement.get('file_name'):
        return None
    candidates = [paths.inbox / statement['folder'] / statement['file_name']] if statement.get('folder') else []
    candidates += list(paths.inbox.rglob(statement['file_name']))
    for path in candidates:
        if path.is_file() and file_hash(path.read_bytes()) == statement.get('file_hash'):
            return path
    return None


def export_archived(store: Store, paths: DataPaths, statement: dict) -> Path | None:
    """Decrypt the archived original into Exports/Originals (unencrypted!)."""
    name = statement.get('archive_name')
    if not name or not (paths.archive / name).exists():
        return None
    target_dir = paths.exports / 'Originals'
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / statement['file_name']
    target.write_bytes(store.read_archived(name))
    return target
