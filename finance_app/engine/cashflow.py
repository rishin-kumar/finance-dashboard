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

"""Income and cash-flow analysis.

Definitions (documented so every number is explainable):
* **Income**: inflows of kind ``income`` (take-home deposits, dividends,
  rental, etc.). Transfers between own accounts, refunds and reimbursements
  are excluded.
* **Expenses**: spending (kind ``expense`` minus refunds).
* **Savings contributions**: transfers into investment/retirement accounts.
* **Net cash flow** = income - expenses.
* **Savings rate** = (income - expenses) / income. Pre-tax payroll deductions
  (401(k), HSA) are added to both sides when the profile provides them,
  giving the "total savings rate".
* **Disposable income** = income - essential expenses.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from . import categories as cat
from .budget import months_between, shift_month
from .models import Txn


@dataclass
class MonthSummary:
    month: str
    income_cents: int
    expense_cents: int
    essential_cents: int
    savings_contrib_cents: int
    reimbursement_cents: int
    income_by_category: dict[str, int] = field(default_factory=dict)

    @property
    def net_cents(self) -> int:
        return self.income_cents - self.expense_cents

    @property
    def savings_rate(self) -> float | None:
        return round(self.net_cents / self.income_cents * 100, 1) if self.income_cents > 0 else None

    @property
    def disposable_cents(self) -> int:
        return self.income_cents - self.essential_cents


def monthly_summaries(txns: list[Txn], start: str | None = None, end: str | None = None) -> list[MonthSummary]:
    if not txns:
        return []
    months = sorted({t.month for t in txns})
    start, end = start or months[0], end or months[-1]
    data: dict[str, MonthSummary] = {m: MonthSummary(m, 0, 0, 0, 0, 0, {}) for m in months_between(start, end)}
    for t in txns:
        summary = data.get(t.month)
        if summary is None or t.status != 'posted':
            continue
        if t.kind == cat.INCOME:
            summary.income_cents += t.cents
            summary.income_by_category[t.category] = summary.income_by_category.get(t.category, 0) + t.cents
        elif t.kind in (cat.EXPENSE, cat.REFUND):
            summary.expense_cents += t.spend_cents
            if cat.is_essential(t.category):
                summary.essential_cents += t.spend_cents
        elif t.kind == cat.SAVINGS and t.cents < 0:
            summary.savings_contrib_cents += -t.cents
        elif t.kind == cat.REIMBURSEMENT:
            summary.reimbursement_cents += t.cents
    # Reimbursements offset the expenses they repay rather than counting as income.
    for summary in data.values():
        summary.expense_cents -= summary.reimbursement_cents
    return [data[m] for m in sorted(data)]


def complete_months(summaries: list[MonthSummary], today: date) -> list[MonthSummary]:
    current = today.strftime('%Y-%m')
    return [s for s in summaries if s.month < current]


def average_monthly(summaries: list[MonthSummary], attr: str, months: int = 12) -> float:
    recent = summaries[-months:]
    if not recent:
        return 0.0
    return statistics.fmean(getattr(s, attr) for s in recent)


def growth_comparison(summaries: list[MonthSummary]) -> dict[str, float | None]:
    """Income growth vs. expense growth: trailing 12 months vs. the prior 12
    (falls back to 6 vs. 6 with less history)."""
    for window in (12, 6, 3):
        if len(summaries) >= window * 2:
            recent, before = summaries[-window:], summaries[-2 * window:-window]
            inc_now, inc_before = sum(s.income_cents for s in recent), sum(s.income_cents for s in before)
            exp_now, exp_before = sum(s.expense_cents for s in recent), sum(s.expense_cents for s in before)
            return {
                'window_months': window,
                'income_growth_pct': round((inc_now - inc_before) / inc_before * 100, 1) if inc_before else None,
                'expense_growth_pct': round((exp_now - exp_before) / exp_before * 100, 1) if exp_before else None,
                'income_change_cents': inc_now - inc_before, 'expense_change_cents': exp_now - exp_before,
            }
    return {'window_months': 0, 'income_growth_pct': None, 'expense_growth_pct': None,
            'income_change_cents': 0, 'expense_change_cents': 0}


def low_cashflow_months(summaries: list[MonthSummary]) -> list[tuple[str, str]]:
    """Months with negative net cash flow or unusually low income."""
    if not summaries:
        return []
    median_income = statistics.median(s.income_cents for s in summaries) or 0
    flagged = []
    for s in summaries:
        if s.net_cents < 0:
            flagged.append((s.month, f'negative cash flow (-${-s.net_cents / 100:,.0f})'))
        elif median_income and s.income_cents < median_income * 0.6:
            flagged.append((s.month, f'income ${s.income_cents / 100:,.0f} vs. typical ${median_income / 100:,.0f}'))
    return flagged


@dataclass
class IncomeChange:
    source: str
    previous_cents: int
    current_cents: int
    change_pct: float
    detected_on: date


def detect_income_changes(txns: list[Txn]) -> list[IncomeChange]:
    """Detect raises/cuts in recurring income (e.g. paycheck amount changes)."""
    by_source: dict[str, list[Txn]] = defaultdict(list)
    for t in txns:
        if t.kind == cat.INCOME and t.category in ('Income > Primary employment', 'Income > Spouse employment',
                                                   'Income > Pension and Social Security', 'Income > Rental income'):
            by_source[t.merchant].append(t)
    changes = []
    for source, items in by_source.items():
        items.sort(key=lambda t: t.date)
        if len(items) < 6:
            continue
        amounts = [t.cents for t in items]
        for i in range(3, len(amounts) - 2):
            before = statistics.median(amounts[max(0, i - 4):i])
            after = statistics.median(amounts[i:i + 3])
            if before and abs(after - before) / before >= 0.03 and all(abs(a - after) / after < 0.03 for a in amounts[i:i + 3]):
                changes.append(IncomeChange(source, int(before), int(after), round((after - before) / before * 100, 1),
                                            items[i].date))
                break
    return changes


def bonuses(txns: list[Txn]) -> list[Txn]:
    return [t for t in txns if t.kind == cat.INCOME and t.category == 'Income > Bonuses and incentives']


def forecast_income(annual_net_cents: int, growth_pct: float, years: int) -> list[tuple[int, int]]:
    """Annual income forecast with configurable growth. Returns [(year_offset, cents)]."""
    return [(y, round(annual_net_cents * (1 + growth_pct / 100) ** y)) for y in range(years + 1)]


def trailing_summary(summaries: list[MonthSummary], months: int = 12) -> dict[str, float]:
    recent = summaries[-months:]
    income = sum(s.income_cents for s in recent)
    expenses = sum(s.expense_cents for s in recent)
    return {
        'months': len(recent), 'income_cents': income, 'expense_cents': expenses,
        'essential_cents': sum(s.essential_cents for s in recent),
        'savings_contrib_cents': sum(s.savings_contrib_cents for s in recent),
        'net_cents': income - expenses,
        'savings_rate': round((income - expenses) / income * 100, 1) if income > 0 else None,
        'annualized_expense_cents': round(expenses / len(recent) * 12) if recent else 0,
        'annualized_income_cents': round(income / len(recent) * 12) if recent else 0,
        'monthly_essential_cents': round(sum(s.essential_cents for s in recent) / len(recent)) if recent else 0,
    }


def previous_months(month: str, n: int) -> list[str]:
    return [shift_month(month, -i) for i in range(n, 0, -1)]
