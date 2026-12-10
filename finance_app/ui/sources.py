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

"""Tracing numbers back to their source.

* Drill-down dialogs list the transactions behind a figure (a cash-flow column,
  a budget line, a dashboard card), each with the file and spot it came from.
* The transaction and file dialogs show a record's origin and open the original.
* The Data sources page lists every imported file and what it contributed.
"""
from __future__ import annotations

import platform
import subprocess
from pathlib import Path

from nicegui import ui

from ..engine.budget import month_label
from ..engine.models import Txn
from ..services import provenance as prov
from ..services.analytics import Analytics
from .common import app_page, money, provenance, section, short_cat, stat, table
from .state import state

TXN_COLUMNS = [('date', 'Date'), ('description', 'Description'), ('category', 'Category'), ('kind', 'Type'),
               ('amount', 'Amount', 'right'), ('account', 'Account'), ('source', 'Source (file · where in it)')]


# --------------------------------------------------------------------------- opening files
def open_path(path: Path) -> None:
    system = platform.system()
    try:
        if system == 'Darwin':
            subprocess.Popen(['open', str(path)])
        elif system == 'Windows':
            subprocess.Popen(['cmd', '/c', 'start', '', str(path)])
        else:
            subprocess.Popen(['xdg-open', str(path)])
    except OSError:
        ui.notify(f'Open it yourself: {path}', type='info', timeout=10000)


def open_original(statement: dict) -> None:
    """Open the original file: the inbox copy if it is unchanged, otherwise a decrypted
    copy of the archived original saved to Exports/Originals."""
    path = prov.inbox_copy(state.paths, statement)
    if path is None:
        path = prov.export_archived(state.store, state.paths, statement)
        if path is None:
            ui.notify('The original file is no longer kept (removed by the retention setting).', type='warning')
            return
        with state.store.tx('viewer', bump=False) as conn:
            state.store.audit(conn, 'export', 'original_file', statement.get('id'), {'file': statement.get('file_name')})
        ui.notify(f'Saved an unencrypted copy to {path.parent}. Delete it when you are done.', type='warning',
                  timeout=8000)
    open_path(path)


# --------------------------------------------------------------------------- transactions table with sources
def txn_rows(txns: list[Txn]) -> list[dict]:
    sources = prov.txn_sources(state.store, [t.id for t in txns])
    rows = []
    for t in txns:
        src = sources.get(t.id, {})
        rows.append({'id': t.id, 'date': t.date.isoformat(), 'description': t.description, 'category': t.category,
                     'kind': t.kind, 'amount': money(t.cents, decimals=2), 'cents': t.cents,
                     'account': t.account_name, 'source': src.get('label', '')})
    return rows


def txn_table(txns: list[Txn], pagination: int | None = 12):
    t = table(TXN_COLUMNS, txn_rows(txns), row_key='id', pagination=pagination)
    t.add_slot('body-cell-amount', '''
        <q-td :props="props" :class="props.row.cents < 0 ? '' : 'text-green-8'">{{ props.value }}</q-td>''')
    t.add_slot('body-cell-source', '''
        <q-td :props="props"><span class="cursor-pointer text-primary" @click="$parent.$emit('source', props.row)">
          {{ props.value }}</span></q-td>''')
    t.on('source', lambda e: txn_detail(e.args['id']))
    t.on('rowDblclick', lambda e: txn_detail(e.args[1]['id']), [[], ['id'], None])
    return t


def show_breakdown(b: prov.Breakdown) -> None:
    """A dialog with the transactions that make up a figure."""
    with ui.dialog() as dialog, ui.card().classes('w-[1100px] max-w-full'):
        with ui.row().classes('w-full items-center'):
            ui.label(b.title).classes('text-lg font-semibold')
            provenance('Actual')
            ui.space()
            ui.button(icon='close', on_click=dialog.close).props('flat round dense')
        ui.label(f'{money(b.total_cents, decimals=2)} from {len(b.txns)} transaction(s). {b.definition}'
                 ).classes('text-sm text-gray-600')
        if b.sections:
            with ui.tabs().classes('w-full') as tabs:
                for name, rows in b.sections.items():
                    ui.tab(name, label=f'{name} ({len(rows)})')
            with ui.tab_panels(tabs, value=next(iter(b.sections))).classes('w-full'):
                for name, rows in b.sections.items():
                    with ui.tab_panel(name).classes('p-0'):
                        txn_table(rows)
        elif b.txns:
            txn_table(b.txns)
        else:
            ui.label('No transactions.').classes('text-sm text-gray-500')
        ui.label('Click a source to see the transaction and open the original file.').classes('text-xs text-gray-500')
    dialog.open()


def show_measure(a: Analytics, measure: str, month: str | None = None, year: int | None = None,
                 category: str | None = None) -> None:
    show_breakdown(prov.breakdown(a, measure, month=month, year=year, category=category))


def month_detail(a: Analytics, month: str) -> None:
    """Everything behind one month of cash flow: totals, spending by category, and
    the income, spending and savings transactions with their sources."""
    s = a.month_summary(month)
    income = prov.breakdown(a, 'income', month=month)
    spending = prov.breakdown(a, 'expenses', month=month)
    savings = prov.breakdown(a, 'savings', month=month)
    by_category: dict[str, int] = {}
    for t in spending.txns:
        by_category[t.category] = by_category.get(t.category, 0) + (t.spend_cents if t.kind != 'reimbursement' else -t.cents)
    with ui.dialog() as dialog, ui.card().classes('w-[1150px] max-w-full'):
        with ui.row().classes('w-full items-center'):
            ui.label(f'Cash flow · {month_label(month)}').classes('text-lg font-semibold')
            provenance('Actual')
            ui.space()
            ui.button(icon='close', on_click=dialog.close).props('flat round dense')
        with ui.row().classes('w-full gap-3'):
            stat('Income', money(s.income_cents), caption=f'{len(income.txns)} deposits')
            stat('Spending', money(s.expense_cents), caption=f'{len(spending.txns)} transactions')
            stat('Net cash flow', money(s.net_cents), color='text-green-700' if s.net_cents >= 0 else 'text-red-700')
            stat('Savings rate', f'{s.savings_rate:.1f}%' if s.savings_rate is not None else '—')
            stat('Saved & invested', money(s.savings_contrib_cents), caption=f'{len(savings.txns)} transfers')
        top = sorted(((c, v) for c, v in by_category.items() if v), key=lambda x: -x[1])
        if top:
            ui.label('Spending by category (click a row for its transactions)').classes('font-semibold mt-2')
            t = table([('category', 'Category'), ('amount', 'Amount', 'right'), ('share', 'Share', 'right')],
                      [{'id': c, 'category': c, 'amount': money(v, decimals=2),
                        'share': f'{v / s.expense_cents * 100:.1f}%' if s.expense_cents > 0 else ''} for c, v in top],
                      row_key='id', pagination=8)
            t.classes('cursor-pointer')
            t.on('rowClick', lambda e: show_measure(a, 'category', month=month, category=e.args[1]['id']),
                 [[], ['id'], None])
        with ui.tabs().classes('w-full') as tabs:
            ui.tab('spending', label=f'Spending ({len(spending.txns)})')
            ui.tab('income', label=f'Income ({len(income.txns)})')
            ui.tab('savings', label=f'Saved & invested ({len(savings.txns)})')
        with ui.tab_panels(tabs, value='spending').classes('w-full'):
            for key, b in (('spending', spending), ('income', income), ('savings', savings)):
                with ui.tab_panel(key).classes('p-0'):
                    ui.label(b.definition).classes('text-xs text-gray-500')
                    txn_table(b.txns, pagination=10)
    dialog.open()


# --------------------------------------------------------------------------- record dialogs
def txn_detail(txn_id: int) -> None:
    row = state.store.one('SELECT t.*, a.name AS account_name FROM transactions t JOIN accounts a ON a.id = t.account_id '
                          'WHERE t.id = ?', (txn_id,))
    if row is None:
        ui.notify('That transaction no longer exists.', type='warning')
        return
    row = dict(row)
    statement = state.store.one('SELECT * FROM statements WHERE id = ?', (row['statement_id'],)) if row['statement_id'] else None
    with ui.dialog() as dialog, ui.card().classes('w-[620px] max-w-full'):
        ui.label('Transaction').classes('text-lg font-semibold')
        fields = [('Date', row['date']), ('Description', row['description']), ('Amount', money(row['cents'], decimals=2)),
                  ('Account', row['account_name']), ('Category', row['category']), ('Type', row['kind']),
                  ('Categorized by', row['category_source'] or ''), ('Status', row['status'] or '')]
        with ui.grid(columns=2).classes('w-full gap-x-4 gap-y-1'):
            for label, value in fields:
                ui.label(label).classes('text-sm text-gray-500')
                ui.label(str(value)).classes('text-sm')
        ui.separator()
        ui.label('Where it comes from').classes('font-semibold')
        if statement:
            statement = dict(statement)
            with ui.grid(columns=2).classes('w-full gap-x-4 gap-y-1'):
                for label, value in (('File', statement['file_name']), ('Inbox folder', statement['folder'] or ''),
                                     ('Where in the file', row['source_ref'] or 'not recorded (imported before source tracking)'),
                                     ('Imported', statement['imported_at'] or '')):
                    ui.label(label).classes('text-sm text-gray-500')
                    ui.label(str(value)).classes('text-sm font-medium')
            with ui.row().classes('gap-2'):
                ui.button('Open original file', icon='open_in_new', on_click=lambda: open_original(statement)).props('outline')
                ui.button('Everything from this file', icon='source',
                          on_click=lambda: (dialog.close(), file_dialog(statement['id']))).props('flat')
        else:
            ui.label(prov.origin_label(row['source']) + (
                f' on {row["created_at"][:10]}' if row['source'] == 'manual' and row['created_at'] else '')
                     + (f' · {row["source_ref"]}' if row.get('source_ref') else '')).classes('text-sm')
        ui.button('Close', on_click=dialog.close).props('flat').classes('self-end')
    dialog.open()


def file_dialog(statement_id: int) -> None:
    data = prov.file_records(state.store, statement_id)
    if not data:
        ui.notify('That file is no longer in use.', type='warning')
        return
    s = data['statement']
    with ui.dialog() as dialog, ui.card().classes('w-[1100px] max-w-full'):
        with ui.row().classes('w-full items-center'):
            ui.icon('description', color='primary').classes('text-2xl')
            ui.label(s['file_name']).classes('text-lg font-semibold')
            ui.space()
            ui.button(icon='close', on_click=dialog.close).props('flat round dense')
        facts = [('Inbox folder', s['folder'] or ''), ('Format', prov.FILE_TYPE_LABELS.get(s['file_type'] or '', s['file_type'])),
                 ('Account', s['account_name'] or ''), ('Imported', s['imported_at'] or '')]
        if s['period_start'] or s['period_end']:
            facts.append(('Period', f'{s["period_start"] or "?"} → {s["period_end"] or "?"}'))
        if s['reconcile_note']:
            facts.append(('Reconciliation', s['reconcile_note']))
        if s['message']:
            facts.append(('Notes', s['message']))
        with ui.grid(columns=2).classes('w-full gap-x-4 gap-y-1'):
            for label, value in facts:
                ui.label(label).classes('text-sm text-gray-500')
                ui.label(str(value)).classes('text-sm')
        if s['file_type'] != 'plaid':
            ui.button('Open original file', icon='open_in_new', on_click=lambda: open_original(s)).props('outline')
        tabs_spec = [('transactions', f'Transactions ({len(data["transactions"])})'),
                     ('balances', f'Balances ({len(data["balances"])})'), ('holdings', f'Holdings ({len(data["holdings"])})')]
        with ui.tabs().classes('w-full') as tabs:
            for key, label in tabs_spec:
                ui.tab(key, label=label)
        first = next((k for k, _ in tabs_spec if data[k]), 'transactions')
        with ui.tab_panels(tabs, value=first).classes('w-full'):
            with ui.tab_panel('transactions').classes('p-0'):
                rows = [{'id': r['id'], 'where': r['source_ref'] or '', 'date': r['date'], 'description': r['description'],
                         'amount': money(r['cents'], decimals=2), 'category': r['category'], 'kind': r['kind'],
                         'account': r['account']} for r in data['transactions']]
                t = table([('where', 'Where in the file'), ('date', 'Date'), ('description', 'Description'),
                           ('amount', 'Amount', 'right'), ('category', 'Category'), ('kind', 'Type')], rows, pagination=12)
                t.on('rowDblclick', lambda e: txn_detail(e.args[1]['id']), [[], ['id'], None])
            with ui.tab_panel('balances').classes('p-0'):
                table([('where', 'Where in the file'), ('account', 'Account'), ('date', 'Date'), ('amount', 'Balance', 'right')],
                      [{'where': r['source_ref'] or '', 'account': r['account'], 'date': r['date'],
                        'amount': money(r['cents'], decimals=2)} for r in data['balances']], pagination=12)
            with ui.tab_panel('holdings').classes('p-0'):
                table([('where', 'Where in the file'), ('symbol', 'Symbol'), ('name', 'Name'), ('qty', 'Quantity', 'right'),
                       ('value', 'Value', 'right')],
                      [{'where': r['source_ref'] or '', 'symbol': r['symbol'], 'name': r['name'],
                        'qty': f'{r["quantity"]:,.4g}' if r['quantity'] is not None else '',
                        'value': money(r['value_cents'], decimals=2)} for r in data['holdings']], pagination=12)
    dialog.open()


def balance_dialog(a: Analytics, account) -> None:
    """How an account's balance is known: the recorded balances (with sources) and
    the transactions since the latest one."""
    anchors = prov.balance_sources(state.store, account.id)
    with ui.dialog() as dialog, ui.card().classes('w-[900px] max-w-full'):
        with ui.row().classes('w-full items-center'):
            ui.label(f'{account.name}: where the balance comes from').classes('text-lg font-semibold')
            provenance('Current balance')
            ui.space()
            ui.button(icon='close', on_click=dialog.close).props('flat round dense')
        if not anchors:
            ui.label('No balance has been recorded for this account yet. Add one on Accounts & net worth, or import a '
                     'statement that shows the balance.').classes('text-sm')
        else:
            from datetime import date
            latest = anchors[0]
            later = prov.transactions_after(a, account.id, date.fromisoformat(latest['date']))
            ui.label(f'Current balance {money(account.current_balance, decimals=2)} = the balance recorded on '
                     f'{latest["date"]} ({money(latest["cents"], decimals=2)}, from {prov.balance_source_text(latest)})'
                     + (f' adjusted by the {len(later)} transaction(s) since.' if later else '.')).classes('text-sm')
            rows = [{'id': i, 'date': r['date'], 'amount': money(r['cents'], decimals=2),
                     'source': prov.balance_source_text(r), 'statement_id': r['statement_id']} for i, r in enumerate(anchors)]
            t = table([('date', 'Date'), ('amount', 'Recorded balance', 'right'), ('source', 'Source (file · where in it)')],
                      rows, pagination=8)
            t.add_slot('body-cell-source', '''
                <q-td :props="props"><span :class="props.row.statement_id ? 'cursor-pointer text-primary' : ''"
                  @click="props.row.statement_id && $parent.$emit('file', props.row)">{{ props.value }}</span></q-td>''')
            t.on('file', lambda e: file_dialog(e.args['statement_id']))
            if later:
                ui.label('Transactions after the latest recorded balance').classes('font-semibold mt-2')
                txn_table(sorted(later, key=lambda t: t.date, reverse=True), pagination=8)
    dialog.open()


# --------------------------------------------------------------------------- page
@app_page('/sources', 'Data sources')
def sources_page(a: Analytics) -> None:
    with ui.card().classes('w-full p-4').props('flat bordered'):
        ui.label('Where every number comes from').classes('font-semibold')
        for kind, text in (
                ('Actual', 'Totals add up transactions. Click a figure or double-click a chart column to list them; '
                           'every transaction links to the file and row/page it was read from (below).'),
                ('Current balance', 'The latest recorded balance of each account (from a statement, holdings file, '
                                    'Manual Data file or typed in), rolled forward by later transactions. Click a balance '
                                    'on Accounts & net worth to see it.'),
                ('Assumption', 'Values you set in Settings (profile, assumptions, budgets) or a Manual Data file.'),
                ('Estimate', 'Calculated by the app\'s engines from the actuals, balances and assumptions above; every '
                             'forecast run is logged with its model version and inputs in the Audit log.')):
            with ui.row().classes('items-center gap-2 no-wrap'):
                provenance(kind)
                ui.label(text).classes('text-sm')
    rows = prov.list_sources(state.store)
    section('Imported files', 'Click a file to see every record it provided and where in the file each one is.')
    table_rows = []
    for r in rows:
        period = ''
        if r['period_start'] or r['period_end']:
            period = f'{r["period_start"] or "?"} → {r["period_end"] or "?"}'
        table_rows.append({**r, 'id': r['id'] if r['id'] is not None else f'h:{r["file_hash"]}', 'period': period,
                           'statement_id': r['id'],
                           'records': ', '.join(f'{r[k]} {k}' for k in ('transactions', 'balances', 'holdings') if r[k])
                           or ('—' if r['status'] != 'in use' else 'settings only')})
    t = table([('file_name', 'File'), ('folder', 'Folder'), ('type', 'Format'), ('account', 'Account'), ('period', 'Period'),
               ('records', 'Provides'), ('imported_at', 'Imported'), ('status', 'Status'), ('message', 'Notes')],
              table_rows, row_key='id', pagination=20)
    t.add_slot('body-cell-file_name', '''
        <q-td :props="props"><span :class="props.row.statement_id ? 'cursor-pointer text-primary' : 'text-grey-7'"
          @click="props.row.statement_id && $parent.$emit('file', props.row)">{{ props.value }}</span></q-td>''')
    t.add_slot('body-cell-status', '''
        <q-td :props="props"><q-badge :color="props.value === 'in use' ? 'green' : props.value === 'error' ? 'red' : 'grey'"
          :label="props.value" /></q-td>''')
    t.on('file', lambda e: file_dialog(e.args['statement_id']))
    ui.label('"Replaced" files are earlier versions of a file you edited: their records were removed when the new '
             'version was imported. To rebuild everything from the files, use "Rescan all files" on Import & inbox.'
             ).classes('text-xs text-gray-500')
    manual_txns = state.store.one("SELECT COUNT(*) AS n FROM transactions WHERE source = 'manual'")['n']
    manual_balances = state.store.query("SELECT b.date, b.cents, a.name FROM balances b JOIN accounts a ON a.id = b.account_id "
                                        "WHERE b.source = 'manual' AND b.statement_id IS NULL ORDER BY b.date DESC")
    section('Entered in the app')
    ui.label(f'{manual_txns} transaction(s) typed in on the Transactions page; {len(manual_balances)} balance(s) typed in '
             'on Accounts & net worth.').classes('text-sm')
    if manual_balances:
        table([('name', 'Account'), ('date', 'Date'), ('amount', 'Balance', 'right')],
              [{'id': i, 'name': r['name'], 'date': r['date'], 'amount': money(r['cents'], decimals=2)}
               for i, r in enumerate(manual_balances)], pagination=10)
    with ui.row().classes('gap-2'):
        ui.link('Profile & assumptions (Settings) →', '/settings').classes('text-sm')
        ui.link('Forecast runs (Audit log) →', '/audit').classes('text-sm')
    query = ui.context.client.request.query_params.get('file') if ui.context.client.request else None
    if query and query.isdigit():
        file_dialog(int(query))


def category_from_short(a: Analytics, month: str | None, name: str, year: int | None = None) -> str | None:
    """Map a shortened category label (chart legend) back to the full category."""
    for t in a.posted:
        if short_cat(t.category) == name and (month is None or t.month == month) and (year is None or t.date.year == year):
            return t.category
    return None
