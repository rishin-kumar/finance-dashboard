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

"""Transaction intelligence: transfers, duplicates, recurring charges, anomalies.

All functions are pure and deterministic over lists of :class:`Txn`.
"""
from __future__ import annotations

import hashlib
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import categories as cat
from .models import Txn

TRANSFER_WINDOW_DAYS = 4


def dedupe_key(account_id: int, on: date, cents: int, description: str, occurrence: int) -> str:
    """Stable identity for a transaction within an account.

    ``occurrence`` counts identical (date, amount, description) rows inside one
    source file, so two genuine $5 coffees on the same day are both kept, while
    the same statement (or overlapping statements) imported twice is not.
    """
    raw = f'{account_id}|{on.isoformat()}|{cents}|{" ".join(description.upper().split())}|{occurrence}'
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _tokens(text: str) -> set[str]:
    return {w for w in text.upper().split() if len(w) > 2}


def similar_merchant(a: str, b: str) -> bool:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return a.upper() == b.upper()
    return len(ta & tb) / min(len(ta), len(tb)) >= 0.5


def find_cross_source_duplicate(candidate: Txn, existing: list[Txn], window_days: int = 3) -> Txn | None:
    """Detect the same real-world transaction arriving from two sources
    (e.g. a statement upload and an aggregator sync) whose descriptions differ."""
    for other in existing:
        if (other.account_id == candidate.account_id and other.cents == candidate.cents
                and abs((other.date - candidate.date).days) <= window_days
                and similar_merchant(other.merchant, candidate.merchant)):
            return other
    return None


def pair_transfers(txns: list[Txn]) -> dict[int, str]:
    """Match money leaving one of the user's accounts with the same amount
    arriving in another within a few days. Returns ``{txn_id: group_id}``.

    Credit-card payments are matched too: the checking-side debit and the
    card-side credit both become transfers, so the purchases on the card are
    the only thing counted as spending.
    """
    groups: dict[int, str] = {}
    by_amount: dict[int, list[Txn]] = defaultdict(list)
    for t in txns:
        # Paychecks are never transfer candidates, but inflows we could not
        # categorize ("default") might be the other leg of a transfer.
        inflow_candidate = t.cents > 0 and (t.kind != cat.INCOME or t.category_source == 'default')
        if inflow_candidate or t.category in (cat.CC_PAYMENT, cat.INTERNAL_TRANSFER):
            by_amount[t.cents].append(t)
    used: set[int] = set()
    outflows = sorted((t for t in txns if t.cents < 0), key=lambda t: (t.date, t.id))
    for out in outflows:
        if out.id in used or out.kind in (cat.REFUND,):
            continue
        candidates = [t for t in by_amount.get(-out.cents, [])
                      if t.id not in used and t.account_id != out.account_id
                      and abs((t.date - out.date).days) <= TRANSFER_WINDOW_DAYS]
        if not candidates:
            continue
        # Only auto-pair if one side already looks like a transfer, or both sides are
        # between accounts that hold transfers (avoids pairing a coincidental refund).
        looks_like_transfer = (out.category in cat.NON_SPENDING_CATEGORIES or out.kind in (cat.TRANSFER, cat.SAVINGS)
                               or any(c.category in cat.NON_SPENDING_CATEGORIES or c.kind == cat.TRANSFER for c in candidates))
        if not looks_like_transfer:
            continue
        match = min(candidates, key=lambda t: (abs((t.date - out.date).days), t.id))
        group = f'T{min(out.id, match.id)}-{max(out.id, match.id)}'
        groups[out.id] = groups[match.id] = group
        used.update((out.id, match.id))
    return groups


def transfer_category_for(t: Txn, counterpart: Txn) -> str:
    if counterpart.account_type == 'credit_card' or t.account_type == 'credit_card':
        return cat.CC_PAYMENT
    investment_types = {'brokerage', 'crypto', 'other_investment', '529'}
    retirement_types = {'401k', '403b', 'traditional_ira', 'roth_ira', 'roth_401k', 'sep_ira', 'hsa'}
    if t.cents < 0 and counterpart.account_type in retirement_types:
        return cat.RETIREMENT_CONTRIB
    if t.cents < 0 and counterpart.account_type in investment_types:
        return cat.INVESTMENT_CONTRIB
    return cat.INTERNAL_TRANSFER


@dataclass
class DuplicateGroup:
    txns: list[Txn]
    reason: str


def find_possible_duplicates(txns: list[Txn], window_days: int = 2) -> list[DuplicateGroup]:
    """Same account, same amount, same merchant within ``window_days``:
    flagged for the user to review (never auto-deleted, since repeat purchases happen)."""
    groups: list[DuplicateGroup] = []
    by_key: dict[tuple, list[Txn]] = defaultdict(list)
    for t in txns:
        if t.kind in (cat.EXPENSE,) and t.cents < 0:
            by_key[(t.account_id, t.cents, t.merchant)].append(t)
    for items in by_key.values():
        items.sort(key=lambda t: t.date)
        cluster = [items[0]]
        for t in items[1:]:
            if (t.date - cluster[-1].date).days <= window_days:
                cluster.append(t)
            else:
                if len(cluster) > 1:
                    groups.append(DuplicateGroup(cluster, f'{len(cluster)} charges of ${-cluster[0].amount:,.2f} at '
                                                          f'{cluster[0].merchant} within {window_days} days'))
                cluster = [t]
        if len(cluster) > 1:
            groups.append(DuplicateGroup(cluster, f'{len(cluster)} charges of ${-cluster[0].amount:,.2f} at '
                                                  f'{cluster[0].merchant} within {window_days} days'))
    return groups


CADENCES = [  # (name, typical days, tolerance days, periods per year)
    ('weekly', 7, 2, 52), ('biweekly', 14, 3, 26), ('monthly', 30.4, 5, 12), ('quarterly', 91, 10, 4),
    ('semiannual', 182, 15, 2), ('annual', 365, 20, 1),
]
KNOWN_SUBSCRIPTION_HINTS = ('NETFLIX', 'SPOTIFY', 'HULU', 'DISNEY', 'HBO', 'APPLE', 'YOUTUBE', 'PRIME', 'AUDIBLE',
                            'PEACOCK', 'PARAMOUNT', 'ADOBE', 'MICROSOFT', 'DROPBOX', 'ICLOUD', 'GYM', 'FITNESS',
                            'PELOTON', 'NYTIMES', 'SIRIUS', 'PATREON', 'CHATGPT', 'CLAUDE', 'DUOLINGO', 'MEMBERSHIP')


@dataclass
class Recurring:
    merchant: str
    category: str
    cadence: str
    typical_cents: int
    last_cents: int
    last_date: date
    next_expected: date
    count: int
    annual_cents: int
    is_subscription: bool
    is_income: bool
    price_change_pct: float | None = None
    price_history: list[tuple[date, int]] = field(default_factory=list)


def detect_recurring(txns: list[Txn], today: date | None = None) -> list[Recurring]:
    """Find merchants charged on a regular cadence with stable amounts."""
    today = today or date.today()
    by_merchant: dict[tuple[str, bool], list[Txn]] = defaultdict(list)
    for t in txns:
        if t.kind in (cat.EXPENSE, cat.INCOME, cat.SAVINGS) and t.status == 'posted':
            by_merchant[(t.merchant, t.cents > 0)].append(t)
    results: list[Recurring] = []
    for (merchant, is_income), items in by_merchant.items():
        if len(items) < 2:
            continue
        items.sort(key=lambda t: t.date)
        gaps = [(b.date - a.date).days for a, b in zip(items, items[1:]) if (b.date - a.date).days > 0]
        if not gaps:
            continue
        median_gap = statistics.median(gaps)
        cadence = next((c for c in CADENCES if abs(median_gap - c[1]) <= c[2]), None)
        if cadence is None:
            continue
        name, typical_days, tolerance, per_year = cadence
        regular = sum(1 for g in gaps if abs(g - typical_days) <= tolerance * 1.5)
        min_count = 2 if per_year <= 2 else 3
        if len(items) < min_count or regular / len(gaps) < 0.6:
            continue
        amounts = [abs(t.cents) for t in items]
        median_amount = statistics.median(amounts)
        if median_amount == 0:
            continue
        stable = sum(1 for a in amounts if abs(a - median_amount) / median_amount <= 0.25) / len(amounts)
        if stable < 0.6:
            continue
        last = items[-1]
        # Stale recurring charges (missed 2+ cycles) are treated as cancelled.
        if (today - last.date).days > typical_days * 2.5 + tolerance:
            continue
        previous = [abs(t.cents) for t in items[:-1]]
        prior_typical = statistics.median(previous[-3:]) if previous else median_amount
        change = (abs(last.cents) - prior_typical) / prior_typical * 100 if prior_typical else None
        subscription = (last.category.endswith('Subscriptions')
                        or any(h in merchant for h in KNOWN_SUBSCRIPTION_HINTS)) and not is_income
        results.append(Recurring(
            merchant=merchant, category=last.category, cadence=name, typical_cents=int(median_amount),
            last_cents=abs(last.cents), last_date=last.date,
            next_expected=last.date + timedelta(days=round(typical_days)), count=len(items),
            annual_cents=int(median_amount * per_year), is_subscription=subscription, is_income=is_income,
            price_change_pct=round(change, 1) if change is not None and abs(change) >= 2 else None,
            price_history=[(t.date, abs(t.cents)) for t in items[-6:]],
        ))
    return sorted(results, key=lambda r: -r.annual_cents)


@dataclass
class Anomaly:
    txn: Txn
    reasons: list[str]
    score: float


def detect_anomalies(txns: list[Txn], lookback: list[Txn] | None = None) -> list[Anomaly]:
    """Flag unusual or potentially fraudulent spending.

    Rules (each adds to a score): amount far above that merchant's or that
    category's history (robust z-score using the median absolute deviation),
    a large first-time merchant, round-dollar large amounts at unfamiliar
    merchants, and bursts of charges at one merchant in one day.
    """
    history = lookback if lookback is not None else txns
    expenses = [t for t in history if t.kind == cat.EXPENSE and t.cents < 0]
    by_cat: dict[str, list[int]] = defaultdict(list)
    by_merchant: dict[str, list[Txn]] = defaultdict(list)
    for t in expenses:
        by_cat[t.category].append(-t.cents)
        by_merchant[t.merchant].append(t)
    per_day: dict[tuple[str, date], int] = defaultdict(int)
    for t in txns:
        if t.kind == cat.EXPENSE:
            per_day[(t.merchant, t.date)] += 1
    results: list[Anomaly] = []
    for t in txns:
        if t.kind != cat.EXPENSE or t.cents >= 0:
            continue
        amount = -t.cents
        reasons: list[str] = []
        score = 0.0
        merchant_history = [m for m in by_merchant.get(t.merchant, []) if m.id != t.id]
        if len(merchant_history) >= 3:
            usual = statistics.median(-m.cents for m in merchant_history)
            if usual and abs(amount - usual) / usual <= 0.25:
                continue  # a regular charge at its usual amount is never unusual
        cat_amounts = by_cat.get(t.category, [])
        if len(cat_amounts) >= 8:
            med = statistics.median(cat_amounts)
            mad = statistics.median(abs(a - med) for a in cat_amounts) or max(med * 0.1, 100)
            z = 0.6745 * (amount - med) / mad
            if z > 6 and amount > med * 3 and amount >= 10000:
                reasons.append(f'{amount / med:.1f}x the typical {t.category.split(" > ")[-1].lower()} charge')
                score += min(z / 6, 3)
        if len(merchant_history) >= 3:
            amounts = [-m.cents for m in merchant_history]
            med = statistics.median(amounts)
            if amount > med * 3 and amount - med >= 5000:
                reasons.append(f'{amount / med:.1f}x your usual amount at {t.merchant}')
                score += 1.5
        elif not merchant_history and amount >= 50000:
            reasons.append('large charge at a merchant you have never used before')
            score += 1.0
            if amount % 10000 == 0:
                reasons.append('round-dollar amount')
                score += 0.5
        if per_day[(t.merchant, t.date)] >= 4:
            reasons.append(f'{per_day[(t.merchant, t.date)]} charges at this merchant on the same day')
            score += 1.0
        if reasons:
            results.append(Anomaly(t, reasons, round(score, 2)))
    return sorted(results, key=lambda a: (-a.score, a.txn.date))
