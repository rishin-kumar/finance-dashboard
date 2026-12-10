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

"""Plain data objects the calculation engines operate on.

Engines are pure functions over these objects: no database, no UI. That
keeps every financial calculation deterministic and independently testable.
Money is held as integer cents; ``amount`` gives dollars.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from . import categories as cat


@dataclass
class Txn:
    id: int
    account_id: int
    date: date
    description: str
    merchant: str
    cents: int                     # signed: negative = money out of the account
    category: str
    kind: str
    status: str = 'posted'
    account_type: str = 'checking'
    account_name: str = ''
    member: str | None = None
    transfer_group: str | None = None
    category_source: str = 'rule'
    review_flag: str | None = None

    @property
    def amount(self) -> float:
        return self.cents / 100

    @property
    def month(self) -> str:
        return self.date.strftime('%Y-%m')

    @property
    def spend_cents(self) -> int:
        """Contribution to spending (positive = spent). Refunds reduce spending."""
        if self.kind == cat.EXPENSE:
            return -self.cents
        if self.kind == cat.REFUND:
            return -self.cents  # refund inflow is positive cents -> negative spend
        return 0

    @property
    def income_cents(self) -> int:
        return self.cents if self.kind == cat.INCOME else 0


@dataclass
class Account:
    id: int
    name: str
    type: str
    institution: str | None = None
    last4: str | None = None
    owner: str = 'Joint'
    tax_treatment: str = 'none'
    interest_rate: float | None = None
    monthly_payment: float | None = None
    credit_limit: float | None = None
    employer_match_pct: float | None = None
    employer_match_limit_pct: float | None = None
    closed: bool = False
    balance_history: list[tuple[date, int]] = field(default_factory=list)  # (date, cents), sorted

    def balance_on(self, on: date) -> int | None:
        latest = None
        for when, cents in self.balance_history:
            if when <= on:
                latest = cents
            else:
                break
        return latest

    @property
    def current_balance(self) -> int:
        return self.balance_history[-1][1] if self.balance_history else 0


# Account types and how they roll up into the net-worth buckets.
ASSET_TYPES = {
    'checking': 'Cash', 'savings': 'Cash', 'money_market': 'Cash', 'cd': 'Cash', 'cash': 'Cash',
    'brokerage': 'Investments', 'crypto': 'Investments', 'other_investment': 'Investments',
    '401k': 'Retirement', '403b': 'Retirement', 'traditional_ira': 'Retirement', 'roth_ira': 'Retirement',
    'roth_401k': 'Retirement', 'sep_ira': 'Retirement', 'pension': 'Retirement', 'hsa': 'Retirement',
    '529': 'Investments',
    'real_estate': 'Real Estate',
    'vehicle': 'Other Assets', 'business': 'Other Assets', 'other_asset': 'Other Assets',
}
LIABILITY_TYPES = {
    'credit_card': 'Credit cards', 'mortgage': 'Mortgage', 'heloc': 'Home equity', 'auto_loan': 'Auto loans',
    'student_loan': 'Student loans', 'personal_loan': 'Personal loans', 'loan': 'Other debts', 'other_debt': 'Other debts',
}
LIQUID_TYPES = {'checking', 'savings', 'money_market', 'cash'}
SHORT_TERM_DEBT = {'credit_card', 'personal_loan'}
TAX_TREATMENT_DEFAULTS = {
    '401k': 'traditional', '403b': 'traditional', 'traditional_ira': 'traditional', 'sep_ira': 'traditional',
    'roth_ira': 'roth', 'roth_401k': 'roth', 'hsa': 'hsa', '529': '529', 'brokerage': 'taxable', 'crypto': 'taxable',
    'other_investment': 'taxable',
}
INVESTMENT_TYPES = {t for t, b in ASSET_TYPES.items() if b in ('Investments', 'Retirement')} - {'pension'}


def is_liability(account_type: str) -> bool:
    return account_type in LIABILITY_TYPES


def account_bucket(account_type: str) -> str:
    return ASSET_TYPES.get(account_type) or LIABILITY_TYPES.get(account_type, 'Other Assets')
