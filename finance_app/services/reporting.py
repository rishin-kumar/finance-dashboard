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

"""Period summaries shared by the dashboards and exported reports."""
from __future__ import annotations

from datetime import date

from ..engine import budget as budget_engine
from ..engine import categories as cat
from ..services.profile import adults
from .analytics import Analytics


def month_dashboard(a: Analytics, month: str) -> dict:
    s = a.month_summary(month)
    report = a.budget_report(month)
    y, m = (int(p) for p in month.split('-'))
    month_txns = [t for t in a.posted if t.month == month]
    cards, banks = [], []
    for acct in a.accounts:
        if acct.closed:
            continue
        if acct.type == 'credit_card':
            cards.append((acct.name, acct.current_balance))
        elif acct.type in ('checking', 'savings', 'money_market', 'cd'):
            banks.append((acct.name, acct.current_balance))
    unusual = [x for x in a.anomalies if x.txn.month == month] or [x for x in a.anomalies][:5]
    return {
        'month': month, 'income': s.income_cents, 'expenses': s.expense_cents, 'net': s.net_cents,
        'savings_rate': s.savings_rate, 'contributions': s.savings_contrib_cents,
        'budget_total': report.total_budget_cents, 'budget_actual': report.budgeted_actual_cents,
        'budget_rows': report.rows, 'is_current': report.is_current_month,
        'forecast': report.budgeted_forecast_cents,
        'top_categories': budget_engine.top_categories(a.posted, month, 8),
        'cards': cards, 'banks': banks, 'unusual': unusual,
        'recurring': [r for r in a.recurring if not r.is_income and r.cadence in ('monthly', 'weekly', 'biweekly')],
        'txn_count': len(month_txns), 'first_day': date(y, m, 1),
    }


def year_summary(a: Analytics, year: int) -> dict:
    txns = [t for t in a.posted if t.date.year == year]
    prev = [t for t in a.posted if t.date.year == year - 1]
    income = sum(t.cents for t in txns if t.kind == cat.INCOME)
    expenses = sum(t.spend_cents for t in txns if t.kind in (cat.EXPENSE, cat.REFUND))
    contributions = -sum(t.cents for t in txns if t.kind == cat.SAVINGS and t.cents < 0)
    end = min(date(year, 12, 31), a.today)
    start = date(year - 1, 12, 31)
    nw_start, nw_end = a.networth_on(start), a.networth_on(end)
    inv = ('Investments', 'Retirement')
    inv_start = sum(nw_start.buckets.get(b, 0) for b in inv)
    inv_end = sum(nw_end.buckets.get(b, 0) for b in inv)
    months = end.month if end.year == year else 12
    payroll = round(a.payroll_contrib_monthly * 100 * months)
    returns = inv_end - inv_start - contributions - payroll
    this_cat = budget_engine.year_spend_by_category(a.posted, year)
    last_cat = budget_engine.year_spend_by_category(a.posted, year - 1)
    yoy = sorted(((c, this_cat.get(c, 0), last_cat.get(c, 0)) for c in set(this_cat) | set(last_cat)),
                 key=lambda x: -abs(x[1] - x[2]))
    gross = sum(float(m.get('gross_salary') or 0) + float(m.get('annual_bonus') or 0) for m in adults(a.profile))
    return {
        'year': year, 'partial': end < date(year, 12, 31), 'months': months,
        'gross_income_profile': gross, 'net_income': income, 'expenses': expenses, 'savings': income - expenses,
        'contributions': contributions, 'payroll_contributions_est': payroll, 'investment_returns': returns,
        'prev_expenses': sum(t.spend_cents for t in prev if t.kind in (cat.EXPENSE, cat.REFUND)),
        'nw_start': nw_start.net_worth, 'nw_end': nw_end.net_worth,
        'debt_start': nw_start.total_liabilities, 'debt_end': nw_end.total_liabilities,
        'retirement_start': nw_start.buckets.get('Retirement', 0), 'retirement_end': nw_end.buckets.get('Retirement', 0),
        'yoy': yoy, 'goals': a.goals,
    }


def years_available(a: Analytics) -> list[int]:
    years = sorted({t.date.year for t in a.posted}, reverse=True)
    return years or [a.today.year]
