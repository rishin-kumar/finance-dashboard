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

"""Shared parsing helpers and the normalized output of every parser."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime

from ..engine.categorize import normalize_text


@dataclass
class ParsedTxn:
    date: date
    description: str
    cents: int                         # normalized: negative = money out of this account
    statement_category: str | None = None
    status: str = 'posted'
    external_id: str | None = None
    balance_cents: int | None = None   # running balance after this txn, if the source has one
    type_hint: str | None = None       # e.g. OFX TRNTYPE
    location: str | None = None        # where in the file: "Row 14", "Page 2, line 31", "Transaction 5 (FITID …)"


@dataclass
class ParsedHolding:
    symbol: str
    name: str
    quantity: float
    price: float
    value_cents: int
    cost_basis_cents: int | None = None
    asset_class: str | None = None
    account_hint: str | None = None
    location: str | None = None


@dataclass
class ParsedInvestmentTxn:
    date: date
    symbol: str
    action: str
    quantity: float
    cents: int
    realized_gain_cents: int | None = None


@dataclass
class ParsedStatement:
    file_type: str
    institution: str | None = None
    account_type: str | None = None
    last4: str | None = None
    account_name: str | None = None
    period_start: date | None = None
    period_end: date | None = None
    opening_cents: int | None = None   # balances as reported (liabilities: amount owed, positive)
    closing_cents: int | None = None
    as_of: date | None = None
    txns: list[ParsedTxn] = field(default_factory=list)
    holdings: list[ParsedHolding] = field(default_factory=list)
    investment_txns: list[ParsedInvestmentTxn] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    opening_ref: str | None = None     # where the opening/closing balances were read
    closing_ref: str | None = None


INSTITUTIONS: list[tuple[str, tuple[str, ...]]] = [
    ('American Express', ('AMERICAN EXPRESS', 'AMEX')), ('Chase', ('JPMORGAN CHASE', 'CHASE')),
    ('Bank of America', ('BANK OF AMERICA', 'BANKOFAMERICA', 'BOFA')), ('Wells Fargo', ('WELLS FARGO', 'WELLSFARGO')),
    ('Citi', ('CITIBANK', 'CITI ')), ('Capital One', ('CAPITAL ONE', 'CAPITALONE')), ('Discover', ('DISCOVER',)),
    ('U.S. Bank', ('U S BANK', 'US BANK', 'USBANK')), ('PNC', ('PNC',)), ('TD Bank', ('TD BANK',)),
    ('Truist', ('TRUIST',)), ('Ally', ('ALLY BANK', 'ALLY ')), ('Marcus', ('MARCUS',)), ('SoFi', ('SOFI',)),
    ('Charles Schwab', ('SCHWAB',)), ('Fidelity', ('FIDELITY',)), ('Vanguard', ('VANGUARD',)),
    ('E*TRADE', ('ETRADE', 'E TRADE')), ('Robinhood', ('ROBINHOOD',)), ('Merrill', ('MERRILL',)),
    ('Navy Federal', ('NAVY FEDERAL',)), ('USAA', ('USAA',)), ('Citizens', ('CITIZENS BANK',)),
    ('Synchrony', ('SYNCHRONY',)), ('Barclays', ('BARCLAYS',)), ('HSBC', ('HSBC',)), ('Apple Card', ('APPLE CARD', 'GOLDMAN SACHS')),
    ('Rocket Mortgage', ('ROCKET MORTGAGE',)), ('Mr. Cooper', ('MR COOPER',)), ('Empower', ('EMPOWER',)),
    ('T. Rowe Price', ('T ROWE PRICE',)), ('Principal', ('PRINCIPAL FINANCIAL',)), ('Betterment', ('BETTERMENT',)),
    ('Wealthfront', ('WEALTHFRONT',)), ('HealthEquity', ('HEALTHEQUITY',)),
]

ACCOUNT_TYPE_HINTS: list[tuple[str, tuple[str, ...]]] = [
    ('roth_401k', ('ROTH 401',)), ('401k', ('401 K', '401K', '403 B', '403B')), ('roth_ira', ('ROTH IRA',)),
    ('traditional_ira', ('TRADITIONAL IRA', 'ROLLOVER IRA', 'IRA ACCOUNT', ' IRA ')), ('hsa', ('HEALTH SAVINGS', ' HSA ')),
    ('529', ('529 ',)), ('mortgage', ('MORTGAGE', 'ESCROW BALANCE', 'PRINCIPAL BALANCE')),
    ('auto_loan', ('AUTO LOAN', 'VEHICLE LOAN')), ('student_loan', ('STUDENT LOAN',)),
    ('credit_card', ('CREDIT CARD', 'MINIMUM PAYMENT DUE', 'CREDIT LIMIT', 'NEW BALANCE', 'CARD ENDING', 'VISA',
                     'MASTERCARD', 'CARDMEMBER')),
    ('brokerage', ('BROKERAGE', 'INDIVIDUAL ACCOUNT', 'INVESTMENT ACCOUNT')),
    ('money_market', ('MONEY MARKET',)), ('savings', ('SAVINGS',)), ('checking', ('CHECKING',)),
]

_DATE_FORMATS = ('%m/%d/%Y', '%m/%d/%y', '%Y-%m-%d', '%Y/%m/%d', '%d-%b-%Y', '%d %b %Y', '%b %d, %Y', '%B %d, %Y',
                 '%m-%d-%Y', '%m-%d-%y', '%Y%m%d', '%b %d %Y', '%d/%m/%Y', '%m.%d.%Y')


def parse_date(value: object) -> date | None:
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip().split('T')[0].split(' 00:00')[0]
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


_AMOUNT = re.compile(r'^\(?-?\$?\s*-?[\d,]*\.?\d+\)?(\s*(CR|DR|-))?$', re.IGNORECASE)


def parse_amount(value: object) -> int | None:
    """Parse '$1,234.56', '(12.00)', '-5', '12.00 CR' into signed cents."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return round(value * 100)
    text = str(value).strip().replace('−', '-')
    if not text or not _AMOUNT.match(text.replace(' ', '')) and not _AMOUNT.match(text):
        return None
    negative = text.startswith('-') or text.startswith('(') or text.upper().endswith('DR') or text.endswith('-') \
        or '-$' in text or '$-' in text
    credit = text.upper().endswith('CR')
    digits = re.sub(r'[^\d.]', '', text)
    if not digits or digits == '.':
        return None
    cents = round(float(digits) * 100)
    if credit:
        return cents
    return -cents if negative else cents


def detect_institution(*texts: str) -> str | None:
    haystack = ' ' + ' '.join(normalize_text(t) for t in texts if t) + ' '
    for name, patterns in INSTITUTIONS:
        if any(f' {p.strip()} ' in haystack or (len(p.strip()) > 6 and p.strip() in haystack) for p in patterns):
            return name
    return None


def detect_account_type(*texts: str) -> str | None:
    haystack = ' ' + ' '.join(normalize_text(t) for t in texts if t) + ' '
    for acct_type, patterns in ACCOUNT_TYPE_HINTS:
        if any(p in haystack for p in patterns):
            return acct_type
    return None


_LAST4_PATTERNS = [
    re.compile(r'(?:ACCOUNT|ACCT|CARD)\s*(?:NUMBER|NO\.?|#)?\s*(?:ENDING\s*(?:IN)?)?[:\s#]*[X*•.\-\s\d]*?(\d{4})\b', re.I),
    re.compile(r'ENDING\s*(?:IN)?\s*[:#]?\s*(\d{4})\b', re.I),
    re.compile(r'[X*•]{2,}[\s\-]?(\d{4})\b'),
]


def detect_last4(*texts: str) -> str | None:
    for text in texts:
        if not text:
            continue
        for pattern in _LAST4_PATTERNS:
            match = pattern.search(text)
            if match:
                return match.group(1)
    return None


def last4_from_filename(name: str) -> str | None:
    match = re.search(r'(?:^|[^\d])(\d{4})(?:[^\d]|$)', name)
    if match and not (1990 <= int(match.group(1)) <= 2100):
        return match.group(1)
    return None


def fix_credit_card_signs(txns: list[ParsedTxn]) -> bool:
    """Card exports disagree on sign: some show purchases positive. Normalize so
    purchases are negative (money out) and payments/credits positive.
    Returns True when signs were flipped."""
    if not txns:
        return False
    payment_words = ('PAYMENT', 'AUTOPAY', 'THANK YOU', 'CREDIT')
    payments = [t for t in txns if any(w in t.description.upper() for w in payment_words)]
    others = [t for t in txns if t not in payments]
    if payments:
        flip = sum(1 for t in payments if t.cents < 0) > len(payments) / 2
    else:
        flip = sum(1 for t in others if t.cents > 0) > len(others) / 2
    if flip:
        for t in txns:
            t.cents = -t.cents
    return flip
