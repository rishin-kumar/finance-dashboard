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

"""Budget, Transactions, and Cash flow & recurring pages."""
from __future__ import annotations

from datetime import date

from nicegui import run, ui

from ..engine import budget as budget_engine
from ..engine import cashflow
from ..engine import categories as cat
from ..engine.budget import month_label
from ..ingest.scanner import add_manual_transaction, reconcile_transfers, recategorize
from ..services import insights
from ..services import provenance as prov
from ..services.analytics import Analytics
from .common import (app_page, bar_line_chart, echart, empty, guard, money, money_axis, month_options, on_column_dblclick,
                     pct, provenance, section, short_cat, stat, table)
from .sources import month_detail, show_breakdown, show_measure, txn_detail
from .state import state

TREND_ICONS = {'rising': ('trending_up', 'red-6'), 'falling': ('trending_down', 'green-7'), 'stable': ('trending_flat', 'grey-6')}


def all_categories(a: Analytics) -> list[str]:
    custom = [c['name'] for c in a.store.custom_categories()]
    used = {t.category for t in a.txns}
    return sorted(set(cat.default_categories()) | set(custom) | used)


# --------------------------------------------------------------------------- budget
@app_page('/budget', 'Budget')
def budget_page(a: Analytics) -> None:
    query_month = ui.context.client.request.query_params.get('month') if ui.context.client.request else None
    months = sorted(set(a.months_available) | {a.current_month}, reverse=True)  # newest first, oldest at the bottom
    start = query_month if query_month in months else months[0]
    with ui.row().classes('items-center gap-3'):
        select = ui.select(month_options(months), value=start, label='Month').classes('w-44')
        ui.button('Edit budgets', icon='edit', on_click=lambda: budget_editor(a)).props('outline')
    holder = ui.column().classes('w-full gap-3')

    def render(month: str) -> None:
        holder.clear()
        with holder:
            _budget_month(a, month)

    select.on_value_change(lambda e: render(e.value))
    render(start)


def _budget_month(a: Analytics, month: str) -> None:
    r = a.budget_report(month)
    var, var_pct = r.total_variance
    budgeted = {row.category for row in r.rows if row.budget_cents is not None}

    def budgeted_txns() -> None:
        b = prov.breakdown(a, 'expenses', month=month)
        rows = [t for t in b.txns if t.category in budgeted and t.kind in (cat.EXPENSE, cat.REFUND)]
        show_breakdown(prov.Breakdown(f'Budgeted categories · {month_label(month)}', r.budgeted_actual_cents, rows,
                                      'Expenses minus refunds in the categories that have a budget.'))
    with ui.row().classes('w-full gap-3'):
        stat('Budget (budgeted categories)', money(r.total_budget_cents), 'Assumption')
        stat('Actual (budgeted categories)', money(r.budgeted_actual_cents), 'Actual', on_click=budgeted_txns)
        stat('Variance', f'{money(var)} ({pct(var_pct, sign=True)})' if var is not None else '—', 'Actual',
             'Positive = over budget', 'text-red-700' if (var or 0) > 0 else 'text-green-700')
        if r.is_current_month:
            stat('Month-end forecast', money(r.budgeted_forecast_cents), 'Estimate', 'Current pace blended with your average')
        stat(f'All spending in {month_label(month)}', money(r.total_actual_cents), 'Actual', 'Including unbudgeted categories',
             on_click=lambda: show_measure(a, 'expenses', month=month))
    rows = []
    for row in sorted(r.rows, key=lambda x: (x.budget_cents is None, -(x.variance_cents or 0), -x.actual_cents)):
        rows.append({
            'id': row.category, 'category': row.category, 'budget': money(row.budget_cents), 'actual': money(row.actual_cents),
            'variance': money(row.variance_cents) if row.variance_cents is not None else '—',
            'variance_pct': pct(row.variance_pct, sign=True) if row.variance_pct is not None else '—',
            'prev': money(row.previous_month_cents),
            'last_year': money(row.same_month_last_year_cents) if row.same_month_last_year_cents is not None else '—',
            'avg': money(row.avg_12m_cents) if row.avg_12m_cents is not None else '—',
            'trend': f'{row.trend} ({row.trend_pct:+.0f}%)' if row.trend != 'stable' else 'stable',
            'forecast': money(row.forecast_cents), 'status': row.status,
            'type': row.increase_type or '', 'explanation': row.explanation or '',
            '_over': (row.variance_cents or 0) > 0,
        })
    cols = [('category', 'Category'), ('budget', 'Budget', 'right'), ('actual', 'Actual', 'right'),
            ('variance', '$ var.', 'right'), ('variance_pct', '% var.', 'right'), ('prev', 'Prev. month', 'right'),
            ('last_year', 'Same month last yr', 'right'), ('avg', '12-mo avg', 'right'), ('trend', 'Trend'),
            ('forecast', 'Month-end est.', 'right'), ('status', 'Status')]
    with ui.row().classes('items-center gap-2'):
        section('Budget vs. actual by category')
        provenance('Actual')
        provenance('Estimate')
    t = table(cols, rows, row_key='id', pagination=30)
    t.classes('cursor-pointer')
    t.on('rowClick', lambda e: show_measure(a, 'category', month=month, category=e.args[1]['id']), [[], ['id'], None])
    ui.label('Click a category to see its transactions and where each one came from.').classes('text-xs text-gray-500')
    t.add_slot('body-cell-status', '''
        <q-td :props="props">
          <q-badge :color="props.value === 'over' ? 'red' : props.value === 'no-budget' ? 'grey' : 'green'"
                   :label="props.value" />
        </q-td>''')
    t.add_slot('body-cell-variance', '''
        <q-td :props="props" :class="props.row._over ? 'text-red-7 text-weight-medium' : ''">{{ props.value }}</q-td>''')
    explained = [x for x in rows if x['explanation']]
    if explained:
        section('Why categories changed', 'One-time vs. recurring increases are separated so you know what will repeat.')
        for x in explained[:12]:
            with ui.card().classes('w-full p-3').props('flat bordered'):
                with ui.row().classes('items-center gap-2'):
                    ui.label(x['category']).classes('font-medium')
                    if x['type']:
                        ui.badge(x['type'], color={'one-time': 'blue', 'recurring': 'red', 'mixed': 'orange'}.get(x['type'], 'grey'))
                ui.label(x['explanation']).classes('text-sm text-gray-700')
    top = sorted(r.rows, key=lambda x: -x.actual_cents)[:6]
    with ui.card().classes('w-full').props('flat bordered'):
        ui.label('12-month history of the biggest categories').classes('font-semibold')
        months = [budget_engine.shift_month(month, -i) for i in range(11, -1, -1)]
        series = [{'name': short_cat(row.category), 'type': 'line', 'showSymbol': False,
                   'data': [v / 100 for v in (row.history[-12:] if row.history else [])]} for row in top[:6]]
        chart = echart({'legend': {'top': 0, 'type': 'scroll'},
                        'xAxis': {'type': 'category', 'data': [month_label(m) for m in months]},
                        'yAxis': money_axis(), 'series': series}, '300px')
        on_column_dblclick(chart, len(months), lambda i: month_detail(a, months[i]))


def budget_editor(a: Analytics) -> None:
    if not guard('editor'):
        return
    current = {(b['category'], b['month']): b['cents'] for b in a.budgets}
    spent = {c: v for c, v in budget_engine.year_spend_by_category(a.posted, a.today.year).items()}
    categories = sorted({c for c, _ in current} | {c for c in spent if cat.is_expense_category(c)})
    inputs: dict[str, ui.number] = {}
    with ui.dialog() as dialog, ui.card().classes('w-[720px] max-w-full'):
        ui.label('Monthly budgets (apply to every month)').classes('text-lg font-semibold')
        ui.label('Leave blank for no budget. Use "Month override" for a one-off month (e.g. holidays).').classes('text-sm text-gray-500')
        with ui.scroll_area().classes('h-[420px] w-full'):
            for c in categories:
                avg = round(spent.get(c, 0) / max(1, a.today.month) / 100)
                with ui.row().classes('items-center w-full no-wrap gap-2'):
                    ui.label(c).classes('flex-1 text-sm')
                    ui.label(f'avg ${avg:,}/mo this yr').classes('text-xs text-gray-500 w-32')
                    value = current.get((c, '*'))
                    inputs[c] = ui.number(value=value / 100 if value is not None else None, min=0, format='%.0f',
                                          prefix='$').classes('w-32').props('dense')
        with ui.row().classes('items-center gap-2 w-full'):
            new_cat = ui.select(all_categories(a), label='Add category', with_input=True).classes('flex-1')
            new_amt = ui.number('Amount', min=0, prefix='$').classes('w-32')
            override_options = {'*': 'Every month'} | month_options(
                [budget_engine.shift_month(a.current_month, i) for i in range(12, -25, -1)])
            override_month = ui.select(override_options, value='*', label='Applies to').classes('w-44')

        def save() -> None:
            with state.store.tx() as conn:
                for c, field in inputs.items():
                    old = current.get((c, '*'))
                    new = round(field.value * 100) if field.value not in (None, '') else None
                    if new != old:
                        state.store.set_budget(c, '*', new, conn)
                if new_cat.value and new_amt.value is not None:
                    month = override_month.value or '*'
                    state.store.set_budget(new_cat.value, month, round(new_amt.value * 100), conn)
            dialog.close()
            ui.notify('Budgets saved.', type='positive')
            ui.navigate.reload()

        with ui.row().classes('justify-end w-full'):
            ui.button('Cancel', on_click=dialog.close).props('flat')
            ui.button('Save', on_click=save)
    dialog.open()


# --------------------------------------------------------------------------- transactions
@app_page('/transactions', 'Transactions')
def transactions_page(a: Analytics) -> None:
    if not a.txns:
        empty('No transactions yet.', '/import')
        return
    accounts = {acct.id: acct.name for acct in a.accounts}
    categories = all_categories(a)
    filters = {'text': '', 'category': None, 'account': None, 'start': None, 'end': None}
    with ui.row().classes('items-end gap-3 w-full'):
        search = ui.input('Search description, merchant or category').props('clearable').classes('w-80')
        cat_filter = ui.select(categories, label='Category', with_input=True, clearable=True).classes('w-72')
        acct_filter = ui.select(accounts, label='Account', clearable=True).classes('w-60')
        start = ui.input('From (YYYY-MM-DD)').classes('w-36')
        end = ui.input('To').classes('w-36')
    count = ui.label().classes('text-sm text-gray-500')
    cols = [('date', 'Date'), ('description', 'Description'), ('category', 'Category'), ('kind', 'Type'),
            ('amount', 'Amount', 'right'), ('account', 'Account'), ('status', 'Status'), ('catsource', 'Categorized by'),
            ('origin', 'Source (file · where in it)')]
    t = table(cols, [], row_key='id', pagination=25)
    t.set_selection('multiple')
    t.add_slot('body-cell-amount', '''
        <q-td :props="props" :class="props.row.cents < 0 ? '' : 'text-green-8'">{{ props.value }}</q-td>''')
    t.add_slot('body-cell-category', '''
        <q-td :props="props"><span class="cursor-pointer text-primary" @click="$parent.$emit('edit', props.row)">
          {{ props.value }} ✎</span></q-td>''')
    t.add_slot('body-cell-origin', '''
        <q-td :props="props"><span class="cursor-pointer text-primary" @click="$parent.$emit('origin', props.row)">
          {{ props.value }}</span></q-td>''')
    t.on('origin', lambda e: txn_detail(e.args['id']))
    sources = prov.txn_sources(state.store)

    def refresh() -> None:
        def parse(v):
            try:
                return date.fromisoformat(v) if v else None
            except ValueError:
                return None
        found = a.search(search.value or '', cat_filter.value, acct_filter.value, parse(start.value), parse(end.value))
        t.rows = [{'id': x.id, 'date': x.date.isoformat(), 'description': x.description, 'category': x.category,
                   'kind': x.kind, 'amount': money(x.cents, decimals=2), 'cents': x.cents,
                   'account': accounts.get(x.account_id, ''), 'status': x.status, 'catsource': x.category_source,
                   'origin': sources.get(x.id, {}).get('label', ''), 'merchant': x.merchant} for x in found]
        t.update()
        count.set_text(f'{len(found):,} transactions' + (' (first 2,000 shown)' if len(found) >= 2000 else ''))

    for element in (search, cat_filter, acct_filter, start, end):
        element.on_value_change(lambda _: refresh())
    refresh()

    def edit(e) -> None:
        row = e.args
        if not guard('editor'):
            return
        with ui.dialog() as dialog, ui.card().classes('w-[560px]'):
            ui.label('Change category').classes('text-lg font-semibold')
            ui.label(f'{row["date"]} · {row["description"]} · {row["amount"]}').classes('text-sm text-gray-600')
            choice = ui.select(categories, value=row['category'], label='Category', with_input=True).classes('w-full')
            new_name = ui.input('…or create a new category (Group > Name)').classes('w-full')
            learn = ui.checkbox(f'Always use this for "{row["merchant"]}" (learn)', value=True)
            apply_all = ui.checkbox('Also update past transactions from this merchant', value=True)

            async def save() -> None:
                category = (new_name.value or '').strip() or choice.value
                if (new_name.value or '').strip():
                    state.store.add_custom_category(category)
                changed = await run.io_bound(recategorize, state.store, row['id'], category, learn.value, apply_all.value)
                dialog.close()
                ui.notify(f'Updated {changed} transaction(s).', type='positive')
                ui.navigate.reload()
            with ui.row().classes('justify-end w-full'):
                ui.button('Cancel', on_click=dialog.close).props('flat')
                ui.button('Save', on_click=save)
        dialog.open()

    t.on('edit', edit)

    async def delete_selected() -> None:
        if not guard('editor') or not t.selected:
            return
        ids = [r['id'] for r in t.selected]
        state.store.delete_transactions(ids)
        ui.notify(f'Deleted {len(ids)} transaction(s).', type='positive')
        ui.navigate.reload()

    with ui.row().classes('gap-2'):
        ui.button('Add transaction', icon='add', on_click=lambda: add_dialog(a)).props('outline')
        ui.button('Delete selected', icon='delete', on_click=delete_selected).props('outline color=red')
        ui.button('Re-match transfers', icon='sync_alt',
                  on_click=lambda: ui.notify(f'Matched {reconcile_transfers(state.store)} new transfer pairs.')).props('flat')
    if a.duplicates:
        section('Possible duplicates', 'Same amount and merchant within 2 days. Delete the extra one if it is a real duplicate.')
        for d in a.duplicates:
            with ui.card().classes('w-full p-3').props('flat bordered'):
                ui.label(d.reason).classes('text-sm font-medium')
                for x in d.txns:
                    ui.label(f'#{x.id} · {x.date} · {x.description} · {money(x.cents, decimals=2)} · '
                             f'{sources.get(x.id, {}).get("label", "")}').classes(
                        'text-xs cursor-pointer hover:text-primary').on('click', lambda _, i=x.id: txn_detail(i))
    if a.anomalies:
        section('Unusual transactions (last 90 days)')
        for x in a.anomalies:
            ui.label(f'{x.txn.date} · {x.txn.description} · {money(-x.txn.cents, decimals=2)}: {"; ".join(x.reasons)}'
                     ).classes('text-sm cursor-pointer hover:text-primary').on('click', lambda _, i=x.txn.id: txn_detail(i))


def add_dialog(a: Analytics) -> None:
    if not guard('editor'):
        return
    accounts = {acct.id: acct.name for acct in a.accounts if acct.type not in ('real_estate', 'vehicle')}
    if not accounts:
        ui.notify('Add an account first (Accounts & net worth).', type='warning')
        return
    with ui.dialog() as dialog, ui.card().classes('w-[520px]'):
        ui.label('Add a transaction').classes('text-lg font-semibold')
        acct = ui.select(accounts, value=next(iter(accounts)), label='Account').classes('w-full')
        when = ui.input('Date (YYYY-MM-DD)', value=a.today.isoformat()).classes('w-full')
        desc = ui.input('Description').classes('w-full')
        amount = ui.number('Amount (negative = money out)', format='%.2f').classes('w-full')
        category = ui.select(all_categories(a), label='Category (blank = automatic)', with_input=True, clearable=True).classes('w-full')

        def save() -> None:
            try:
                d = date.fromisoformat(when.value)
            except ValueError:
                ui.notify('Enter the date as YYYY-MM-DD.', type='warning')
                return
            if not desc.value or amount.value is None:
                ui.notify('Description and amount are required.', type='warning')
                return
            add_manual_transaction(state.store, acct.value, d, desc.value, round(amount.value * 100), category.value)
            dialog.close()
            ui.navigate.reload()
        with ui.row().classes('justify-end w-full'):
            ui.button('Cancel', on_click=dialog.close).props('flat')
            ui.button('Add', on_click=save)
    dialog.open()


# --------------------------------------------------------------------------- cash flow
@app_page('/cashflow', 'Cash flow & recurring')
def cashflow_page(a: Analytics) -> None:
    s = a.complete_summaries[-24:]
    if not s:
        empty('No complete months of transactions yet.', '/import')
        return
    t = a.trailing
    with ui.row().classes('w-full gap-3'):
        stat('Avg monthly income', money(t['income_cents'] / max(1, t['months'])), 'Actual', f'Last {t["months"]} months')
        stat('Avg monthly spending', money(t['expense_cents'] / max(1, t['months'])), 'Actual')
        stat('Avg monthly net cash flow', money(t['net_cents'] / max(1, t['months'])), 'Actual')
        stat('Savings rate', pct(t['savings_rate']), 'Actual')
        stat('Essential spending / month', money(t['monthly_essential_cents']), 'Actual', 'Housing, food, utilities, insurance…')
    with ui.card().classes('w-full').props('flat bordered'):
        with ui.row().classes('items-center gap-2'):
            ui.label('Monthly income, spending and net cash flow').classes('font-semibold')
            provenance('Actual')
        bar_line_chart([month_label(m.month) for m in s], [
            {'name': 'Income', 'data': [m.income_cents / 100 for m in s], 'itemStyle': {'color': '#16a34a'}},
            {'name': 'Spending', 'data': [-m.expense_cents / 100 for m in s], 'itemStyle': {'color': '#dc2626'}},
            {'name': 'Net', 'type': 'line', 'data': [m.net_cents / 100 for m in s], 'itemStyle': {'color': '#111827'}},
        ], '340px', on_column=lambda i: month_detail(a, s[i].month))
    forecast = insights.cashflow_forecast(a)
    with ui.card().classes('w-full').props('flat bordered'):
        with ui.row().classes('items-center gap-2'):
            ui.label('Cash-flow forecast (next 12 months)').classes('font-semibold')
            provenance('Estimate')
        bar_line_chart([month_label(f['month']) for f in forecast], [
            {'name': 'Income', 'data': [f['income_cents'] / 100 for f in forecast], 'itemStyle': {'color': '#86efac'}},
            {'name': 'Spending', 'data': [-f['expense_cents'] / 100 for f in forecast], 'itemStyle': {'color': '#fca5a5'}},
            {'name': 'Net', 'type': 'line', 'data': [f['net_cents'] / 100 for f in forecast]},
        ], '300px')
        ui.label('Based on recurring income and bills plus your seasonal spending pattern; one-time items are excluded.'
                 ).classes('text-xs text-gray-500')
    low = cashflow.low_cashflow_months(s)
    if low:
        section('Months with low or negative cash flow')
        for month, reason in low:
            ui.label(f'{month_label(month)}: {reason}').classes('text-sm cursor-pointer hover:text-primary').on(
                'click', lambda _, m=month: month_detail(a, m))
    subs = [r for r in a.recurring if r.is_subscription]
    others = [r for r in a.recurring if not r.is_subscription and not r.is_income]
    incomes = [r for r in a.recurring if r.is_income]
    with ui.row().classes('items-center gap-2'):
        section(f'Subscriptions: {money(sum(r.annual_cents for r in subs))}/year')
    def merchant_rows(e, items) -> None:
        r = items[e.args[1]['id']]
        show_breakdown(prov.merchant_breakdown(a, r.merchant, r.is_income))
    rows = [{'id': i, 'merchant': r.merchant.title(), 'category': short_cat(r.category), 'cadence': r.cadence,
             'amount': money(r.typical_cents, decimals=2), 'annual': money(r.annual_cents),
             'change': pct(r.price_change_pct, sign=True) if r.price_change_pct else '',
             'last': r.last_date.isoformat(), 'next': r.next_expected.isoformat()} for i, r in enumerate(subs)]
    table([('merchant', 'Merchant'), ('category', 'Category'), ('cadence', 'Billed'), ('amount', 'Amount', 'right'),
           ('annual', 'Per year', 'right'), ('change', 'Price change', 'right'), ('last', 'Last charge'),
           ('next', 'Next expected')], rows, pagination=None).classes('cursor-pointer').on(
        'rowClick', lambda e: merchant_rows(e, subs), [[], ['id'], None])
    ui.label('Click a row to see every charge. Review subscriptions you rarely use: canceling one $15/month service saves $180 a year.').classes('text-xs text-gray-500')
    section('Other recurring bills and transfers')
    rows = [{'id': i, 'merchant': r.merchant.title(), 'category': short_cat(r.category), 'cadence': r.cadence,
             'amount': money(r.typical_cents), 'annual': money(r.annual_cents), 'next': r.next_expected.isoformat()}
            for i, r in enumerate(others)]
    table([('merchant', 'Merchant'), ('category', 'Category'), ('cadence', 'Frequency'), ('amount', 'Typical', 'right'),
           ('annual', 'Per year', 'right'), ('next', 'Next expected')], rows, pagination=15).classes('cursor-pointer').on(
        'rowClick', lambda e: merchant_rows(e, others), [[], ['id'], None])
    section('Recurring income')
    rows = [{'id': i, 'source': r.merchant.title(), 'cadence': r.cadence, 'amount': money(r.typical_cents),
             'annual': money(r.annual_cents)} for i, r in enumerate(incomes)]
    table([('source', 'Source'), ('cadence', 'Frequency'), ('amount', 'Typical', 'right'), ('annual', 'Per year', 'right')],
          rows, pagination=None).classes('cursor-pointer').on('rowClick', lambda e: merchant_rows(e, incomes),
                                                               [[], ['id'], None])
    changes = cashflow.detect_income_changes(a.posted)
    if changes:
        section('Income changes detected')
        for c in changes:
            ui.label(f'{c.detected_on:%b %Y}: {c.source.title()} changed {c.change_pct:+.1f}% '
                     f'({money(c.previous_cents)} → {money(c.current_cents)} per payment). Your forecasts use the new amount.'
                     ).classes('text-sm')
