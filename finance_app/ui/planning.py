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

"""Retirement, What-if, Goals, Tax, Protection (emergency fund, insurance,
estate) and Annual review pages."""
from __future__ import annotations

from datetime import date

from nicegui import ui

from ..engine import retirement
from ..engine.goals import GOAL_TYPES
from ..engine.planning import WHAT_IF_TYPES, what_if
from ..engine.risk import ESTATE_ITEMS, INSURANCE_TYPES
from ..services import insights
from ..services.analytics import Analytics
from .common import (app_page, bar_line_chart, compute, disclaimer, dollars, echart, empty, guard, money, money_axis,
                     pct, provenance, section, severity_icon, stat, table)
from .state import state

NEEDS_PROFILE = 'Add a date of birth and retirement age (Settings > Profile, or the household YAML) to unlock this.'


# --------------------------------------------------------------------------- retirement
@app_page('/retirement', 'Retirement')
async def retirement_page(a: Analytics) -> None:
    inputs = a.plan_inputs()
    if inputs is None:
        empty(NEEDS_PROFILE, '/settings', 'Open Settings')
        return
    ret = a.retirement
    mc = await compute(lambda: a.monte_carlo)
    threshold = a.assumptions['retirement']['success_threshold_pct']
    with ui.row().classes('w-full gap-3'):
        stat('Success probability', pct(mc.success_rate, 0), 'Estimate', f'{mc.runs:,} simulations · target {threshold:.0f}%',
             'text-green-700' if mc.success_rate >= threshold else 'text-orange-700')
        stat('Required at retirement', dollars(ret.corpus_required), 'Estimate', f'{dollars(ret.corpus_required_today)} today')
        stat('Projected at retirement', dollars(ret.corpus_at_retirement), 'Estimate', f'{dollars(ret.corpus_at_retirement_today)} today')
        stat('Gap' if ret.gap > 0 else 'Surplus', dollars(abs(ret.gap)), 'Estimate',
             f'Close it with ~{dollars(ret.additional_monthly_savings_today)}/month (today\'s $)' if ret.gap > 0 else None,
             'text-red-700' if ret.gap > 0 else 'text-green-700')
        stat('Withdrawal tax rate', pct(ret.effective_tax_rate_pct), 'Estimate', 'Effective, first year of retirement')
    with ui.card().classes('w-full p-3').props('flat bordered'):
        ui.label('Chance your money lasts (if you live that long): ' + ' · '.join(
            f'age {k}: {v:.0f}%' for k, v in mc.survival_by_age.items())).classes('text-sm')
        ui.label(f'Runs that had to cut spending at some point: {mc.spending_shortfall_rate:.0f}%. Model {mc.model_version}, '
                 f'seed {mc.seed} (results are reproducible).').classes('text-xs text-gray-500')
    with ui.tabs().classes('w-full') as tabs:
        for key, label in (('projection', 'Projection'), ('scenarios', 'Scenarios'), ('expenses', 'Retirement expenses'),
                           ('stress', 'Stress tests'), ('ss', 'Social Security'), ('withdrawals', 'Withdrawal strategy'),
                           ('assumptions', 'Assumptions')):
            ui.tab(key, label=label)
    with ui.tab_panels(tabs, value='projection').classes('w-full bg-transparent'):
        with ui.tab_panel('projection').classes('p-0'):
            _projection(ret, mc)
        with ui.tab_panel('scenarios').classes('p-0'):
            await _scenarios(a)
        with ui.tab_panel('expenses').classes('p-0'):
            _expenses(a, ret)
        with ui.tab_panel('stress').classes('p-0'):
            _stress(a, inputs)
        with ui.tab_panel('ss').classes('p-0'):
            _social_security(inputs)
        with ui.tab_panel('withdrawals').classes('p-0'):
            await _withdrawals(a, inputs)
        with ui.tab_panel('assumptions').classes('p-0'):
            _assumptions(a, inputs)
    disclaimer()


def _projection(ret, mc) -> None:
    rows = ret.rows
    toggle = ui.toggle({'nominal': 'Nominal dollars', 'real': "Today's dollars"}, value='real')
    holder = ui.column().classes('w-full')

    def render() -> None:
        holder.clear()
        real = toggle.value == 'real'
        with holder:
            ages = [r.age for r in rows]
            f = (lambda r, v: v / r.price_index) if real else (lambda r, v: v)
            p = mc.percentiles_real if real else mc.percentiles_nominal
            n = min(len(ages), len(p['p50']))
            series = [{'name': 'Expected path (balance)', 'type': 'line', 'data': [round(f(r, r.end_balance)) for r in rows],
                       'lineStyle': {'width': 3}, 'showSymbol': False},
                      {'name': 'Monte Carlo median', 'type': 'line', 'data': [round(v) for v in p['p50'][:n]], 'showSymbol': False},
                      {'name': '10th percentile (bad markets)', 'type': 'line', 'data': [round(v) for v in p['p10'][:n]],
                       'lineStyle': {'type': 'dashed'}, 'showSymbol': False},
                      {'name': '90th percentile (good markets)', 'type': 'line', 'data': [round(v) for v in p['p90'][:n]],
                       'lineStyle': {'type': 'dashed'}, 'showSymbol': False}]
            echart({'legend': {'top': 0}, 'xAxis': {'type': 'category', 'data': ages, 'name': 'Age'},
                    'yAxis': money_axis(), 'series': series}, '360px')
            bar_line_chart([r.age for r in rows], [
                {'name': 'Contributions', 'data': [round(f(r, r.contributions)) for r in rows], 'stack': 'in'},
                {'name': 'Income (SS, pension)', 'data': [round(f(r, r.income)) for r in rows], 'stack': 'in'},
                {'name': 'Expenses', 'data': [-round(f(r, r.expenses)) for r in rows]},
                {'name': 'Withdrawals', 'type': 'line', 'data': [round(f(r, r.withdrawal)) for r in rows]},
            ], '300px')
            table([('year', 'Year'), ('age', 'Age'), ('start', 'Start balance', 'right'), ('contrib', 'Contributions', 'right'),
                   ('income', 'Income', 'right'), ('expenses', 'Expenses', 'right'), ('withdrawal', 'Withdrawal', 'right'),
                   ('end', 'End balance', 'right')],
                  [{'id': r.year, 'year': r.year, 'age': r.age, 'start': dollars(f(r, r.start_balance)),
                    'contrib': dollars(f(r, r.contributions)), 'income': dollars(f(r, r.income)),
                    'expenses': dollars(f(r, r.expenses)), 'withdrawal': dollars(f(r, r.withdrawal)),
                    'end': dollars(f(r, r.end_balance))} for r in rows], pagination=15)
    toggle.on_value_change(lambda _: render())
    render()


async def _scenarios(a: Analytics) -> None:
    scenarios = await compute(a.retirement_scenarios)
    with ui.row().classes('w-full gap-3'):
        for name, det in scenarios.items():
            s = a.assumptions['returns']['scenarios'][name]
            with ui.card().classes('flex-1 min-w-[260px] p-4').props('flat bordered'):
                ui.label(name.title()).classes('text-lg font-semibold')
                ui.label(f'Stocks {s["stocks"]}% · bonds {s["bonds"]}% · cash {s["cash"]}% a year').classes('text-xs text-gray-500')
                provenance('Assumption')
                for label, value in (('Projected corpus', dollars(det.corpus_at_retirement)),
                                     ('Required corpus', dollars(det.corpus_required)),
                                     ('Gap / surplus', dollars(-det.gap)),
                                     ('Extra savings needed', f'{dollars(det.additional_monthly_savings_today)}/mo (today)'),
                                     ('Money lasts to', f'age {det.depletion_age}' if det.depletion_age else 'beyond plan')):
                    with ui.row().classes('w-full justify-between'):
                        ui.label(label).classes('text-sm text-gray-600')
                        ui.label(value).classes('text-sm font-medium')
    ui.label('Change the selected scenario and every assumption in Settings > Assumptions.').classes('text-xs text-gray-500')


def _expenses(a: Analytics, ret) -> None:
    ui.label('Estimated retirement spending in today\'s dollars, by category. Each category inflates at its own rate '
             '(healthcare faster than general inflation).').classes('text-sm')
    items = sorted(ret.expense_breakdown_today.items(), key=lambda kv: -kv[1])
    rows = [{'id': k, 'category': k.replace('_', ' ').title(), 'today': dollars(v),
             'first_year': dollars(v * ret.retirement_price_index)} for k, v in items]
    table([('category', 'Category'), ('today', "Per year, today's $", 'right'),
           ('first_year', f'First year ({ret.retirement_year}), approx. nominal', 'right')], rows, pagination=None)
    infl = a.assumptions['inflation']
    ui.label(f'Inflation assumptions: general {infl["general"]}%, healthcare {infl["healthcare"]}%, housing '
             f'{infl["housing"]}%, education {infl["education"]}%, lifestyle {infl["lifestyle"]}%.').classes('text-xs text-gray-500')
    ui.label('Your actual spending feeds this automatically: when your expenses change, the retirement plan and every '
             'forecast update.').classes('text-xs text-gray-500')


def _stress(a: Analytics, inputs) -> None:
    ui.label('Each scenario re-runs the Monte Carlo simulation with an adverse event, then searches for the corrective '
             'action that restores your target success rate.').classes('text-sm')
    holder = ui.column().classes('w-full')
    button = ui.button('Run all stress tests (about 10-30 seconds)', icon='bolt')

    async def run_tests() -> None:
        button.props('loading')
        results = await compute(retirement.stress_test, inputs)
        button.props(remove='loading')
        holder.clear()
        with holder:
            rows = [{'id': r.key, 'scenario': r.label, 'success': pct(r.success_rate, 0), 'change': f'{r.change:+.0f} pts',
                     'gap': dollars(r.gap), 'actions': ' · '.join(r.corrective_actions) or 'No action needed',
                     '_bad': r.success_rate < a.assumptions['retirement']['success_threshold_pct']}
                    for r in results]
            t = table([('scenario', 'Scenario'), ('success', 'Success', 'right'), ('change', 'vs. baseline', 'right'),
                       ('gap', 'Funding gap', 'right'), ('actions', 'Corrective actions')], rows, pagination=None)
            t.add_slot('body-cell-success', '''
                <q-td :props="props" :class="props.row._bad ? 'text-red-7 text-weight-bold' : 'text-green-8'">{{ props.value }}</q-td>''')
            t.add_slot('body-cell-actions', '<q-td :props="props" style="white-space: normal">{{ props.value }}</q-td>')
    button.on_click(run_tests)


def _social_security(inputs) -> None:
    people = [p for p in inputs.people if p.ss_monthly_at_fra]
    if not people:
        ui.label('Add your Social Security benefit at full retirement age (from ssa.gov) to the profile to compare '
                 'claiming ages.').classes('text-sm')
        return
    for person in people:
        options = retirement.social_security_options(person)
        ui.label(f'{person.name} (benefit at 67: {dollars(person.ss_monthly_at_fra)}/month)').classes('font-semibold mt-2')
        rows = [{'id': o['claim_age'], 'age': o['claim_age'], 'monthly': dollars(o['monthly']),
                 'lifetime': dollars(o['lifetime']), 'pv': dollars(o['lifetime_discounted']),
                 'best': '★ best' if o['best'] else ''} for o in options]
        table([('age', 'Claim at'), ('monthly', "Monthly (today's $)", 'right'),
               ('lifetime', f'Lifetime to {person.life_expectancy}', 'right'), ('pv', 'Present value (2% real)', 'right'),
               ('best', '')], rows, pagination=None)
    ui.label('Delaying past 67 adds 8% a year until 70 and raises the survivor benefit for a spouse. Claiming early '
             'can make sense with health concerns or a shorter life expectancy.').classes('text-xs text-gray-500')


async def _withdrawals(a: Analytics, inputs) -> None:
    results = await compute(retirement.withdrawal_sequencing, inputs)
    best = min(results, key=lambda r: r.lifetime_taxes)
    rows = [{'id': r.strategy, 'strategy': r.strategy.replace('_', ' ').title(), 'taxes': dollars(r.lifetime_taxes),
             'first_year': dollars(r.first_year_tax), 'after_tax': dollars(r.after_tax_ending_value),
             'rmds': dollars(r.total_rmds), 'lasts': f'age {r.depletion_age}' if r.depletion_age else 'whole plan',
             'notes': r.notes} for r in results]
    t = table([('strategy', 'Order of withdrawals'), ('taxes', 'Lifetime taxes', 'right'), ('first_year', 'First-year tax', 'right'),
               ('after_tax', 'After-tax legacy', 'right'), ('rmds', 'Required distributions', 'right'), ('lasts', 'Money lasts'),
               ('notes', 'How it works')], rows, pagination=None)
    t.add_slot('body-cell-notes', '<q-td :props="props" style="white-space: normal">{{ props.value }}</q-td>')
    ui.label(f'Lowest lifetime tax: {best.strategy.replace("_", " ")}. RMDs (required minimum distributions) start at '
             f'73 or 75 depending on birth year.').classes('text-sm')
    ui.label(f'Current withdrawal strategy: {a.assumptions["retirement"]["withdrawal_strategy"].replace("_", " ")} '
             '(fixed, inflation-adjusted, percentage-of-portfolio or guardrails; change it in Settings > Assumptions).'
             ).classes('text-xs text-gray-500')


def _assumptions(a: Analytics, inputs) -> None:
    provenance('Assumption')
    r = a.assumptions['retirement']
    rows = [('Return scenario', a.assumptions['returns']['selected_scenario']),
            ('Stock share now', f'{inputs.stock_pct:.0f}% (glide path: {"on" if inputs.glide_path else "off"})'),
            ('Plan to age', r['plan_to_age']), ('Withdrawal strategy', r['withdrawal_strategy']),
            ('Retirement spending', f'{inputs.retirement_expense_pct:.0f}% of current spending'),
            ('Healthcare before Medicare', f'{dollars(r["healthcare_pre_medicare_per_person"])}/person/yr'),
            ('Healthcare on Medicare', f'{dollars(r["healthcare_medicare_per_person"])}/person/yr'),
            ('Unexpected expenses', f'{r["unexpected_expense_probability_pct"]}%/yr chance of {dollars(r["unexpected_expense_amount"])}'),
            ('Success threshold', f'{r["success_threshold_pct"]:.0f}%'),
            ('Random life expectancy in simulations', 'yes' if r['use_stochastic_longevity'] else 'no'),
            ('Current spending used', dollars(inputs.current_expenses_annual) + '/yr (from your transactions)'),
            ('Savings into taxable accounts', dollars(inputs.taxable_savings_annual) + '/yr'),
            ('Balances: taxable / pre-tax / Roth / HSA',
             ' / '.join(dollars(inputs.balances.get(k, 0)) for k in ('taxable', 'traditional', 'roth', 'hsa')))]
    for label, value in rows:
        with ui.row().classes('w-full justify-between border-b py-1'):
            ui.label(label).classes('text-sm text-gray-600')
            ui.label(str(value)).classes('text-sm font-medium')
    for p in inputs.people:
        ui.label(f'{p.name}: age {p.age}, retires at {p.retirement_age}, life expectancy {p.life_expectancy}, salary '
                 f'{dollars(p.gross_salary)} (+{p.salary_growth_pct}%/yr), contributes {p.contrib_pct}%, '
                 f'Social Security at {p.ss_claim_age}.').classes('text-sm')
    ui.link('Edit assumptions →', '/settings?tab=assumptions').classes('text-sm')


# --------------------------------------------------------------------------- what-if
WHAT_IF_FIELDS = {
    'buy_car': [('price', 'Vehicle price ($)', 50000), ('down_payment', 'Down payment ($)', 10000),
                ('loan_rate', 'Loan rate (%)', 7.0), ('loan_years', 'Loan years', 5)],
    'invest_more': [('monthly', 'Extra investment per month ($)', 1000)],
    'pay_mortgage_early': [('extra_monthly', 'Extra mortgage payment per month ($)', 500)],
    'retire_at': [('age', 'Retirement age', 60)],
    'expenses_change': [('pct', 'Change in spending (%)', 10)],
    'relocate_retirement': [('expense_reduction_pct', 'Lower retirement spending by (%)', 15)],
    'inheritance': [('amount', 'Amount ($)', 100000), ('years_from_now', 'In how many years', 5)],
    'spouse_stops_working': [('person_index', 'Person (0 = you, 1 = spouse)', 1)],
    'one_time_purchase': [('amount', 'Amount ($)', 25000)],
}


@app_page('/whatif', 'What-if simulator')
def whatif_page(a: Analytics) -> None:
    inputs = a.plan_inputs()
    if inputs is None:
        empty(NEEDS_PROFILE, '/settings', 'Open Settings')
        return
    ui.label('Test a decision against your whole plan: cash flow, net worth in 10 years and retirement success. '
             'Uses your real balances, spending and assumptions.').classes('text-sm')
    kind = ui.select(WHAT_IF_TYPES, value='buy_car', label='Scenario').classes('w-96')
    fields_box = ui.row().classes('gap-3')
    state_box = {'inputs': {}}

    def render_fields() -> None:
        fields_box.clear()
        state_box['inputs'] = {}
        with fields_box:
            for key, label, default in WHAT_IF_FIELDS[kind.value]:
                state_box['inputs'][key] = ui.number(label, value=default).classes('w-56')
            if kind.value == 'relocate_retirement':
                state_box['inputs']['state'] = ui.input('New state (e.g. FL)').classes('w-40')
    kind.on_value_change(lambda _: render_fields())
    render_fields()
    result_box = ui.column().classes('w-full')
    button = ui.button('Run simulation', icon='play_arrow')

    async def simulate() -> None:
        params = {k: v.value for k, v in state_box['inputs'].items() if v.value not in (None, '')}
        button.props('loading')
        mortgage = a.mortgage
        r = await compute(what_if, inputs, kind.value, params, 1500,
                          mortgage.current_balance / 100 if mortgage else 0.0,
                          (mortgage.interest_rate or 0.0) if mortgage else 0.0)
        button.props(remove='loading')
        result_box.clear()
        with result_box:
            color = 'bg-green-50' if r.verdict.startswith('Affordable: ') else 'bg-orange-50' if 'Affordable' in r.verdict else 'bg-red-50'
            with ui.card().classes(f'w-full p-4 {color}').props('flat bordered'):
                ui.label(r.verdict).classes('text-lg font-semibold')
            with ui.row().classes('w-full gap-3'):
                stat('Monthly cash flow', dollars(r.monthly_cashflow_change), 'Estimate')
                stat('Net worth in 10 years', dollars(r.net_worth_change_10y), 'Estimate', "Change, today's dollars")
                stat('Portfolio at retirement', dollars(r.portfolio_at_retirement_change), 'Estimate', 'Change, nominal')
                stat('Retirement success', f'{r.retirement_success_before:.0f}% → {r.retirement_success_after:.0f}%', 'Estimate')
                stat('Retirement gap', f'{dollars(r.retirement_gap_before)} → {dollars(r.retirement_gap_after)}', 'Estimate',
                     'Negative = surplus')
            for line in r.details:
                ui.label('• ' + line).classes('text-sm')
    button.on_click(simulate)
    disclaimer()


# --------------------------------------------------------------------------- goals
@app_page('/goals', 'Goals')
def goals_page(a: Analytics) -> None:
    ui.button('Add goal', icon='add', on_click=lambda: goal_dialog(None)).props('outline')
    if not a.goals:
        empty('No goals yet. Add one here or in your Manual Data YAML file.')
        return
    raw = {g['id']: g for g in state.store.rows('goals')}
    for g in sorted(a.goals, key=lambda x: x.priority):
        with ui.card().classes('w-full p-4').props('flat bordered'):
            with ui.row().classes('w-full items-center justify-between'):
                with ui.row().classes('items-center gap-2'):
                    ui.label(g.name).classes('text-lg font-semibold')
                    ui.badge(g.goal_type.replace('_', ' '), color='grey-6')
                    ui.badge(f'priority {g.priority}', color='blue-grey-4')
                    ui.badge('on track' if g.on_track else 'behind', color='green' if g.on_track else 'orange')
                ui.button(icon='edit', on_click=lambda _, gid=g.id: goal_dialog(raw.get(gid))).props('flat round dense')
            progress = g.current_cents / g.target_cents if g.target_cents else 0
            ui.linear_progress(value=min(1, progress), show_value=False).props('rounded size=12px')
            with ui.row().classes('w-full gap-6 text-sm'):
                ui.label(f'{money(g.current_cents)} of {money(g.target_cents)}')
                ui.label(f'Target {g.target_date:%b %Y}' if g.target_date else 'No date')
                ui.label(f'Saving {money(g.monthly_contribution_cents)}/mo')
                if g.required_monthly_cents is not None:
                    ui.label(f'Needed {money(g.required_monthly_cents)}/mo')
                ui.label(f'Projected {g.projected_completion:%b %Y}' if g.projected_completion else 'Not reached at this pace')
                ui.label(f'Probability {g.probability_pct:.0f}%' if g.probability_pct is not None else '')
            if g.note:
                ui.label(g.note).classes('text-sm text-gray-600')
            ui.label(f'Assumed return {g.expected_return_pct:.1f}%/yr for this time horizon (estimate).').classes('text-xs text-gray-500')


def goal_dialog(goal: dict | None) -> None:
    if not guard('editor'):
        return
    g = goal or {}
    with ui.dialog() as dialog, ui.card().classes('w-[560px]'):
        ui.label('Edit goal' if goal else 'New goal').classes('text-lg font-semibold')
        with ui.grid(columns=2).classes('w-full gap-2'):
            name = ui.input('Name', value=g.get('name', ''))
            goal_type = ui.select(GOAL_TYPES, value=g.get('goal_type') or 'other', label='Type')
            target = ui.number('Target ($)', value=(g.get('target_cents') or 0) / 100 or None, min=0)
            current = ui.number('Saved so far ($)', value=(g.get('current_cents') or 0) / 100, min=0)
            target_date = ui.input('Target date (YYYY-MM-DD)', value=g.get('target_date') or '')
            monthly = ui.number('Monthly contribution ($)', value=(g.get('monthly_contribution_cents') or 0) / 100, min=0)
            priority = ui.select({1: '1 (highest)', 2: '2', 3: '3', 4: '4', 5: '5 (lowest)'}, value=g.get('priority') or 3,
                                 label='Priority')
            expected = ui.number('Expected return % (blank = by horizon)', value=g.get('expected_return'))
        notes = ui.input('Notes', value=g.get('notes') or '').classes('w-full')

        def save() -> None:
            if not name.value or not target.value:
                ui.notify('Name and target are required.', type='warning')
                return
            if target_date.value:
                try:
                    date.fromisoformat(target_date.value)
                except ValueError:
                    ui.notify('Target date must be YYYY-MM-DD.', type='warning')
                    return
            state.store.save_row('goals', {'id': g.get('id'), 'name': name.value, 'goal_type': goal_type.value,
                                           'target_cents': round(target.value * 100),
                                           'current_cents': round((current.value or 0) * 100),
                                           'target_date': target_date.value or None,
                                           'monthly_contribution_cents': round((monthly.value or 0) * 100),
                                           'priority': priority.value, 'expected_return': expected.value,
                                           'notes': notes.value or None})
            dialog.close()
            ui.navigate.reload()

        def delete() -> None:
            state.store.delete_row('goals', g['id'])
            dialog.close()
            ui.navigate.reload()
        with ui.row().classes('justify-between w-full'):
            ui.button('Delete', on_click=delete).props('flat color=red') if goal else ui.space()
            with ui.row():
                ui.button('Cancel', on_click=dialog.close).props('flat')
                ui.button('Save', on_click=save)
    dialog.open()


# --------------------------------------------------------------------------- tax
@app_page('/tax', 'Tax')
def tax_page(a: Analytics) -> None:
    t = a.tax_summary
    r = t['result']
    if not t['wages']:
        empty('Add salaries to the household profile to estimate taxes and find savings.', '/settings', 'Open Settings')
        return
    with ui.row().classes('w-full gap-3'):
        stat('Estimated income tax', dollars(r.total), 'Estimate', f'Federal + state, {a.today.year}')
        stat('Effective rate', pct(r.effective_rate_pct), 'Estimate')
        stat('Marginal rate', pct(r.marginal_rate_pct, 0), 'Estimate', 'Federal + state on your next dollar')
        stat('Payroll taxes (FICA)', dollars(t['fica']), 'Estimate')
        stat('Pre-tax contributions', dollars(t['pretax']), 'Assumption', '401(k)/403(b) + HSA from the profile')
    section('Opportunities')
    for o in t['opportunities']:
        with ui.card().classes('w-full p-3').props('flat bordered'):
            with ui.row().classes('items-center gap-2'):
                ui.label(o.title).classes('font-semibold')
                if o.estimated_annual_impact:
                    ui.badge(f'~{dollars(o.estimated_annual_impact)}/yr', color='green')
            ui.label(o.detail).classes('text-sm text-gray-700')
    if not t['opportunities']:
        ui.label('No obvious tax opportunities found with the information available.').classes('text-sm')
    section('Traditional vs. Roth: rule of thumb')
    ui.label('Pre-tax (Traditional) contributions win when your tax rate today is higher than in retirement; Roth wins '
             'when it will be higher later. Mixing both keeps flexibility for withdrawals and Roth conversions in '
             'low-income years.').classes('text-sm')
    disclaimer('Tax estimates use simplified federal brackets, standard deduction and an average state rate. They are '
               'educational, not tax advice: confirm with a tax professional before acting.')


# --------------------------------------------------------------------------- protection
@app_page('/protection', 'Emergency, insurance & estate')
def protection_page(a: Analytics) -> None:
    ef = a.emergency
    section('Emergency fund')
    with ui.row().classes('w-full gap-3'):
        stat('Liquid savings', money(ef.current_cents), 'Current balance', 'Checking, savings and money market')
        stat('Essential spending', money(ef.essential_monthly_cents) + '/mo', 'Actual', '12-month average')
        stat('Months covered', f'{ef.months_covered:.1f}', 'Actual',
             color='text-green-700' if ef.months_covered >= ef.recommended_months else 'text-orange-700')
        stat('Recommended', f'{ef.recommended_months} months', 'Assumption', money(ef.target_cents))
        stat('Gap', money(ef.gap_cents) if ef.gap_cents else 'None', 'Estimate')
    with ui.row().classes('gap-6'):
        for months in (3, 6, 9, 12):
            ui.label(f'{months} months = {money(ef.essential_monthly_cents * months)}').classes('text-sm')
    for line in ef.rationale:
        ui.label('• ' + line).classes('text-sm text-gray-600')
    section('Insurance')
    for gap in a.insurance_gaps:
        with ui.row().classes('items-start gap-2 no-wrap'):
            severity_icon(gap.severity)
            ui.label(gap.message).classes('text-sm')
    if not a.insurance_gaps:
        ui.label('No insurance gaps detected.').classes('text-sm')
    policies = state.store.rows('insurance')
    rows = [{'id': p['id'], 'type': p['policy_type'], 'provider': p['provider'] or '', 'insured': p['insured'] or '',
             'coverage': money(p['coverage_cents']) if p['coverage_cents'] else '',
             'premium': f'{money(p["premium_cents"])} {p["premium_frequency"] or ""}' if p['premium_cents'] else '',
             'beneficiaries': p['beneficiaries'] or '', 'renewal': p['renewal_date'] or ''} for p in policies]
    t = table([('type', 'Type'), ('provider', 'Provider'), ('insured', 'Insured'), ('coverage', 'Coverage', 'right'),
               ('premium', 'Premium', 'right'), ('beneficiaries', 'Beneficiaries'), ('renewal', 'Renews')], rows, pagination=None)
    t.add_slot('body-cell-type', '''
        <q-td :props="props"><span class="cursor-pointer text-primary" @click="$parent.$emit('open', props.row)">
          {{ props.value }}</span></q-td>''')
    by_id = {p['id']: p for p in policies}
    t.on('open', lambda e: policy_dialog(by_id.get(e.args['id'])))
    ui.button('Add policy', icon='add', on_click=lambda: policy_dialog(None)).props('outline')
    section('Estate planning checklist', 'Review documents every 3 years and after marriage, divorce, births, deaths or moves.')
    reminders = {r.item: r for r in a.estate_reminders}
    saved = {r['item']: r for r in state.store.rows('estate_items', 'item')}
    for item, help_text in ESTATE_ITEMS:
        row = saved.get(item, {})
        with ui.row().classes('w-full items-center gap-3 border-b py-1 no-wrap'):
            status = ui.select({'complete': 'Complete', 'in_progress': 'In progress', 'missing': 'Not started',
                                'not_applicable': 'Not needed'}, value=row.get('status') or 'missing').classes('w-36').props('dense')
            with ui.column().classes('gap-0 flex-1'):
                ui.label(item).classes('text-sm font-medium')
                ui.label(reminders[item].message if item in reminders else help_text).classes(
                    'text-xs ' + ('text-orange-700' if item in reminders else 'text-gray-500'))
            reviewed = ui.input('Last reviewed', value=row.get('last_reviewed') or '').classes('w-36').props('dense')
            location = ui.input('Where is it?', value=row.get('location') or '').classes('w-44').props('dense')

            def save(_=None, item=item, status=status, reviewed=reviewed, location=location) -> None:
                if not state.can('editor'):
                    return
                state.store.save_row('estate_items', {'item': item, 'status': status.value,
                                                      'last_reviewed': reviewed.value or None,
                                                      'location': location.value or None}, key='item')
            status.on_value_change(save)
            reviewed.on('blur', save)
            location.on('blur', save)
    disclaimer('Estate information is a checklist, not legal advice. Consult an estate attorney to prepare documents.')


def policy_dialog(policy: dict | None) -> None:
    if not guard('editor'):
        return
    p = policy or {}
    with ui.dialog() as dialog, ui.card().classes('w-[560px]'):
        ui.label('Edit policy' if policy else 'Add insurance policy').classes('text-lg font-semibold')
        with ui.grid(columns=2).classes('w-full gap-2'):
            kind = ui.select(INSURANCE_TYPES, value=p.get('policy_type') or 'life', label='Type')
            provider = ui.input('Provider', value=p.get('provider') or '')
            insured = ui.input('Insured person / property', value=p.get('insured') or '')
            coverage = ui.number('Coverage ($)', value=(p.get('coverage_cents') or 0) / 100 or None)
            premium = ui.number('Premium ($)', value=(p.get('premium_cents') or 0) / 100 or None)
            freq = ui.select(['monthly', 'quarterly', 'semiannual', 'annual'], value=p.get('premium_frequency') or 'annual',
                             label='Premium frequency')
            beneficiaries = ui.input('Beneficiaries', value=p.get('beneficiaries') or '')
            renewal = ui.input('Renewal date (YYYY-MM-DD)', value=p.get('renewal_date') or '')

        def save() -> None:
            state.store.save_row('insurance', {'id': p.get('id'), 'policy_type': kind.value, 'provider': provider.value or None,
                                               'insured': insured.value or None,
                                               'coverage_cents': round(coverage.value * 100) if coverage.value else None,
                                               'premium_cents': round(premium.value * 100) if premium.value else None,
                                               'premium_frequency': freq.value, 'beneficiaries': beneficiaries.value or None,
                                               'renewal_date': renewal.value or None})
            dialog.close()
            ui.navigate.reload()

        def delete() -> None:
            state.store.delete_row('insurance', p['id'])
            dialog.close()
            ui.navigate.reload()
        with ui.row().classes('justify-between w-full'):
            ui.button('Delete', on_click=delete).props('flat color=red') if policy else ui.space()
            with ui.row():
                ui.button('Cancel', on_click=dialog.close).props('flat')
                ui.button('Save', on_click=save)
    dialog.open()


# --------------------------------------------------------------------------- annual review
@app_page('/review', 'Annual review')
async def review_page(a: Analytics) -> None:
    await compute(insights.ensure_annual_reviews, a)
    await compute(insights.ensure_plan_snapshot, a)
    years = sorted({t.date.year for t in a.posted}, reverse=True) or [a.today.year]
    holder = ui.column().classes('w-full gap-3')

    async def render(year: int) -> None:
        saved = state.store.get_json('annual_reviews', 'year', year)
        review = saved if saved and year < a.today.year else await compute(insights.annual_review, a, year)
        holder.clear()
        with holder:
            _review(review, year, a, saved is not None and year < a.today.year)

    ui.select(years, value=years[0], label='Year', on_change=lambda e: render(e.value)).classes('w-32')
    ui.label('A review is generated automatically after each year ends. The current year shows progress so far.'
             ).classes('text-xs text-gray-500')
    await render(years[0])


def _review(r: dict, year: int, a: Analytics, frozen: bool) -> None:
    colors = {'ahead of schedule': 'green', 'on schedule': 'blue', 'falling behind': 'orange', 'n/a': 'grey'}
    with ui.card().classes('w-full p-4').props('flat bordered'):
        with ui.row().classes('items-center gap-3'):
            ui.label(f'{year}: overall').classes('text-xl font-semibold')
            ui.badge(r['overall'], color=colors.get(r['overall'], 'grey')).classes('text-base')
        ui.label(f'Compared with: {r.get("basis", "saved plan")}' + (' · saved at year end' if frozen else ' · year in progress')
                 ).classes('text-xs text-gray-500')
    rows = [{'id': i['item'], 'item': i['item'], 'actual': dollars(i['actual']), 'target': dollars(i['target']) if i['target'] else '—',
             'status': i['status']} for i in r['items']]
    t = table([('item', 'Measure'), ('actual', 'Actual', 'right'), ('target', 'Plan / target', 'right'), ('status', 'Status')],
              rows, pagination=None)
    t.add_slot('body-cell-status', '''
        <q-td :props="props"><q-badge :color="{'ahead of schedule':'green','on schedule':'blue','falling behind':'orange'}[props.value] || 'grey'"
          :label="props.value" /></q-td>''')
    section('Key reasons')
    for reason in r['reasons']:
        ui.label('• ' + reason).classes('text-sm')
    section('Recommended adjustments for next year')
    for rec in r['recommendations']:
        ui.label('• ' + rec).classes('text-sm')
    with ui.row().classes('w-full gap-3'):
        stat('Net worth', f'{dollars(r["net_worth_start"])} → {dollars(r["net_worth_end"])}', 'Actual')
        stat('Debt', f'{dollars(r["debt_start"])} → {dollars(r["debt_end"])}', 'Actual')
        stat('Income', dollars(r['income']), 'Actual')
        stat('Spending', dollars(r['expenses']), 'Actual')
