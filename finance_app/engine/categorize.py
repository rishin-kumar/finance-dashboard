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

"""Merchant normalization and automatic categorization.

Priority (highest first):
1. A manual category the user set on this exact transaction.
2. A learned merchant rule (created whenever the user re-categorizes a merchant).
3. The category supplied by the statement (mapped onto our taxonomy).
4. Built-in keyword rules.
5. Sign-based fallback (inflow -> Other income, outflow -> Uncategorized).
"""
from __future__ import annotations

import re

from . import categories as cat

_NOISE_PREFIXES = re.compile(
    r'^(POS |DEBIT CARD PURCHASE |DEBIT PURCHASE |PURCHASE AUTHORIZED ON \d\d/\d\d |RECURRING PAYMENT |'
    r'CHECKCARD \d{4} |CHECK CARD |CARD PURCHASE |ACH DEBIT |ACH CREDIT |ACH |PREAUTHORIZED DEBIT |'
    r'ELECTRONIC PAYMENT |VISA DDA PUR |PURCHASE |PAYPAL \*|PP\*|SQ \*|TST\* |TST \*|SP \*|SP |DD \*|IC\* )+')
_TRAILING_NOISE = re.compile(
    r'(\s+(#|NO\.?|STORE)\s*\d+.*$)|(\s+\d{3,}.*$)|(\s+[A-Z]{2}\s*\d{5}(-\d{4})?$)|(\s+X{2,}\d+$)|'
    r'(\s+(CA|NY|TX|FL|WA|IL|MA|NJ|PA|GA|NC|VA|OH|MI|AZ|CO|OR|MN|MD|TN|IN|MO|WI|SC|AL|LA|KY|UT|CT|IA|NV|AR|MS|KS|NM|NE|ID|WV|HI|NH|ME|RI|MT|DE|SD|ND|AK|VT|WY|DC)$)')
_DATE_IN_TEXT = re.compile(r'\b\d{1,2}/\d{1,2}(/\d{2,4})?\b')
_NON_WORD = re.compile(r'[^A-Z0-9 ]+')
_SPACES = re.compile(r'\s+')


def normalize_text(text: str) -> str:
    text = _NON_WORD.sub(' ', text.upper())
    return _SPACES.sub(' ', text).strip()


def normalize_merchant(description: str) -> str:
    """Reduce a raw bank description to a stable merchant key.

    ``'SQ *BLUE BOTTLE COFFEE #123 SAN FRANCISCO CA'`` -> ``'BLUE BOTTLE COFFEE'``
    """
    text = description.upper().strip()
    text = _DATE_IN_TEXT.sub(' ', text)
    text = _NOISE_PREFIXES.sub('', text)
    for _ in range(3):
        stripped = _TRAILING_NOISE.sub('', text).strip()
        if stripped == text or len(stripped) < 3:
            break
        text = stripped
    text = normalize_text(text)
    words = text.split()
    # Drop trailing city names: keep at most the first 4 words of long descriptors.
    return ' '.join(words[:4]) if words else description.upper()[:40]


def match_keyword_rule(text: str) -> str | None:
    haystack = f' {normalize_text(text)} '
    for category, keywords in cat.KEYWORD_RULES:
        for keyword in keywords:
            if f' {keyword.strip()} ' in haystack or (len(keyword.strip()) > 5 and keyword.strip() in haystack):
                return category
    return None


def map_external_category(label: str | None) -> str | None:
    if not label:
        return None
    key = normalize_text(label)
    if key in cat.EXTERNAL_CATEGORY_MAP:
        return cat.EXTERNAL_CATEGORY_MAP[key]
    for ext, ours in cat.EXTERNAL_CATEGORY_MAP.items():
        if ext in key:
            return ours
    return None


def categorize(description: str, cents: int, merchant: str, learned: dict[str, str],
               statement_category: str | None = None, account_type: str = 'checking') -> tuple[str, str]:
    """Return ``(category, source)`` for a transaction."""
    if merchant in learned:
        return learned[merchant], 'learned'
    keyword = match_keyword_rule(description)
    # Structural rules beat statement labels: a card payment is never "shopping".
    if keyword in cat.NON_SPENDING_CATEGORIES or keyword == cat.CASH_WITHDRAWAL:
        return keyword, 'rule'
    external = map_external_category(statement_category)
    if external and cents < 0:
        return external, 'statement'
    if keyword:
        # Income keywords only make sense for inflows and vice-versa.
        if keyword.startswith('Income >') and cents < 0:
            keyword = None
        elif not keyword.startswith('Income >') and cents > 0 and cat.group_of(keyword) in cat.EXPENSE_GROUPS:
            return keyword, 'rule'  # inflow in an expense category = refund (kind decides)
    if keyword:
        return keyword, 'rule'
    if cents > 0:
        if account_type == 'credit_card':
            return cat.REFUND_CATEGORY, 'default'
        return 'Income > Other income', 'default'
    return cat.UNCATEGORIZED, 'default'


def infer_kind(category: str, cents: int, account_type: str, cash_is_spending: bool = True) -> str:
    """Derive the transaction kind from its category, sign and account type."""
    if category in cat.NON_SPENDING_CATEGORIES:
        return cat.NON_SPENDING_CATEGORIES[category]
    if category == cat.REIMBURSEMENT_CATEGORY:
        return cat.REIMBURSEMENT
    if category == cat.REFUND_CATEGORY:
        return cat.REFUND if cents > 0 else cat.EXPENSE
    if category == cat.CASH_WITHDRAWAL:
        return cat.EXPENSE if cash_is_spending else cat.TRANSFER
    if category.startswith('Income >') or category.startswith('Transfers >'):
        if category.startswith('Transfers >'):
            return cat.TRANSFER
        return cat.INCOME if cents > 0 else cat.EXPENSE
    # Expense categories: an inflow is a refund / chargeback in that category.
    return cat.EXPENSE if cents < 0 else cat.REFUND
