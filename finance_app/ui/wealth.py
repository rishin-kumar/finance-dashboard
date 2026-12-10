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

"""Accounts & net worth, and Investments pages."""
from __future__ import annotations

from datetime import date

from nicegui import ui

from ..engine import investments, networth
from ..engine.assumptions import scenario_returns
from ..engine.models import ASSET_TYPES, LIABILITY_TYPES, TAX_TREATMENT_DEFAULTS, account_bucket, is_liability
from ..services import insights
from ..services.analytics import Analytics
from .common import (app_page, bar_line_chart, disclaimer, dollars, donut, echart, empty, guard, money, money_axis,
                     pct, provenance, section, stat, table)
from ..services import provenance as prov
from .dashboard import networth_history_chart
from .sources import balance_dialog
from .state import state

ACCOUNT_TYPES = sorted(ASSET_TYPES) + sorted(LIABILITY_TYPES)
SOURCE_LABELS = {'manual': 'Manual', 'statement': 'Statement', 'holdings': 'Holdings file', 'running': 'Running balance',
                 'plaid': 'Bank connection'}


@app_page('/networth', 'Accounts & net worth')
def networth_page(a: Analytics) -> None:
    nw = a.networth_now
    with ui.row().classes('w-full gap-3'):
        stat('Net worth', money(nw.net_worth), 'Current balance')
        stat('Total assets', money(nw.total_assets), 'Current balance')
        stat('Total liabilities', money(nw.total_liabilities), 'Current balance', color='text-red-700')
        stat('Liquid net worth', money(a.liquid_net_worth_cents), 'Current balance', 'Cash minus short-term debt')
        stat('Debt-to-asset', pct(nw.debt_to_asset * 100 if nw.debt_to_asset is not None else None), 'Current balance')
    networth_history_chart(a)
    forecast = insights.networth_forecast(a)
    with ui.card().classes('w-full').props('flat bordered'):
        with ui.row().classes('items-center gap-2'):
            ui.label('Net worth forecast').classes('font-semibold')
            provenance('Estimate')
        echart({'legend': {'top': 0}, 'xAxis': {'type': 'category', 'data': [f['year'] for f in forecast]},
                'yAxis': money_axis(), 'series': [
                    {'name': 'Nominal', 'type': 'line', 'data': [f['net_worth'] for f in forecast]},
                    {'name': "Today's dollars", 'type': 'line', 'data': [f['net_worth_today'] for f in forecast],
                     'lineStyle': {'type': 'dashed'}}]}, '280px')
        ui.label('Portfolio grows at the expected return with your current savings; home value with housing inflation; '
                 'debts follow their payment schedules.').classes('text-xs text-gray-500')
    if a.accounts_missing_balance:
        with ui.card().classes('w-full bg-orange-50 p-3').props('flat bordered'):
            ui.label('These accounts have no balance yet: add one so net worth is complete: '
                     + ', '.join(x.name for x in a.accounts_missing_balance)).classes('text-sm')
    section('Accounts')
    with ui.row().classes('gap-2'):
        ui.button('Add account / asset / debt', icon='add', on_click=lambda: account_dialog(a, None)).props('outline')
        ui.button('Merge two accounts', icon='merge', on_click=lambda: merge_dialog(a)).props('flat')
    rows = []
    latest_source = {}
    for b in state.store.query('SELECT b.account_id, b.date, b.source, b.source_ref, s.file_name FROM balances b '
                               'LEFT JOIN statements s ON s.id = b.statement_id ORDER BY b.date'):
        latest_source[b['account_id']] = prov.balance_source_text(dict(b))
    for acct in sorted(a.accounts, key=lambda x: (is_liability(x.type), account_bucket(x.type), x.name)):
        last = acct.balance_history[-1][0].isoformat() if acct.balance_history else ''
        rows.append({'id': acct.id, 'name': acct.name, 'type': acct.type, 'group': LIABILITY_TYPES.get(acct.type)
                     or account_bucket(acct.type), 'owner': acct.owner, 'institution': acct.institution or '',
                     'balance': money(acct.current_balance) if acct.balance_history else '—',
                     'as_of': last, 'rate': f'{acct.interest_rate}%' if acct.interest_rate else '',
                     'source': latest_source.get(acct.id, ''), 'closed': 'closed' if acct.closed else ''})
    t = table([('name', 'Account'), ('group', 'Group'), ('type', 'Type'), ('owner', 'Owner'), ('institution', 'Institution'),
               ('balance', 'Balance', 'right'), ('as_of', 'As of'), ('rate', 'Rate'), ('source', 'Balance from'),
               ('closed', '')], rows, pagination=30)
    t.add_slot('body-cell-balance', '''
        <q-td :props="props"><span class="cursor-pointer text-primary" @click="$parent.$emit('balance', props.row)">
          {{ props.value }}</span></q-td>''')
    t.add_slot('body-cell-source', '''
        <q-td :props="props"><span class="cursor-pointer text-primary text-xs" @click="$parent.$emit('balance', props.row)">
          {{ props.value }}</span></q-td>''')
    ui.label('Click a balance to see where it comes from. Click a name to edit the account.').classes('text-xs text-gray-500')
    t.add_slot('body-cell-name', '''
        <q-td :props="props"><span class="cursor-pointer text-primary" @click="$parent.$emit('open', props.row)">
          {{ props.value }}</span></q-td>''')
    by_id = {x.id: x for x in a.accounts}
    t.on('open', lambda e: account_dialog(a, by_id.get(e.args['id'])))
    t.on('balance', lambda e: balance_dialog(a, by_id[e.args['id']]))
    plans = a.debt_plans
    if plans:
        section('Debt payoff forecast')
        extra = ui.number('Extra payment per month ($)', value=0, min=0, step=50).classes('w-60')
        holder = ui.column().classes('w-full')

        def render_debts() -> None:
            holder.clear()
            ps = networth.debt_payoff_forecast(a.accounts, a.today, float(extra.value or 0),
                                               paid_in_full=a.cards_paid_in_full)
            base = {p.account_id: p for p in plans}
            with holder:
                rows = []
                for p in ps:
                    b = base.get(p.account_id)
                    saved = (b.total_interest_cents - p.total_interest_cents) if b else 0
                    rows.append({'id': p.account_id, 'debt': p.name, 'balance': money(p.balance_cents),
                                 'rate': f'{p.rate_pct:.2f}%', 'payment': money(p.payment_cents),
                                 'payoff': f'{p.payoff_date:%b %Y}' if p.payoff_date else 'never at this payment',
                                 'interest': money(p.total_interest_cents),
                                 'saved': money(saved) if saved else '',
                                 'note': 'paid in full monthly' if p.account_id in a.cards_paid_in_full else ''})
                table([('debt', 'Debt'), ('balance', 'Balance', 'right'), ('rate', 'Rate', 'right'),
                       ('payment', 'Payment/mo', 'right'), ('payoff', 'Paid off'), ('interest', 'Interest left', 'right'),
                       ('saved', 'Interest saved', 'right'), ('note', '')], rows, pagination=None)
                series = []
                for p in ps:
                    if p.schedule:
                        series.append({'name': p.name, 'type': 'line', 'showSymbol': False, 'stack': 'debt', 'areaStyle': {},
                                       'data': [[d.isoformat(), bal / 100] for d, bal in p.schedule]})
                if series:
                    echart({'legend': {'top': 0}, 'xAxis': {'type': 'time'}, 'yAxis': money_axis(), 'series': series}, '280px')
                ui.label('Extra payments go to each debt\'s payment; pay the highest-rate debt first (avalanche) to save '
                         'the most interest.').classes('text-xs text-gray-500')
        extra.on_value_change(lambda _: render_debts())
        render_debts()
    disclaimer()


def account_dialog(a: Analytics, acct) -> None:
    editing = acct is not None
    if not guard('editor'):
        return
    with ui.dialog() as dialog, ui.card().classes('w-[640px] max-w-full'):
        ui.label(f'Edit {acct.name}' if editing else 'Add an account, asset or debt').classes('text-lg font-semibold')
        with ui.grid(columns=2).classes('w-full gap-2'):
            name = ui.input('Name', value=acct.name if editing else '')
            acct_type = ui.select(ACCOUNT_TYPES, value=acct.type if editing else 'real_estate', label='Type', with_input=True)
            owner = ui.input('Owner', value=acct.owner if editing else 'Joint')
            institution = ui.input('Institution', value=(acct.institution or '') if editing else '')
            rate = ui.number('Interest rate % (debts, savings)', value=acct.interest_rate if editing else None)
            payment = ui.number('Monthly payment $ (debts)', value=acct.monthly_payment if editing else None)
            match = ui.number('Employer match % (401k)', value=acct.employer_match_pct if editing else None)
            match_limit = ui.number('Match limit % of salary', value=acct.employer_match_limit_pct if editing else None)
        ui.separator()
        ui.label('Record a balance or value').classes('font-medium text-sm')
        with ui.row().classes('w-full gap-2'):
            bal = ui.number('Balance / value ($; debts: amount owed)', min=0 if not editing else None).classes('flex-1')
            when = ui.input('As of (YYYY-MM-DD)', value=a.today.isoformat()).classes('w-44')
        closed = ui.checkbox('Account closed', value=bool(acct.closed) if editing else False)
        if editing:
            history = state.store.balances(acct.id)[-8:]
            if history:
                ui.label('Recent recorded balances: ' + ', '.join(
                    f'{h["date"]}: {money(h["cents"])} ({SOURCE_LABELS.get(h["source"], h["source"])})' for h in history)
                         ).classes('text-xs text-gray-500')
                ui.button('Where do these balances come from?', icon='source',
                          on_click=lambda: balance_dialog(a, acct)).props('flat dense size=sm')

        def save() -> None:
            if not name.value:
                ui.notify('Name is required.', type='warning')
                return
            fields = {'name': name.value.strip(), 'type': acct_type.value, 'owner': owner.value or 'Joint',
                      'institution': institution.value or None, 'interest_rate': rate.value, 'monthly_payment': payment.value,
                      'employer_match_pct': match.value, 'employer_match_limit_pct': match_limit.value,
                      'closed': int(closed.value)}
            if editing:
                fields['id'] = acct.id
            else:
                fields.update({'source': 'manual', 'tax_treatment': TAX_TREATMENT_DEFAULTS.get(acct_type.value, 'none')})
            account_id = state.store.upsert_account(fields)
            if bal.value is not None:
                try:
                    on = date.fromisoformat(when.value)
                except ValueError:
                    ui.notify('Balance date must be YYYY-MM-DD.', type='warning')
                    return
                state.store.set_balance(account_id, on, round(bal.value * 100), 'manual')
            dialog.close()
            ui.notify('Saved.', type='positive')
            ui.navigate.reload()

        def delete() -> None:
            if not guard('owner'):
                return
            state.store.delete_account(acct.id)
            dialog.close()
            ui.navigate.reload()

        with ui.row().classes('justify-between w-full'):
            if editing:
                ui.button('Delete account and its data', on_click=delete).props('flat color=red')
            else:
                ui.space()
            with ui.row():
                ui.button('Cancel', on_click=dialog.close).props('flat')
                ui.button('Save', on_click=save)
    dialog.open()


def merge_dialog(a: Analytics) -> None:
    if not guard('editor'):
        return
    options = {x.id: f'{x.name} ({x.type})' for x in a.accounts}
    with ui.dialog() as dialog, ui.card().classes('w-[520px]'):
        ui.label('Merge accounts').classes('text-lg font-semibold')
        ui.label('Use this when the same account was imported twice under different names. Transactions, balances and '
                 'holdings move to the account you keep.').classes('text-sm text-gray-600')
        keep = ui.select(options, label='Keep').classes('w-full')
        remove = ui.select(options, label='Merge into it (will be removed)').classes('w-full')

        def merge() -> None:
            if not keep.value or not remove.value or keep.value == remove.value:
                ui.notify('Choose two different accounts.', type='warning')
                return
            state.store.merge_accounts(keep.value, remove.value)
            dialog.close()
            ui.navigate.reload()
        with ui.row().classes('justify-end w-full'):
            ui.button('Cancel', on_click=dialog.close).props('flat')
            ui.button('Merge', on_click=merge)
    dialog.open()


# --------------------------------------------------------------------------- investments
@app_page('/investments', 'Investments')
def investments_page(a: Analytics) -> None:
    p = a.portfolio
    if not p.total_cents:
        empty('No investment accounts yet. Add a holdings export to Inbox/Investments, or add balances manually.', '/import')
        return
    perf = a.investment_performance
    check = a.allocation_check
    with ui.row().classes('w-full gap-3'):
        stat('Portfolio value', money(p.total_cents), 'Current balance')
        stat('Unrealized gain', money(p.unrealized_gain_cents), 'Current balance', 'Where cost basis is known')
        stat('Annualized return', pct(perf.get('annualized_return_pct')), 'Estimate',
             f'Benchmark (same mix): {pct(perf.get("benchmark_return_pct"))}' if perf.get('benchmark_return_pct') else None)
        stat('Weighted expense ratio', pct(p.weighted_expense_ratio, 2) if p.weighted_expense_ratio is not None else '—',
             'Current balance', f'{money(p.annual_fee_cents)}/yr in fund fees')
        stat('Stocks', pct(p.allocation.get('stocks')), 'Current balance', f'Guideline {pct(check.get("target_stocks_pct"), 0)}')
    if check.get('verdict'):
        ui.label(check['verdict']).classes('text-sm')
    with ui.row().classes('w-full gap-3'):
        with ui.card().classes('flex-1 min-w-[300px]').props('flat bordered'):
            ui.label('Asset allocation').classes('font-semibold')
            donut([(k.replace('_', ' ').title(), v) for k, v in p.allocation.items() if v], money_values=False)
            if p.unclassified_cents:
                ui.label(f'{money(p.unclassified_cents)} in accounts without holdings detail is excluded.').classes('text-xs text-gray-500')
        with ui.card().classes('flex-1 min-w-[300px]').props('flat bordered'):
            ui.label('By account type').classes('font-semibold')
            donut([(k, v / 100) for k, v in p.by_account_type.items()])
        with ui.card().classes('flex-1 min-w-[300px]').props('flat bordered'):
            ui.label('By region').classes('font-semibold')
            donut([(k, v / 100) for k, v in p.by_region.items()])
    with ui.card().classes('w-full').props('flat bordered'):
        ui.label('By sector (stock holdings)').classes('font-semibold')
        sectors = sorted(p.by_sector.items(), key=lambda kv: -kv[1])[:12]
        bar_line_chart([s for s, _ in sectors], [{'name': 'Value', 'data': [v / 100 for _, v in sectors]}], '260px')
    if p.concentration or p.overlaps:
        section('Risk checks')
        for symbol, share in p.concentration:
            ui.label(f'⚠ {symbol} is {share:.1f}% of your portfolio: a single company or fund over 10% adds concentration risk.'
                     ).classes('text-sm')
        for x, y, shared in p.overlaps:
            ui.label(f'{x} and {y} overlap (shared top holdings: {", ".join(shared[:6])}).').classes('text-sm')
    if p.unrealized_losses_taxable:
        section('Tax-loss harvesting candidates (taxable accounts)')
        for symbol, loss in p.unrealized_losses_taxable:
            ui.label(f'{symbol}: unrealized loss {dollars(loss)}. Selling and buying a similar (not substantially '
                     'identical) fund can offset gains; mind the 30-day wash-sale rule.').classes('text-sm')
    section('Holdings')
    rows = [{'id': i, 'symbol': pos.symbol, 'name': pos.name, 'class': pos.asset_class, 'account': pos.account_type,
             'value': money(pos.value_cents), 'basis': money(pos.cost_basis_cents) if pos.cost_basis_cents else '',
             'gain': money(pos.value_cents - pos.cost_basis_cents) if pos.cost_basis_cents else '',
             'er': f'{pos.expense_ratio:.2f}%' if pos.expense_ratio is not None else ''}
            for i, pos in enumerate(sorted(p.positions, key=lambda x: -x.value_cents))]
    table([('symbol', 'Symbol'), ('name', 'Name'), ('class', 'Class'), ('account', 'Account type'),
           ('value', 'Value', 'right'), ('basis', 'Cost basis', 'right'), ('gain', 'Gain/loss', 'right'),
           ('er', 'Expense ratio', 'right')], rows, pagination=20)
    _growth_projection(a)
    _match_section(a)
    disclaimer()


def _growth_projection(a: Analytics) -> None:
    total = a.portfolio.total_cents / 100
    monthly = max(0.0, a.trailing['net_cents'] / 100 / max(1, a.trailing['months'])) * 0.5 + a.payroll_contrib_monthly
    section('Investment growth projection', 'Current portfolio plus about half of your monthly surplus and payroll '
                                            'contributions; three return scenarios.')
    years = list(range(0, 31, 5))
    series = []
    for name in ('conservative', 'moderate', 'optimistic'):
        s = scenario_returns(a.assumptions, name)
        stock = a.portfolio.allocation.get('stocks', 70)
        r = (s['stocks'] * stock + s['bonds'] * (100 - stock)) / 100 - a.assumptions['returns']['portfolio_fee_pct']
        series.append({'name': f'{name.title()} ({r:.1f}%)', 'type': 'line',
                       'data': [round(networth.future_value(total, monthly, r, y * 12)) for y in years]})
    echart({'legend': {'top': 0}, 'xAxis': {'type': 'category', 'data': [a.today.year + y for y in years]},
            'yAxis': money_axis(), 'series': series}, '280px')
    with ui.row().classes('items-center gap-2'):
        provenance('Estimate')
        ui.label(f'Assumes {dollars(monthly)}/month invested. Nominal dollars; returns are not guaranteed.').classes('text-xs text-gray-500')


def _match_section(a: Analytics) -> None:
    from ..services.profile import adults
    people = [m for m in adults(a.profile) if m.get('gross_salary')]
    if not people:
        return
    section('Employer match')
    for m in people:
        result = investments.employer_match_analysis(float(m['gross_salary']), float(m.get('contrib_pct') or 0),
                                                     float(m.get('employer_match_pct') or 0),
                                                     float(m.get('employer_match_limit_pct') or 0))
        if result['missed'] > 0:
            ui.label(f'{m["name"]}: contributing {m.get("contrib_pct", 0)}% leaves {dollars(result["missed"])}/yr of employer '
                     f'match unclaimed. Contribute at least {m.get("employer_match_limit_pct")}% to get it all.'
                     ).classes('text-sm text-orange-800')
        else:
            ui.label(f'{m["name"]}: capturing the full employer match ({dollars(result["match_received"])}/yr).').classes('text-sm')
