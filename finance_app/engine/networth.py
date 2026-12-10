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

"""Assets, liabilities, net worth and debt payoff.

* Net worth = total assets - total liabilities.
* Liquid net worth = cash + taxable investments - credit-card and personal-loan
  debt (money reachable within days without penalties).
* Debt-to-asset ratio = total liabilities / total assets.
"""
from __future__ import annotations

import calendar
import math
from dataclasses import dataclass, field
from datetime import date

from .models import ASSET_TYPES, LIABILITY_TYPES, LIQUID_TYPES, SHORT_TERM_DEBT, Account, account_bucket

BUCKETS = ['Cash', 'Investments', 'Retirement', 'Real Estate', 'Other Assets']


@dataclass
class NetWorthSnapshot:
    as_of: date
    buckets: dict[str, int]                      # asset buckets, cents
    liabilities: dict[str, int]                  # liability buckets, cents (positive owed)
    by_account: dict[int, int] = field(default_factory=dict)

    @property
    def total_assets(self) -> int:
        return sum(self.buckets.values())

    @property
    def total_liabilities(self) -> int:
        return sum(self.liabilities.values())

    @property
    def net_worth(self) -> int:
        return self.total_assets - self.total_liabilities

    @property
    def debt_to_asset(self) -> float | None:
        return round(self.total_liabilities / self.total_assets, 3) if self.total_assets else None


def snapshot(accounts: list[Account], as_of: date) -> NetWorthSnapshot:
    buckets = {b: 0 for b in BUCKETS}
    liabilities: dict[str, int] = {}
    by_account: dict[int, int] = {}
    for account in accounts:
        balance = account.balance_on(as_of)
        if balance is None:
            continue
        by_account[account.id] = balance
        if account.type in LIABILITY_TYPES:
            bucket = LIABILITY_TYPES[account.type]
            liabilities[bucket] = liabilities.get(bucket, 0) + balance
        else:
            bucket = account_bucket(account.type)
            buckets[bucket] = buckets.get(bucket, 0) + balance
    return NetWorthSnapshot(as_of, buckets, liabilities, by_account)


def liquid_net_worth(accounts: list[Account], as_of: date) -> int:
    total = 0
    for account in accounts:
        balance = account.balance_on(as_of)
        if balance is None:
            continue
        if account.type in LIQUID_TYPES or account.type in ('brokerage', 'money_market', 'cd'):
            total += balance
        elif account.type in SHORT_TERM_DEBT:
            total -= balance
    return total


def liquid_cash(accounts: list[Account], as_of: date) -> int:
    return sum(a.balance_on(as_of) or 0 for a in accounts if a.type in LIQUID_TYPES | {'money_market'})


def month_ends(start: date, end: date) -> list[date]:
    result = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        last = date(year, month, calendar.monthrange(year, month)[1])
        result.append(min(last, end))
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return result


def history(accounts: list[Account], end: date | None = None) -> list[NetWorthSnapshot]:
    end = end or date.today()
    dates = [d for a in accounts for d, _ in a.balance_history]
    if not dates:
        return []
    return [snapshot(accounts, d) for d in month_ends(min(dates), end)]


@dataclass
class PayoffPlan:
    account_id: int
    name: str
    balance_cents: int
    rate_pct: float
    payment_cents: int
    months: int | None              # None = never pays off at this payment
    payoff_date: date | None
    total_interest_cents: int
    schedule: list[tuple[date, int]] = field(default_factory=list)  # (month, remaining balance)


def amortize(balance: float, annual_rate_pct: float, payment: float, start: date, max_months: int = 600) -> PayoffPlan:
    rate = annual_rate_pct / 100 / 12
    months, interest_total, schedule = 0, 0.0, []
    current = balance
    year, month = start.year, start.month
    while current > 0.005 and months < max_months:
        interest = current * rate
        if payment <= interest:
            return PayoffPlan(0, '', round(balance * 100), annual_rate_pct, round(payment * 100), None, None,
                              0, schedule)
        interest_total += interest
        current = current + interest - payment
        months += 1
        month += 1
        if month > 12:
            year, month = year + 1, 1
        schedule.append((date(year, month, 1), round(max(current, 0) * 100)))
    payoff = schedule[-1][0] if schedule else start
    return PayoffPlan(0, '', round(balance * 100), annual_rate_pct, round(payment * 100), months, payoff,
                      round(interest_total * 100), schedule)


def payment_for_term(balance: float, annual_rate_pct: float, months: int) -> float:
    rate = annual_rate_pct / 100 / 12
    if rate == 0:
        return balance / months
    return balance * rate / (1 - (1 + rate) ** -months)


def debt_payoff_forecast(accounts: list[Account], today: date, extra_monthly: float = 0.0,
                         paid_in_full: set[int] | None = None) -> list[PayoffPlan]:
    """Payoff forecast per debt. Cards in ``paid_in_full`` (statement balance cleared
    every month) carry no interest and are shown as paid at the next due date."""
    plans = []
    for account in accounts:
        if account.type not in LIABILITY_TYPES or account.closed:
            continue
        balance = account.current_balance / 100
        if balance <= 0:
            continue
        if paid_in_full and account.id in paid_in_full:
            due = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
            plans.append(PayoffPlan(account.id, account.name, account.current_balance, 0.0, account.current_balance,
                                    1, due, 0, [(due, 0)]))
            continue
        rate = account.interest_rate if account.interest_rate is not None else (22.0 if account.type == 'credit_card' else 6.0)
        payment = account.monthly_payment or (max(balance * 0.03, 35) if account.type == 'credit_card' else balance * 0.01 + balance * rate / 1200)
        plan = amortize(balance, rate, payment + extra_monthly, today)
        plan.account_id, plan.name = account.id, account.name
        plans.append(plan)
    return plans


def months_to_target(current: float, monthly: float, annual_return_pct: float, target: float, max_months: int = 1200) -> int | None:
    """Months until ``current`` growing at the return with monthly deposits reaches ``target``."""
    if current >= target:
        return 0
    rate = annual_return_pct / 100 / 12
    if monthly <= 0 and rate <= 0:
        return None
    if rate == 0:
        return math.ceil((target - current) / monthly) if monthly > 0 else None
    balance, months = current, 0
    while balance < target and months < max_months:
        balance = balance * (1 + rate) + monthly
        months += 1
    return months if balance >= target else None


def required_monthly(current: float, target: float, months: int, annual_return_pct: float) -> float:
    """Monthly contribution needed to grow ``current`` to ``target`` in ``months``."""
    if months <= 0:
        return max(0.0, target - current)
    rate = annual_return_pct / 100 / 12
    future_current = current * (1 + rate) ** months
    if rate == 0:
        return max(0.0, (target - future_current) / months)
    return max(0.0, (target - future_current) * rate / ((1 + rate) ** months - 1))


def future_value(current: float, monthly: float, annual_return_pct: float, months: int) -> float:
    rate = annual_return_pct / 100 / 12
    if rate == 0:
        return current + monthly * months
    growth = (1 + rate) ** months
    return current * growth + monthly * (growth - 1) / rate


__all__ = ['ASSET_TYPES', 'LIABILITY_TYPES', 'snapshot', 'history', 'liquid_net_worth', 'liquid_cash', 'amortize',
           'debt_payoff_forecast', 'months_to_target', 'required_monthly', 'future_value', 'payment_for_term']
