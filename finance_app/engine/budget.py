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

"""Budget vs. actual analysis with explanations.

For every category and month this module reports the budgeted amount,
actual spend, dollar and percentage variance, the previous month, the same
month last year, the trailing 12-month average, a trend, a month-end
forecast, and a plain-English explanation of what drove any increase
(one-time vs. recurring).
"""
from __future__ import annotations

import calendar
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from . import categories as cat
from .models import Txn


def month_key(d: date) -> str:
    return d.strftime('%Y-%m')


_MONTH_NAMES = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')


def month_label(month: str) -> str:
    """'2026-12' -> 'Dec 2026' (how months are shown everywhere in the app).
    Anything that is not a YYYY-MM key is returned unchanged."""
    try:
        year, mon = str(month).split('-')[:2]
        return f'{_MONTH_NAMES[int(mon) - 1]} {int(year)}'
    except (ValueError, IndexError):
        return str(month)


def shift_month(month: str, delta: int) -> str:
    year, mon = (int(p) for p in month.split('-'))
    index = year * 12 + (mon - 1) + delta
    return f'{index // 12:04d}-{index % 12 + 1:02d}'


def months_between(start: str, end: str) -> list[str]:
    months, current = [], start
    while current <= end:
        months.append(current)
        current = shift_month(current, 1)
    return months


def spend_by_month_category(txns: list[Txn]) -> dict[str, dict[str, int]]:
    """{month: {category: spend_cents}}: expenses minus refunds; transfers excluded."""
    result: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for t in txns:
        if t.kind in (cat.EXPENSE, cat.REFUND) and t.status == 'posted':
            result[t.month][t.category] += t.spend_cents
    return result


def budget_for(budgets: list[dict], category: str, month: str) -> int | None:
    """Month-specific budget overrides the default (``*``) budget."""
    specific = default = None
    for b in budgets:
        if b['category'] != category:
            continue
        if b['month'] == month:
            specific = b['cents']
        elif b['month'] == '*':
            default = b['cents']
    return specific if specific is not None else default


def variance(budget_cents: int | None, actual_cents: int) -> tuple[int | None, float | None]:
    """(dollar variance, percent variance). Positive = over budget.

    >>> variance(80000, 105000)
    (25000, 31.25)
    """
    if budget_cents is None:
        return None, None
    diff = actual_cents - budget_cents
    pct = round(diff / budget_cents * 100, 2) if budget_cents else None
    return diff, pct


def trend_label(values: list[int]) -> tuple[str, float]:
    """Least-squares slope over the series, as % of the mean per month."""
    points = [v for v in values if v is not None]
    if len(points) < 3 or not any(points):
        return 'insufficient data', 0.0
    n = len(points)
    xs = range(n)
    x_mean, y_mean = (n - 1) / 2, sum(points) / n
    denom = sum((x - x_mean) ** 2 for x in xs)
    slope = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, points)) / denom if denom else 0
    pct = slope / y_mean * 100 if y_mean else 0.0
    label = 'rising' if pct > 5 else 'falling' if pct < -5 else 'stable'
    return label, round(pct, 1)


@dataclass
class CategoryReport:
    category: str
    budget_cents: int | None
    actual_cents: int
    variance_cents: int | None
    variance_pct: float | None
    previous_month_cents: int
    same_month_last_year_cents: int | None
    avg_12m_cents: int | None
    trend: str
    trend_pct: float
    forecast_cents: int
    status: str                      # over | under | on-track | no-budget
    above_average: bool
    explanation: str = ''
    increase_type: str | None = None  # one-time | recurring | mixed
    history: list[int] = field(default_factory=list)


@dataclass
class BudgetReport:
    month: str
    rows: list[CategoryReport]
    total_budget_cents: int
    total_actual_cents: int
    total_forecast_cents: int
    is_current_month: bool

    @property
    def budgeted_actual_cents(self) -> int:
        return sum(r.actual_cents for r in self.rows if r.budget_cents is not None)

    @property
    def budgeted_forecast_cents(self) -> int:
        return sum(r.forecast_cents for r in self.rows if r.budget_cents is not None)

    @property
    def total_variance(self) -> tuple[int | None, float | None]:
        """Variance over budgeted categories only (unbudgeted spending has no target)."""
        return variance(self.total_budget_cents or None, self.budgeted_actual_cents)


def budget_report(txns: list[Txn], budgets: list[dict], month: str, today: date | None = None,
                  recurring_merchants: set[str] | None = None) -> BudgetReport:
    today = today or date.today()
    recurring_merchants = recurring_merchants or set()
    spend = spend_by_month_category(txns)
    prior_months = [shift_month(month, -i) for i in range(1, 13)]
    first_data_month = min(spend) if spend else month
    budgeted = {b['category'] for b in budgets}
    active = set(spend.get(month, {})) | budgeted | {c for m in prior_months[:3] for c in spend.get(m, {})}
    active = {c for c in active if cat.is_expense_category(c) or c in budgeted}
    year, mon = (int(p) for p in month.split('-'))
    days_in_month = calendar.monthrange(year, mon)[1]
    is_current = today.year == year and today.month == mon
    elapsed = min(1.0, today.day / days_in_month) if is_current else 1.0
    rows: list[CategoryReport] = []
    for category in sorted(active):
        actual = spend.get(month, {}).get(category, 0)
        budget = budget_for(budgets, category, month)
        diff, pct = variance(budget, actual)
        history_months = [m for m in prior_months if m >= first_data_month]
        history = [spend.get(m, {}).get(category, 0) for m in history_months]
        avg = round(statistics.fmean(history)) if history else None
        previous = spend.get(prior_months[0], {}).get(category, 0)
        last_year = spend.get(shift_month(month, -12), {}).get(category) if shift_month(month, -12) >= first_data_month else None
        trend, trend_pct = trend_label(list(reversed(history[:6])) + [actual if not is_current else None])
        forecast = _forecast_month_end(actual, avg, elapsed) if is_current else actual
        compare = forecast if is_current else actual
        if budget is None:
            status = 'no-budget'
        elif compare > budget * 1.0001:
            status = 'over'
        elif is_current and compare > budget * 0.9:
            status = 'on-track'
        else:
            status = 'under'
        above_avg = bool(avg and actual > avg * 1.2 and actual - avg > 2500)
        row = CategoryReport(category, budget, actual, diff, pct, previous, last_year, avg, trend, trend_pct, forecast,
                             status, above_avg, history=list(reversed(history)))
        if (status == 'over' or above_avg) and actual > 0:
            row.explanation, row.increase_type = explain_increase(txns, category, month, budget, avg,
                                                                  recurring_merchants, spend)
        rows.append(row)
    rows.sort(key=lambda r: -r.actual_cents)
    total_budget = sum(r.budget_cents or 0 for r in rows)
    return BudgetReport(month, rows, total_budget, sum(r.actual_cents for r in rows), sum(r.forecast_cents for r in rows),
                        is_current)


def _forecast_month_end(actual: int, avg: int | None, elapsed: float) -> int:
    """Blend current pace with the historical average for the rest of the month."""
    if elapsed >= 1:
        return actual
    remaining = 1 - elapsed
    estimates = []
    if avg:
        estimates.append(avg * remaining)
    if elapsed >= 0.25:
        estimates.append(actual / elapsed * remaining)
    if not estimates:
        return actual
    return round(actual + sum(estimates) / len(estimates))


def explain_increase(txns: list[Txn], category: str, month: str, budget: int | None, avg: int | None,
                     recurring_merchants: set[str], spend: dict[str, dict[str, int]]) -> tuple[str, str]:
    """Explain what drove spending up: visit frequency, ticket size, large
    one-off purchases, and whether the increase is one-time or recurring."""
    this_month = [t for t in txns if t.month == month and t.category == category and t.kind == cat.EXPENSE]
    prior_months = [shift_month(month, -i) for i in range(1, 7)]
    prior = [t for t in txns if t.month in prior_months and t.category == category and t.kind == cat.EXPENSE]
    actual = sum(-t.cents for t in this_month)
    baseline = budget if budget is not None else (avg or 0)
    excess = actual - baseline
    parts: list[str] = []
    months_with_data = len({t.month for t in prior}) or 1
    avg_count = len(prior) / months_with_data
    if this_month:
        avg_ticket_now = actual / len(this_month)
        avg_ticket_before = (sum(-t.cents for t in prior) / len(prior)) if prior else None
        if avg_count and len(this_month) > avg_count * 1.2:
            parts.append(f'{len(this_month)} transactions vs. about {avg_count:.0f} in a typical month')
        if avg_ticket_before and avg_ticket_now > avg_ticket_before * 1.15:
            parts.append(f'average purchase ${avg_ticket_now / 100:,.0f} vs. ${avg_ticket_before / 100:,.0f} usually')
    by_merchant_now: dict[str, int] = defaultdict(int)
    by_merchant_before: dict[str, float] = defaultdict(float)
    for t in this_month:
        by_merchant_now[t.merchant] += -t.cents
    for t in prior:
        by_merchant_before[t.merchant] += -t.cents / months_with_data
    deltas = sorted(((m, v - by_merchant_before.get(m, 0)) for m, v in by_merchant_now.items()), key=lambda x: -x[1])
    top = [f'{m.title()} (+${d / 100:,.0f})' for m, d in deltas[:3] if d > 1000]
    if top:
        parts.append('biggest increases: ' + ', '.join(top))
    largest = max(this_month, key=lambda t: -t.cents) if this_month else None
    increase_type = 'mixed'
    if largest and excess > 0:
        share = -largest.cents / excess
        if share >= 0.5 and largest.merchant not in recurring_merchants and by_merchant_before.get(largest.merchant, 0) < -largest.cents * 0.3:
            increase_type = 'one-time'
            parts.append(f'one large purchase of ${-largest.cents / 100:,.2f} at {largest.merchant.title()} on '
                         f'{largest.date:%b %d} accounts for {min(share, 1) * 100:.0f}% of the overage')
    recent = [spend.get(shift_month(month, -i), {}).get(category, 0) for i in range(0, 3)]
    if avg and all(v > avg * 1.1 for v in recent):
        increase_type = 'recurring'
        parts.append('spending has been above your 12-month average for 3 straight months, so this looks like '
                     'a sustained increase rather than a one-off')
    label = category.split(' > ')[-1]
    lead = (f'{label} is ${excess / 100:,.0f} above '
            f'{"budget" if budget is not None else "your average"}' if excess > 0 else f'{label} is elevated')
    return (lead + (': ' + '; '.join(parts) if parts else '.') + ('.' if parts else ''), increase_type)


def top_categories(txns: list[Txn], month: str, n: int = 5) -> list[tuple[str, int]]:
    spend = spend_by_month_category(txns).get(month, {})
    return sorted(((c, v) for c, v in spend.items() if v > 0), key=lambda x: -x[1])[:n]


def compare_periods(txns: list[Txn], month: str) -> dict[str, dict[str, int | None]]:
    """Month-over-month and year-over-year comparison per category."""
    spend = spend_by_month_category(txns)
    prev, last_year = shift_month(month, -1), shift_month(month, -12)
    result = {}
    for category in set(spend.get(month, {})) | set(spend.get(prev, {})) | set(spend.get(last_year, {})):
        result[category] = {'current': spend.get(month, {}).get(category, 0),
                            'previous_month': spend.get(prev, {}).get(category, 0),
                            'last_year': spend.get(last_year, {}).get(category) if last_year in spend else None}
    return result


def year_spend_by_category(txns: list[Txn], year: int) -> dict[str, int]:
    totals: dict[str, int] = defaultdict(int)
    for t in txns:
        if t.date.year == year and t.kind in (cat.EXPENSE, cat.REFUND):
            totals[t.category] += t.spend_cents
    return dict(totals)
