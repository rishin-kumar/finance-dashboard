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

"""Dashboard: monthly, annual, net worth and retirement views (spec 4.1-4.4)."""
from __future__ import annotations

from nicegui import ui

from ..engine.retirement import projected_retirement_age
from ..services import insights, reporting
from ..services.analytics import Analytics
from .common import (app_page, bar_line_chart, compute, disclaimer, dollars, donut, echart, empty, money, money_axis,
                     month_options, pct, provenance, section, severity_icon, short_cat, stat, table)
from .sources import balance_dialog, category_from_short, month_detail, show_measure, txn_detail
from .walkthrough import maybe_show_walkthrough


@app_page('/', 'Dashboard')
async def dashboard(a: Analytics):
    tour = ui.context.client.request.query_params.get('tour') if ui.context.client.request else None
    maybe_show_walkthrough(a, force=bool(tour))
    if not a.txns and not a.accounts:
        empty('No data yet. Put your statements in the inbox folders, then scan. The walkthrough (? icon at the top) '
              'shows how.', '/import')
        return
    await _alert_strip(a)
    with ui.tabs().classes('w-full') as tabs:
        ui.tab('monthly', label='Monthly', icon='calendar_month')
        ui.tab('annual', label='Annual', icon='date_range')
        ui.tab('networth', label='Net worth', icon='account_balance')
        ui.tab('retirement', label='Retirement', icon='beach_access')
    with ui.tab_panels(tabs, value='monthly').classes('w-full bg-transparent'):
        with ui.tab_panel('monthly').classes('p-0'):
            monthly_view(a)
        with ui.tab_panel('annual').classes('p-0'):
            annual_view(a)
        with ui.tab_panel('networth').classes('p-0'):
            networth_view(a)
        with ui.tab_panel('retirement').classes('p-0'):
            await retirement_view(a)
    disclaimer()


async def _alert_strip(a: Analytics) -> None:
    alerts = await compute(lambda: insights.build_alerts(a, include_monte_carlo=False))
    try:
        new = await compute(insights.sync_alerts, a, alerts)
    except Exception:
        new = []
    for alert in new[:3]:
        ui.notify(alert.message, type='warning' if alert.severity != 'info' else 'info', position='top-right',
                  timeout=7000, close_button=True)
    visible = insights.visible_alerts(a, alerts)
    critical = [x for x in visible if x.severity in ('critical', 'warning')][:3]
    if critical:
        with ui.card().classes('w-full p-3 bg-orange-50').props('flat bordered'):
            for alert in critical:
                with ui.row().classes('items-center gap-2 no-wrap'):
                    severity_icon(alert.severity)
                    ui.label(alert.message).classes('text-sm')
            if len(visible) > len(critical):
                ui.link(f'See all {len(visible)} alerts', '/alerts').classes('text-sm')


# --------------------------------------------------------------------------- monthly
def monthly_view(a: Analytics) -> None:
    months = sorted(a.months_available, reverse=True) or [a.current_month]  # newest first
    with ui.row().classes('items-center gap-3'):
        select = ui.select(month_options(months), value=months[0], label='Month').classes('w-44')
        ui.label('Spending excludes transfers, card payments and savings contributions (no double counting). '
                 'Click a figure to see the transactions behind it.').classes('text-xs text-gray-500')
    holder = ui.column().classes('w-full gap-3')

    def render(month: str) -> None:
        holder.clear()
        with holder:
            _monthly(a, month)

    select.on_value_change(lambda e: render(e.value))
    render(months[0])


def _monthly(a: Analytics, month: str) -> None:
    d = reporting.month_dashboard(a, month)
    partial = ' (month in progress)' if d['is_current'] else ''
    with ui.row().classes('w-full gap-3'):
        stat('Income' + partial, money(d['income']), 'Actual', 'Take-home deposits',
             on_click=lambda: show_measure(a, 'income', month=month))
        stat('Expenses' + partial, money(d['expenses']), 'Actual', 'Net of refunds and reimbursements',
             on_click=lambda: show_measure(a, 'expenses', month=month))
        stat('Net cash flow', money(d['net']), 'Actual', color='text-green-700' if d['net'] >= 0 else 'text-red-700',
             on_click=lambda: month_detail(a, month))
        stat('Savings rate', pct(d['savings_rate']), 'Actual', f'Target {a.profile.get("savings_target_pct", 20)}%',
             on_click=lambda: month_detail(a, month))
        stat('Saved & invested', money(d['contributions']), 'Actual', 'Transfers to savings/investment accounts',
             on_click=lambda: show_measure(a, 'savings', month=month))
    with ui.row().classes('w-full gap-3'):
        with ui.card().classes('flex-1 min-w-[420px]').props('flat bordered'):
            with ui.row().classes('items-center gap-2'):
                ui.label('Budget vs. actual').classes('font-semibold')
                provenance('Actual')
                if d['is_current']:
                    provenance('Estimate')
            if d['budget_total']:
                rows = sorted([r for r in d['budget_rows'] if r.budget_cents], key=lambda r: -r.actual_cents)[:10]
                series = [{'name': 'Budget', 'data': [r.budget_cents / 100 for r in rows], 'itemStyle': {'color': '#cbd5e1'}},
                          {'name': 'Actual', 'data': [{'value': r.actual_cents / 100,
                                                       'itemStyle': {'color': '#dc2626' if r.actual_cents > r.budget_cents else '#2563eb'}}
                                                      for r in rows]}]
                if d['is_current']:
                    series.append({'name': 'Month-end forecast', 'type': 'scatter', 'data': [r.forecast_cents / 100 for r in rows],
                                   'itemStyle': {'color': '#9333ea'}, 'symbol': 'diamond'})
                bar_line_chart([short_cat(r.category) for r in rows], series, '300px',
                               on_column=lambda i: show_measure(a, 'category', month=month, category=rows[i].category))
                var = d['budget_actual'] - d['budget_total']
                ui.label(f'Budgeted categories: {money(d["budget_actual"])} of {money(d["budget_total"])} '
                         f'({"over" if var > 0 else "under"} by {money(abs(var))}).').classes('text-sm')
                ui.link('Full budget analysis →', f'/budget?month={month}').classes('text-sm')
            else:
                empty('No budgets set yet.', '/budget', 'Set budgets')
        with ui.card().classes('flex-1 min-w-[320px]').props('flat bordered'):
            ui.label('Top spending categories').classes('font-semibold')
            full = {short_cat(c): c for c, _ in d['top_categories']}
            donut([(short_cat(c), v / 100) for c, v in d['top_categories']]).on_point_click(
                lambda e: show_measure(a, 'category', month=month, category=full.get(e.name) or category_from_short(a, month, e.name)))
            ui.label('Click a slice to see its transactions.').classes('text-xs text-gray-500')
    with ui.row().classes('w-full gap-3'):
        with ui.card().classes('flex-1 min-w-[300px]').props('flat bordered'):
            with ui.row().classes('items-center gap-2'):
                ui.label('Bank balances').classes('font-semibold')
                provenance('Current balance')
            by_name = {x.name: x for x in a.accounts}
            for name, bal in d['banks']:
                with ui.row().classes('w-full justify-between cursor-pointer hover:bg-gray-50').on(
                        'click', lambda _, n=name: balance_dialog(a, by_name[n])):
                    ui.label(name).classes('text-sm')
                    ui.label(money(bal)).classes('text-sm font-medium')
            ui.separator()
            with ui.row().classes('items-center gap-2'):
                ui.label('Credit card balances').classes('font-semibold')
                provenance('Current balance')
            for name, bal in d['cards']:
                with ui.row().classes('w-full justify-between cursor-pointer hover:bg-gray-50').on(
                        'click', lambda _, n=name: balance_dialog(a, by_name[n])):
                    ui.label(name).classes('text-sm')
                    ui.label(money(bal)).classes('text-sm font-medium')
            if not d['cards']:
                ui.label('No credit cards imported.').classes('text-sm text-gray-500')
        with ui.card().classes('flex-1 min-w-[300px]').props('flat bordered'):
            ui.label('Unusual transactions').classes('font-semibold')
            for x in d['unusual'][:6]:
                with ui.column().classes('gap-0 py-1 cursor-pointer').on('click', lambda _, i=x.txn.id: txn_detail(i)):
                    ui.label(f'{x.txn.date:%b %d} · {x.txn.merchant.title()} · {money(-x.txn.cents)}').classes('text-sm font-medium')
                    ui.label('; '.join(x.reasons)).classes('text-xs text-gray-500')
            if not d['unusual']:
                ui.label('Nothing unusual detected.').classes('text-sm text-gray-500')
        with ui.card().classes('flex-1 min-w-[300px]').props('flat bordered'):
            ui.label('Recurring expenses').classes('font-semibold')
            for r in sorted(d['recurring'], key=lambda r: -r.typical_cents)[:8]:
                with ui.row().classes('w-full justify-between no-wrap'):
                    ui.label(f'{r.merchant.title()} ({r.cadence})').classes('text-sm truncate')
                    ui.label(money(r.typical_cents)).classes('text-sm')
            ui.link('Subscriptions & recurring →', '/cashflow').classes('text-sm')


# --------------------------------------------------------------------------- annual
def annual_view(a: Analytics) -> None:
    years = reporting.years_available(a)
    select = ui.select(years, value=years[0], label='Year').classes('w-32')
    holder = ui.column().classes('w-full gap-3')

    def render(year: int) -> None:
        holder.clear()
        with holder:
            _annual(a, year)

    select.on_value_change(lambda e: render(e.value))
    render(years[0])


def _annual(a: Analytics, year: int) -> None:
    y = reporting.year_summary(a, year)
    note = f' ({y["months"]} months so far)' if y['partial'] else ''
    with ui.row().classes('w-full gap-3'):
        stat('Gross income (profile)', dollars(y['gross_income_profile']), 'Assumption', 'Salaries + bonuses you entered')
        stat('Net income' + note, money(y['net_income']), 'Actual', 'Take-home deposits',
             on_click=lambda: show_measure(a, 'income', year=year))
        stat('Expenses' + note, money(y['expenses']), 'Actual',
             f'{pct((y["expenses"] - y["prev_expenses"]) / y["prev_expenses"] * 100, sign=True)} vs. {year - 1}'
             if y['prev_expenses'] else None, on_click=lambda: show_measure(a, 'expenses', year=year))
        stat('Savings', money(y['savings']), 'Actual', on_click=lambda: show_measure(a, 'net', year=year))
    with ui.row().classes('w-full gap-3'):
        stat('Invested (from bank)', money(y['contributions']), 'Actual',
             f'+ ~{money(y["payroll_contributions_est"])} payroll 401(k)/HSA (estimate)',
             on_click=lambda: show_measure(a, 'savings', year=year))
        stat('Investment returns', money(y['investment_returns']), 'Estimate', 'Balance change minus contributions')
        stat('Net worth growth', money(y['nw_end'] - y['nw_start']), 'Actual',
             f'{money(y["nw_start"])} → {money(y["nw_end"])}')
        stat('Debt reduction', money(y['debt_start'] - y['debt_end']), 'Actual',
             f'{money(y["debt_start"])} → {money(y["debt_end"])}')
        stat('Retirement account growth', money(y['retirement_end'] - y['retirement_start']), 'Actual')
    with ui.row().classes('w-full gap-3'):
        with ui.card().classes('flex-1 min-w-[460px]').props('flat bordered'):
            ui.label(f'Year-over-year spending by category ({year} vs {year - 1})').classes('font-semibold')
            rows = [r for r in y['yoy'] if r[1] or r[2]][:10]
            bar_line_chart([short_cat(c) for c, _, _ in rows],
                           [{'name': str(year - 1), 'data': [p / 100 for _, _, p in rows], 'itemStyle': {'color': '#94a3b8'}},
                            {'name': str(year), 'data': [t / 100 for _, t, _ in rows]}], '320px',
                           on_column=lambda i: show_measure(a, 'category', year=year, category=rows[i][0]))
        with ui.card().classes('flex-1 min-w-[320px]').props('flat bordered'):
            ui.label('Progress toward goals').classes('font-semibold')
            for g in y['goals']:
                progress = g.current_cents / g.target_cents if g.target_cents else 0
                ui.label(f'{g.name}: {money(g.current_cents)} of {money(g.target_cents)}').classes('text-sm')
                ui.linear_progress(value=min(1, progress), show_value=False).props(
                    f'color={"green" if g.on_track else "orange"} rounded size=10px')
            if not y['goals']:
                ui.label('No goals yet.').classes('text-sm text-gray-500')
            ui.link('Annual review →', '/review').classes('text-sm')


# --------------------------------------------------------------------------- net worth
BUCKET_ORDER = ['Cash', 'Investments', 'Retirement', 'Real Estate', 'Other Assets']


def networth_view(a: Analytics) -> None:
    nw = a.networth_now
    with ui.row().classes('w-full gap-3'):
        stat('Net worth', money(nw.net_worth), 'Current balance')
        for bucket in BUCKET_ORDER:
            stat(bucket, money(nw.buckets.get(bucket, 0)), 'Current balance')
        stat('Liabilities', money(nw.total_liabilities), 'Current balance', color='text-red-700')
    networth_history_chart(a)
    ui.link('Accounts, balances and debt payoff →', '/networth').classes('text-sm')


def networth_history_chart(a: Analytics, height: str = '380px') -> None:
    hist = a.networth_history
    if not hist:
        empty('No balance history yet.')
        return
    labels = [h.as_of.strftime('%b %Y') for h in hist]
    series = [{'name': b, 'type': 'line', 'stack': 'assets', 'areaStyle': {}, 'showSymbol': False,
               'data': [h.buckets.get(b, 0) / 100 for h in hist]} for b in BUCKET_ORDER]
    series.append({'name': 'Liabilities', 'type': 'line', 'showSymbol': False, 'areaStyle': {'opacity': 0.25},
                   'data': [-h.total_liabilities / 100 for h in hist], 'itemStyle': {'color': '#dc2626'}})
    series.append({'name': 'Net worth', 'type': 'line', 'data': [h.net_worth / 100 for h in hist],
                   'lineStyle': {'width': 3, 'color': '#111827'}, 'itemStyle': {'color': '#111827'}, 'showSymbol': False})
    echart({'legend': {'top': 0}, 'xAxis': {'type': 'category', 'data': labels, 'boundaryGap': False},
            'yAxis': money_axis(), 'series': series}, height)
    with ui.row().classes('items-center gap-2'):
        provenance('Actual')
        ui.label('Month-end balances rebuilt from statements, holdings and transactions; manual values (home, car) '
                 'carry forward between entries.').classes('text-xs text-gray-500')


# --------------------------------------------------------------------------- retirement
async def retirement_view(a: Analytics) -> None:
    ret = a.retirement
    if ret is None:
        empty('Add a date of birth and retirement age for at least one adult to see retirement projections.',
              '/settings', 'Open Settings > Profile')
        return
    mc = await compute(lambda: a.monte_carlo)
    inputs = a.plan_inputs()
    primary = inputs.primary
    projected_age = await compute(projected_retirement_age, inputs)
    threshold = a.assumptions['retirement']['success_threshold_pct']
    with ui.row().classes('w-full gap-3'):
        stat('Target retirement age', f'{primary.retirement_age} ({ret.retirement_year})', 'Assumption', primary.name)
        stat('Projected retirement age', str(projected_age) if projected_age else 'after 75', 'Estimate',
             'Earliest age the plan is funded at the expected return')
        stat('Required corpus', dollars(ret.corpus_required), 'Estimate', f'{dollars(ret.corpus_required_today)} in today\'s dollars')
        stat('Projected corpus', dollars(ret.corpus_at_retirement), 'Estimate',
             f'{dollars(ret.corpus_at_retirement_today)} in today\'s dollars')
    with ui.row().classes('w-full gap-3'):
        surplus = ret.gap <= 0
        stat('Funding surplus' if surplus else 'Funding gap', dollars(abs(ret.gap)), 'Estimate',
             None if surplus else f'Save ~{dollars(ret.additional_monthly_savings_today)}/month more (today\'s $)',
             'text-green-700' if surplus else 'text-red-700')
        stat('Annual retirement expenses', dollars(ret.first_year_expenses), 'Estimate',
             f'First year, nominal ({dollars(ret.first_year_expenses / ret.retirement_price_index)} today)')
        stat('Retirement income (SS, pension)', dollars(ret.first_year_income), 'Estimate',
             f'Inflation-adjusted: {dollars(ret.first_year_income / ret.retirement_price_index)} in today\'s dollars')
        stat('Probability of success', pct(mc.success_rate, 0) if mc else '—', 'Estimate',
             f'Target ≥ {threshold:.0f}% · {mc.runs:,} simulations' if mc else None,
             'text-green-700' if mc and mc.success_rate >= threshold else 'text-orange-700')
        stat('Depletion age', str(ret.depletion_age) if ret.depletion_age else 'Not depleted', 'Estimate',
             'Expected path (median returns)')
    if mc:
        with ui.card().classes('w-full').props('flat bordered'):
            with ui.row().classes('items-center gap-2'):
                ui.label('Portfolio range across simulations (today\'s dollars)').classes('font-semibold')
                provenance('Estimate')
            ages = mc.ages
            p = mc.percentiles_real
            series = [{'name': '10th percentile', 'type': 'line', 'data': [round(v) for v in p['p10']], 'showSymbol': False,
                       'lineStyle': {'type': 'dashed'}},
                      {'name': 'Median', 'type': 'line', 'data': [round(v) for v in p['p50']], 'showSymbol': False,
                       'lineStyle': {'width': 3}},
                      {'name': '90th percentile', 'type': 'line', 'data': [round(v) for v in p['p90']], 'showSymbol': False,
                       'lineStyle': {'type': 'dashed'}}]
            echart({'legend': {'top': 0}, 'xAxis': {'type': 'category', 'data': ages, 'name': 'Age'},
                    'yAxis': money_axis(), 'series': series}, '320px')
            ui.label('Chance money lasts to age: ' + ' · '.join(f'{k}: {v:.0f}%' for k, v in mc.survival_by_age.items())
                     ).classes('text-sm')
    ui.link('Scenarios, stress tests, Social Security and withdrawal strategy →', '/retirement').classes('text-sm')
