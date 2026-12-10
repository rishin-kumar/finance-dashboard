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

"""Alerts, the prioritized action plan, forecasts and the annual review."""
from __future__ import annotations

import calendar
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from ..engine import budget as budget_engine
from ..engine import categories as cat
from ..engine.assumptions import scenario_returns
from ..engine.models import LIABILITY_TYPES
from ..engine.networth import future_value
from ..engine.retirement import deterministic
from .analytics import Analytics
from .profile import adults

SEVERITY_RANK = {'info': 0, 'warning': 1, 'critical': 2}
ALERT_TYPES = {
    'spending_spike': 'Category spending above average', 'over_budget': 'Monthly budget exceeded',
    'savings_rate': 'Savings rate declined', 'emergency_fund': 'Emergency fund below target',
    'allocation_drift': 'Investment allocation drift', 'retirement': 'Retirement plan at risk',
    'payment_due': 'Loan or bill payment due', 'insurance_renewal': 'Insurance renewal',
    'contribution_target': 'Retirement contribution target', 'net_worth_drop': 'Net worth decline',
    'unusual_transaction': 'Unusual transaction', 'duplicate': 'Possible duplicate charge',
    'subscription_price': 'Subscription price increase', 'reconciliation': 'Statement did not reconcile',
    'estate': 'Estate planning reminder', 'goal': 'Goal behind schedule', 'data': 'Data needs attention',
}


@dataclass
class Alert:
    key: str
    alert_type: str
    severity: str
    message: str
    link: str = '/'


def build_alerts(a: Analytics, include_monte_carlo: bool = False) -> list[Alert]:
    alerts: list[Alert] = []
    month = a.current_month
    report = a.budget_report(month)
    for row in report.rows:
        if row.avg_12m_cents and row.actual_cents > row.avg_12m_cents * 1.25 and row.actual_cents - row.avg_12m_cents > 5000:
            pct = (row.actual_cents / row.avg_12m_cents - 1) * 100
            alerts.append(Alert(f'spike:{row.category}:{month}', 'spending_spike', 'warning' if pct > 50 else 'info',
                                f'{row.category.split(" > ")[-1]} spending is {pct:.0f}% higher than your monthly average '
                                f'(${row.actual_cents / 100:,.0f} vs ${row.avg_12m_cents / 100:,.0f}).', '/budget'))
    if report.total_budget_cents and report.budgeted_forecast_cents > report.total_budget_cents:
        over_now = report.budgeted_actual_cents > report.total_budget_cents
        alerts.append(Alert(f'over_budget:{month}', 'over_budget', 'warning',
                            ('Monthly expenses have exceeded the budget' if over_now else
                             'Monthly expenses are on pace to exceed the budget') +
                            f' (${report.budgeted_forecast_cents / 100:,.0f} forecast vs ${report.total_budget_cents / 100:,.0f} '
                            'across budgeted categories).',
                            '/budget'))
    s = a.complete_summaries
    if len(s) >= 6:
        def rate(ms): return sum(m.net_cents for m in ms) / max(1, sum(m.income_cents for m in ms)) * 100
        now, before = rate(s[-3:]), rate(s[-6:-3])
        if now < before - 5:
            alerts.append(Alert(f'savings_rate:{s[-1].month}', 'savings_rate', 'warning',
                                f'Your savings rate has declined to {now:.0f}% (from {before:.0f}% the prior 3 months).', '/cashflow'))
    ef = a.emergency
    if ef.essential_monthly_cents and not ef.adequate:
        alerts.append(Alert(f'ef:{month}', 'emergency_fund', 'critical' if ef.months_covered < 1 else 'warning',
                            f'Emergency fund covers {ef.months_covered:.1f} months; target is {ef.recommended_months} '
                            f'(${ef.gap_cents / 100:,.0f} short).', '/risk'))
    if a.portfolio.total_cents and abs(a.allocation_check['drift_pct']) > 10:
        alerts.append(Alert(f'drift:{month}', 'allocation_drift', 'warning',
                            f'Stock allocation is {a.allocation_check["actual_stocks_pct"]:.0f}% vs a '
                            f'{a.allocation_check["target_stocks_pct"]:.0f}% target: consider rebalancing.', '/investments'))
    ret = a.retirement
    if ret and ret.gap > 0:
        alerts.append(Alert(f'retirement_gap:{month}', 'retirement', 'critical',
                            f'Your retirement corpus is projected to be insufficient by ${ret.gap:,.0f} '
                            f'(about ${ret.additional_monthly_savings_today:,.0f}/month more savings in today\'s dollars).',
                            '/retirement'))
    if include_monte_carlo and a.monte_carlo:
        threshold = a.assumptions['retirement']['success_threshold_pct']
        if a.monte_carlo.success_rate < threshold:
            alerts.append(Alert(f'retirement_mc:{month}', 'retirement', 'warning',
                                f'Retirement success probability is {a.monte_carlo.success_rate:.0f}% '
                                f'(target {threshold:.0f}%).', '/retirement'))
    for r in a.recurring:
        if r.is_income:
            continue
        days = (r.next_expected - a.today).days
        if 0 <= days <= 5 and (r.category in ('Housing > Mortgage or rent', 'Financial Commitments > Loan payments',
                                              'Transportation > Car payments') or r.typical_cents >= 50000):
            alerts.append(Alert(f'due:{r.merchant}:{r.next_expected}', 'payment_due', 'info',
                                f'{r.merchant.title()} payment (~${r.typical_cents / 100:,.0f}) is expected around '
                                f'{r.next_expected:%b %d}.', '/cashflow'))
        if r.is_subscription and r.price_change_pct and r.price_change_pct > 2 and (a.today - r.last_date).days <= 45:
            alerts.append(Alert(f'price:{r.merchant}:{r.last_date}', 'subscription_price', 'info',
                                f'{r.merchant.title()} went up {r.price_change_pct:.0f}% to ${r.last_cents / 100:,.2f} '
                                f'({r.cadence}).', '/cashflow'))
    for gap in a.insurance_gaps:
        if 'renews on' in gap.message:
            alerts.append(Alert(f'renew:{gap.policy_type}:{gap.message[-12:]}', 'insurance_renewal', 'info', gap.message, '/risk'))
    if a.today.month >= 10:
        for m in adults(a.profile):
            target = float(m.get('ira_annual') or 0)
            if target:
                ytd = sum(-t.cents for t in a.posted if t.category == cat.RETIREMENT_CONTRIB and t.date.year == a.today.year) / 100
                if ytd < target:
                    alerts.append(Alert(f'contrib:{m.get("name")}:{a.today.year}', 'contribution_target', 'warning',
                                        f'IRA contributions this year are ${ytd:,.0f} of the ${target:,.0f} target for '
                                        f'{m.get("name") or "you"}.', '/retirement'))
    hist = a.networth_history
    if len(hist) >= 2 and hist[-2].net_worth > 0:
        change = (hist[-1].net_worth - hist[-2].net_worth) / hist[-2].net_worth * 100
        if change < -5:
            alerts.append(Alert(f'nw_drop:{hist[-1].as_of:%Y-%m}', 'net_worth_drop', 'warning',
                                f'Net worth fell {abs(change):.1f}% since last month.', '/networth'))
    for anomaly in a.anomalies[:5]:
        t = anomaly.txn
        alerts.append(Alert(f'anomaly:{t.id}', 'unusual_transaction', 'warning' if anomaly.score >= 2 else 'info',
                            f'Unusual: ${-t.amount:,.2f} at {t.merchant.title()} on {t.date:%b %d} '
                            f'({"; ".join(anomaly.reasons)}).', '/transactions'))
    for dup in a.duplicates[:5]:
        alerts.append(Alert(f'dup:{dup.txns[0].id}', 'duplicate', 'info', f'Possible duplicate: {dup.reason}.', '/transactions'))
    for stmt in a.store.query("SELECT file_name, reconcile_diff_cents FROM statements WHERE reconciled = 0"):
        alerts.append(Alert(f'recon:{stmt["file_name"]}', 'reconciliation', 'warning',
                            f'{stmt["file_name"]} did not reconcile (difference ${(stmt["reconcile_diff_cents"] or 0) / 100:,.2f}). '
                            'Some transactions may be missing or mis-signed.', '/import'))
    for reminder in a.estate_reminders:
        alerts.append(Alert(f'estate:{reminder.item}', 'estate', reminder.severity, reminder.message, '/estate'))
    for goal in a.goals:
        if not goal.on_track and goal.target_date:
            alerts.append(Alert(f'goal:{goal.id}', 'goal', 'info', f'Goal "{goal.name}": {goal.note}', '/goals'))
    for account in a.accounts_missing_balance:
        alerts.append(Alert(f'nobal:{account.id}', 'data', 'info',
                            f'{account.name} has no known balance yet; add one so net worth is complete.', '/accounts'))
    return alerts


def sync_alerts(a: Analytics, alerts: list[Alert]) -> list[Alert]:
    """Persist alerts and return those that should notify now, honoring the
    user's severity filter, disabled types and repeat frequency."""
    settings = a.settings
    min_rank = SEVERITY_RANK.get(settings.get('alert_min_severity', 'info'), 0)
    disabled = set(settings.get('alert_disabled_types') or [])
    repeat_days = int(settings.get('alert_repeat_days') or 7)
    now = datetime.now().isoformat(timespec='seconds')
    existing = {r['key']: r for r in a.store.rows('alerts', 'key')}
    to_notify = []
    with a.store.tx('viewer', bump=False) as conn:
        for alert in alerts:
            row = existing.get(alert.key)
            if row is None:
                conn.execute('INSERT INTO alerts(key, alert_type, severity, message, first_seen, last_seen) VALUES (?,?,?,?,?,?)',
                             (alert.key, alert.alert_type, alert.severity, alert.message, now, now))
            else:
                conn.execute('UPDATE alerts SET message = ?, severity = ?, last_seen = ? WHERE key = ?',
                             (alert.message, alert.severity, now, alert.key))
            if alert.alert_type in disabled or SEVERITY_RANK[alert.severity] < min_rank or (row and row['dismissed']):
                continue
            last = row['last_notified'] if row else None
            if last is None or datetime.fromisoformat(last) < datetime.now() - timedelta(days=repeat_days):
                to_notify.append(alert)
                conn.execute('UPDATE alerts SET last_notified = ? WHERE key = ?', (now, alert.key))
    return to_notify


def visible_alerts(a: Analytics, alerts: list[Alert]) -> list[Alert]:
    settings = a.settings
    min_rank = SEVERITY_RANK.get(settings.get('alert_min_severity', 'info'), 0)
    disabled = set(settings.get('alert_disabled_types') or [])
    dismissed = {r['key'] for r in a.store.query('SELECT key FROM alerts WHERE dismissed = 1')}
    result = [x for x in alerts if x.alert_type not in disabled and SEVERITY_RANK[x.severity] >= min_rank
              and x.key not in dismissed]
    return sorted(result, key=lambda x: -SEVERITY_RANK[x.severity])


# --------------------------------------------------------------------------- action plan
@dataclass
class Action:
    title: str
    detail: str
    priority: int                  # 1 = do first
    horizon: str                   # this month | this quarter | this year
    impact: str
    impact_value: float = 0.0      # estimated long-term $ impact (today's dollars)
    link: str = '/'


def action_plan(a: Analytics) -> list[Action]:
    actions: list[Action] = []
    years = max(1, int((a.primary or {}).get('retirement_age') or 65) - a.primary_age)
    real = scenario_returns(a.assumptions)['stocks'] * 0.7 + scenario_returns(a.assumptions)['bonds'] * 0.3 \
        - a.assumptions['inflation']['general']
    fv_monthly = lambda m: future_value(0, m, real, years * 12)  # noqa: E731
    taxes = a.tax_summary
    if taxes['employer_match_missed'] > 0:
        missed = taxes['employer_match_missed']
        actions.append(Action('Capture your full employer 401(k) match',
                              f'Raise your contribution to at least the match limit: ${missed:,.0f}/yr of free money.',
                              1, 'this month', f'~${fv_monthly(missed / 12):,.0f} more at retirement', fv_monthly(missed / 12),
                              '/retirement'))
    for account in a.accounts:
        if account.type in ('credit_card', 'personal_loan') and account.current_balance > 50000 \
                and account.id not in a.cards_paid_in_full:
            rate = account.interest_rate or (22.0 if account.type == 'credit_card' else 11.0)
            if rate >= 8:
                interest = account.current_balance / 100 * rate / 100
                actions.append(Action(f'Pay down {account.name}', f'${account.current_balance / 100:,.0f} at ~{rate:.0f}% APR '
                                      f'costs about ${interest:,.0f}/yr. Paying it off is a guaranteed {rate:.0f}% return.',
                                      1, 'this quarter', f'save ~${interest:,.0f}/yr in interest', interest * 5, '/networth'))
    ef = a.emergency
    if ef.essential_monthly_cents and not ef.adequate:
        monthly = ef.gap_cents / 100 / 12
        actions.append(Action(f'Build emergency savings to {ef.recommended_months} months of essential expenses',
                              f'Set aside ${monthly:,.0f}/month for 12 months (gap ${ef.gap_cents / 100:,.0f}). Keep it in a '
                              'high-yield savings account.', 2, 'this year', 'protects against job loss without debt',
                              ef.gap_cents / 100, '/risk'))
    report = a.budget_report(budget_engine.shift_month(a.current_month, -1))
    trims = [r for r in report.rows if r.category in cat.DISCRETIONARY_CATEGORIES and r.avg_12m_cents
             and r.actual_cents > (r.budget_cents or r.avg_12m_cents) * 1.1
             and r.increase_type != 'one-time']  # a single large purchase is not a monthly habit to cut
    for row in sorted(trims, key=lambda r: -(r.actual_cents - (r.budget_cents or r.avg_12m_cents)))[:2]:
        cut = round((row.actual_cents - (row.budget_cents or row.avg_12m_cents)) / 100, -1) or 50
        actions.append(Action(f'Reduce {row.category.split(" > ")[-1].lower()} by ${cut:,.0f}/month',
                              row.explanation or f'Last month was above {"budget" if row.budget_cents else "average"}.',
                              3, 'this month', f'~${fv_monthly(cut):,.0f} at retirement if invested', fv_monthly(cut), '/budget'))
    ret = a.retirement
    if ret and ret.gap > 0:
        monthly = ret.additional_monthly_savings_today
        actions.append(Action(f'Increase retirement savings by ${monthly:,.0f}/month',
                              f'The plan is short ${ret.gap:,.0f} (nominal) at retirement. Raising contributions, working '
                              'longer, or lowering retirement spending all close the gap.', 2, 'this quarter',
                              f'closes a ${ret.gap / ret.retirement_price_index:,.0f} gap (today\'s dollars)',
                              ret.gap / ret.retirement_price_index, '/retirement'))
    if a.portfolio.total_cents and abs(a.allocation_check['drift_pct']) > 10:
        actions.append(Action('Rebalance your investment allocation', a.allocation_check['verdict'], 3, 'this quarter',
                              'keeps risk in line with your plan', 0, '/investments'))
    if a.portfolio.weighted_expense_ratio and a.portfolio.weighted_expense_ratio > 0.5:
        fees = a.portfolio.annual_fee_cents / 100
        actions.append(Action('Lower investment fees', f'Weighted expense ratio {a.portfolio.weighted_expense_ratio:.2f}% '
                              f'(~${fees:,.0f}/yr). Low-cost index funds often cost under 0.10%.', 3, 'this year',
                              f'save ~${fees * 0.7:,.0f}/yr', fv_monthly(fees * 0.7 / 12), '/investments'))
    for gap in a.insurance_gaps:
        if gap.severity == 'critical':
            actions.append(Action(f'Close insurance gap: {gap.policy_type.replace("_", " ")}', gap.message, 2,
                                  'this month', 'protects your plan from a catastrophic loss', 0, '/risk'))
    for opp in taxes['opportunities'][:3]:
        if 'employer match' in opp.title.lower():
            continue
        actions.append(Action(opp.title, opp.detail, 3, 'this year',
                              f'~${opp.estimated_annual_impact:,.0f}/yr' if opp.estimated_annual_impact else 'tax savings',
                              (opp.estimated_annual_impact or 0) * 5, '/tax'))
    subs = [r for r in a.recurring if r.is_subscription]
    if subs:
        total = sum(r.annual_cents for r in subs) / 100
        actions.append(Action('Review subscriptions', f'{len(subs)} subscriptions cost ${total:,.0f}/yr. Cancel any you do not use.',
                              4, 'this month', f'up to ${total:,.0f}/yr', 0, '/cashflow'))
    for reminder in a.estate_reminders[:2]:
        if reminder.severity == 'warning':
            actions.append(Action(f'Estate: {reminder.item}', reminder.message, 4, 'this year',
                                  'protects your family', 0, '/estate'))
    if a.lifestyle.get('detected'):
        actions.append(Action('Watch lifestyle inflation', a.lifestyle['message'], 3, 'this year',
                              f'~${a.lifestyle["retirement_impact_today"]:,.0f} by retirement',
                              a.lifestyle['retirement_impact_today'], '/cashflow'))
    actions.sort(key=lambda x: (x.priority, -x.impact_value))
    return actions


# --------------------------------------------------------------------------- forecasts
def cashflow_forecast(a: Analytics, months: int = 12) -> list[dict]:
    """Next N months. Income: median of the last 6 complete months (with salary
    growth). Expenses: per-category 12-month average, scaled by seasonality
    (same month last year vs. the average) when 12+ months exist."""
    history = a.complete_summaries
    if not history:
        return []
    spend = budget_engine.spend_by_month_category(a.posted)
    recent = [s.month for s in history[-12:]]
    categories = {c for m in recent for c in spend.get(m, {})}
    avg = {c: statistics.fmean(spend.get(m, {}).get(c, 0) for m in recent) for c in categories}
    total_avg = sum(avg.values()) or 1
    income_base = statistics.median(s.income_cents for s in history[-6:])
    growth = a.assumptions['income']['salary_growth_pct'] / 100
    result = []
    for i in range(1, months + 1):
        month = budget_engine.shift_month(a.current_month, i - 1)
        last_year = budget_engine.shift_month(month, -12)
        seasonal = 1.0
        if len(history) >= 12 and last_year in spend:
            seasonal = max(0.6, min(1.6, sum(spend[last_year].values()) / total_avg))
        expenses = round(total_avg * seasonal)
        income = round(income_base * (1 + growth) ** (i / 12))
        result.append({'month': month, 'income_cents': income, 'expense_cents': expenses, 'net_cents': income - expenses,
                       'label': 'Estimate'})
    return result


def networth_forecast(a: Analytics, years: int = 10) -> list[dict]:
    """Net worth path: portfolio from the deterministic retirement model; home
    value grows with housing inflation; debts follow their amortization."""
    inputs = a.plan_inputs()
    snap = a.networth_now
    housing = a.assumptions['inflation']['housing'] / 100
    real_estate = snap.buckets.get('Real Estate', 0) / 100
    other_assets = snap.buckets.get('Other Assets', 0) / 100
    cash = snap.buckets.get('Cash', 0) / 100
    rows = deterministic(inputs).rows if inputs else []
    start_portfolio = sum(inputs.balances.values()) if inputs else 0.0
    debt_by_year: dict[int, float] = defaultdict(float)
    for plan in a.debt_plans:
        for y in range(years + 1):
            target = date(a.today.year + y, a.today.month, 1)
            remaining = next((bal for d, bal in plan.schedule if d >= target), 0) if plan.schedule else plan.balance_cents
            debt_by_year[y] += (plan.balance_cents if y == 0 else remaining) / 100
    other_debts = snap.total_liabilities / 100 - debt_by_year.get(0, 0.0)
    result = []
    for y in range(years + 1):
        portfolio = rows[y].start_balance if y < len(rows) else start_portfolio
        price = rows[y].price_index if y < len(rows) else 1.0
        value = cash + portfolio + real_estate * (1 + housing) ** y + other_assets * 0.92 ** y \
            - debt_by_year.get(y, 0.0) - max(0.0, other_debts)
        result.append({'year': a.today.year + y, 'net_worth': round(value), 'net_worth_today': round(value / price),
                       'portfolio': round(portfolio), 'label': 'Actual' if y == 0 else 'Estimate'})
    return result


# --------------------------------------------------------------------------- annual plan & review
def plan_snapshot(a: Analytics) -> dict:
    """The plan for the current year, saved so the year-end review can compare."""
    report_months = [f'{a.today.year}-{m:02d}' for m in range(1, 13)]
    budget_total = sum(budget_engine.budget_for(a.budgets, c, m) or 0 for m in report_months
                       for c in {b['category'] for b in a.budgets}) / 100
    ret = a.retirement
    inputs = a.plan_inputs()
    expected_return = scenario_returns(a.assumptions)
    alloc = a.portfolio.allocation
    exp_ret = (alloc.get('stocks', 60) * expected_return['stocks'] + alloc.get('bonds', 30) * expected_return['bonds']
               + alloc.get('cash', 10) * expected_return['cash']) / 100
    year_end_row = ret.rows[0] if ret and ret.rows else None
    income = a.trailing['annualized_income_cents'] / 100 * (1 + a.assumptions['income']['salary_growth_pct'] / 100)
    expenses = budget_total or a.trailing['annualized_expense_cents'] / 100
    return {
        'year': a.today.year, 'created': a.today.isoformat(),
        'expected_income': round(income), 'expected_expenses': round(expenses),
        'savings_target': round(income * float(a.profile.get('savings_target_pct') or 20) / 100),
        'start_net_worth': a.networth_now.net_worth / 100,
        'start_investments': sum(inputs.balances.values()) if inputs else 0,
        'expected_investment_return_pct': round(exp_ret, 2),
        'expected_net_worth_end': round(a.networth_now.net_worth / 100 + (income - expenses)
                                        + (sum(inputs.balances.values()) if inputs else 0) * exp_ret / 100),
        'retirement_balance_target_end': round(year_end_row.end_balance) if year_end_row else None,
        'basis': 'saved plan',
    }


def ensure_plan_snapshot(a: Analytics) -> None:
    if a.store.get_json('plan_snapshots', 'year', a.today.year) is None and a.posted:
        a.store.put_json('plan_snapshots', 'year', a.today.year, plan_snapshot(a))


def _status(actual: float, target: float, higher_is_better: bool = True) -> str:
    if not target:
        return 'n/a'
    ratio = actual / target
    if not higher_is_better:
        ratio = 2 - ratio
    return 'ahead of schedule' if ratio > 1.05 else 'on schedule' if ratio >= 0.95 else 'falling behind'


def annual_review(a: Analytics, year: int) -> dict:
    plan = a.store.get_json('plan_snapshots', 'year', year)
    year_txns = [t for t in a.posted if t.date.year == year]
    income = sum(t.cents for t in year_txns if t.kind == cat.INCOME) / 100
    expenses = sum(t.spend_cents for t in year_txns if t.kind in (cat.EXPENSE, cat.REFUND)) / 100
    savings = income - expenses
    start, end = date(year - 1, 12, 31), min(date(year, 12, 31), a.today)
    nw_start, nw_end = a.networth_on(start), a.networth_on(end)
    invest_types = ('Investments', 'Retirement')
    inv_start = sum(nw_start.buckets.get(b, 0) for b in invest_types) / 100
    inv_end = sum(nw_end.buckets.get(b, 0) for b in invest_types) / 100
    months_in_year = (end.month if end.year == year else 12)
    contributions = sum(-t.cents for t in year_txns if t.kind == cat.SAVINGS and t.cents < 0) / 100 \
        + a.payroll_contrib_monthly * months_in_year
    market_growth = inv_end - inv_start - contributions
    prior_txns = [t for t in a.posted if t.date.year == year - 1]
    if plan is None:
        # No plan was saved for this year: annualize the prior year's actuals (needs 3+ months).
        prior_months = len({t.month for t in prior_txns}) or 0
        scale = 12 / prior_months if prior_months >= 3 else 0
        prior_income = sum(t.cents for t in prior_txns if t.kind == cat.INCOME) / 100 * scale
        prior_exp = sum(t.spend_cents for t in prior_txns if t.kind in (cat.EXPENSE, cat.REFUND)) / 100 * scale
        growth = 1 + a.assumptions['income']['salary_growth_pct'] / 100
        plan = {'expected_income': prior_income * growth if prior_income else income,
                'expected_expenses': prior_exp * (1 + a.assumptions['inflation']['general'] / 100) if prior_exp else expenses,
                'savings_target': (prior_income * growth if prior_income else income) * float(a.profile.get('savings_target_pct') or 20) / 100,
                'expected_investment_return_pct': 6.0, 'start_investments': inv_start,
                'expected_net_worth_end': nw_start.net_worth / 100
                + (prior_income * growth if prior_income else income) * float(a.profile.get('savings_target_pct') or 20) / 100
                + inv_start * 0.06,
                'retirement_balance_target_end': inv_start * 1.06 + contributions,
                'basis': 'estimated from the prior year (no saved plan for this year)'}
    months = [f'{year}-{m:02d}' for m in range(1, 13)]
    budgeted_categories = {b['category'] for b in a.budgets}
    elapsed_months = [m for m in months if m <= a.current_month]
    budget_total = sum(budget_engine.budget_for(a.budgets, c, m) or 0 for m in elapsed_months
                       for c in budgeted_categories) / 100
    budgeted_spend = sum(t.spend_cents for t in year_txns if t.kind in (cat.EXPENSE, cat.REFUND)
                         and t.category in budgeted_categories) / 100
    expected_growth = (plan.get('start_investments') or inv_start) * (plan.get('expected_investment_return_pct') or 6) / 100
    retirement_end = nw_end.buckets.get('Retirement', 0) / 100 + nw_end.buckets.get('Investments', 0) / 100
    items = [
        {'item': 'Income', 'actual': income, 'target': plan['expected_income'], 'status': _status(income, plan['expected_income'])},
        {'item': 'Expenses vs. budget', 'actual': budgeted_spend if budget_total else expenses,
         'target': budget_total or plan['expected_expenses'],
         'status': _status(budgeted_spend if budget_total else expenses, budget_total or plan['expected_expenses'],
                           higher_is_better=False)},
        {'item': 'Savings', 'actual': savings, 'target': plan['savings_target'], 'status': _status(savings, plan['savings_target'])},
        {'item': 'Investment growth (market)', 'actual': market_growth, 'target': expected_growth,
         'status': _status(market_growth, expected_growth) if expected_growth > 0 else 'n/a'},
        {'item': 'Net worth', 'actual': nw_end.net_worth / 100, 'target': plan.get('expected_net_worth_end') or 0,
         'status': _status(nw_end.net_worth / 100, plan.get('expected_net_worth_end') or 0)},
        {'item': 'Retirement progress', 'actual': retirement_end, 'target': plan.get('retirement_balance_target_end') or 0,
         'status': _status(retirement_end, plan.get('retirement_balance_target_end') or 0)},
    ]
    reasons = []
    this_year = budget_engine.year_spend_by_category(a.posted, year)
    last_year = budget_engine.year_spend_by_category(a.posted, year - 1)
    changes = sorted(((c, this_year.get(c, 0) - last_year.get(c, 0)) for c in set(this_year) | set(last_year)),
                     key=lambda x: -abs(x[1]))
    for category, delta in changes[:4]:
        if abs(delta) >= 50000 and last_year:
            reasons.append(f'{category.split(" > ")[-1]} {"rose" if delta > 0 else "fell"} ${abs(delta) / 100:,.0f} vs. {year - 1}.')
    if plan.get('expected_income') and abs(income - plan['expected_income']) / plan['expected_income'] > 0.05:
        reasons.append(f'Income came in ${income - plan["expected_income"]:+,.0f} vs. plan.')
    if expected_growth and abs(market_growth - expected_growth) > expected_growth * 0.25:
        reasons.append(f'Markets {"beat" if market_growth > expected_growth else "trailed"} the assumed return '
                       f'(${market_growth:,.0f} vs ${expected_growth:,.0f} expected).')
    behind = [i for i in items if i['status'] == 'falling behind']
    ahead = [i for i in items if i['status'] == 'ahead of schedule']
    overall = 'falling behind' if len(behind) >= 3 else 'ahead of schedule' if len(ahead) >= 3 and not behind else 'on schedule'
    recommendations = [f'{x.title}: {x.detail}' for x in action_plan(a)[:5]]
    return {'year': year, 'generated': a.today.isoformat(), 'basis': plan.get('basis', 'saved plan'), 'items': items,
            'overall': overall, 'reasons': reasons or ['No single category or income change dominated the year.'],
            'recommendations': recommendations, 'income': income, 'expenses': expenses,
            'top_categories': sorted(this_year.items(), key=lambda x: -x[1])[:8],
            'net_worth_start': nw_start.net_worth / 100, 'net_worth_end': nw_end.net_worth / 100,
            'debt_start': nw_start.total_liabilities / 100, 'debt_end': nw_end.total_liabilities / 100}


def ensure_annual_reviews(a: Analytics) -> None:
    """Automatically generate the review for last year once the year has ended."""
    last_year = a.today.year - 1
    if a.store.get_json('annual_reviews', 'year', last_year) is None and any(t.date.year == last_year for t in a.posted):
        a.store.put_json('annual_reviews', 'year', last_year, annual_review(a, last_year))


def record_health_score(a: Analytics, score: float, components: dict) -> None:
    a.store.put_json('health_scores', 'month', a.current_month, components, {'score': score})


def days_in(month: str) -> int:
    y, m = (int(p) for p in month.split('-'))
    return calendar.monthrange(y, m)[1]


__all__ = ['Alert', 'Action', 'build_alerts', 'sync_alerts', 'visible_alerts', 'action_plan', 'cashflow_forecast',
           'networth_forecast', 'annual_review', 'ensure_annual_reviews', 'ensure_plan_snapshot', 'record_health_score',
           'LIABILITY_TYPES', 'ALERT_TYPES', 'field']
