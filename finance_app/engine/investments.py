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

"""Investment portfolio analytics.

Reference data below (asset class, region, expense ratio, approximate top
holdings for fund-overlap checks) covers common funds and mega-cap stocks.
It is approximate and dated; positions not listed fall back to what the
brokerage export provides, or 'unclassified'.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

# symbol: (asset_class, region, sector_or_style, expense_ratio_pct, top holdings for overlap)
_SP500_TOP = ('AAPL', 'MSFT', 'NVDA', 'AMZN', 'GOOGL', 'META', 'AVGO', 'BRK.B', 'TSLA', 'JPM')
REFERENCE: dict[str, tuple[str, str, str, float | None, tuple[str, ...]]] = {
    'VTI': ('stocks', 'US', 'Total market', 0.03, _SP500_TOP), 'VTSAX': ('stocks', 'US', 'Total market', 0.04, _SP500_TOP),
    'ITOT': ('stocks', 'US', 'Total market', 0.03, _SP500_TOP), 'SCHB': ('stocks', 'US', 'Total market', 0.03, _SP500_TOP),
    'FSKAX': ('stocks', 'US', 'Total market', 0.015, _SP500_TOP), 'FZROX': ('stocks', 'US', 'Total market', 0.0, _SP500_TOP),
    'VOO': ('stocks', 'US', 'Large blend', 0.03, _SP500_TOP), 'SPY': ('stocks', 'US', 'Large blend', 0.0945, _SP500_TOP),
    'IVV': ('stocks', 'US', 'Large blend', 0.03, _SP500_TOP), 'VFIAX': ('stocks', 'US', 'Large blend', 0.04, _SP500_TOP),
    'FXAIX': ('stocks', 'US', 'Large blend', 0.015, _SP500_TOP), 'SWPPX': ('stocks', 'US', 'Large blend', 0.02, _SP500_TOP),
    'QQQ': ('stocks', 'US', 'Large growth / tech', 0.20, ('AAPL', 'MSFT', 'NVDA', 'AMZN', 'AVGO', 'META', 'GOOGL', 'TSLA', 'COST', 'NFLX')),
    'VUG': ('stocks', 'US', 'Large growth', 0.04, ('AAPL', 'MSFT', 'NVDA', 'AMZN', 'META', 'GOOGL', 'AVGO', 'TSLA', 'LLY', 'V')),
    'SCHG': ('stocks', 'US', 'Large growth', 0.04, ('AAPL', 'MSFT', 'NVDA', 'AMZN', 'META', 'GOOGL', 'AVGO', 'TSLA', 'LLY', 'V')),
    'VTV': ('stocks', 'US', 'Large value', 0.04, ('BRK.B', 'JPM', 'XOM', 'UNH', 'JNJ', 'PG', 'HD', 'ABBV', 'WMT', 'CVX')),
    'SCHD': ('stocks', 'US', 'Dividend', 0.06, ('ABBV', 'CVX', 'KO', 'PEP', 'HD', 'TXN', 'AMGN', 'CSCO', 'VZ', 'MO')),
    'VB': ('stocks', 'US', 'Small cap', 0.05, ()), 'IJR': ('stocks', 'US', 'Small cap', 0.06, ()),
    'VO': ('stocks', 'US', 'Mid cap', 0.04, ()), 'IWM': ('stocks', 'US', 'Small cap', 0.19, ()),
    'VXUS': ('stocks', 'International', 'Total intl', 0.05, ('TSM', 'NESN', 'ASML', 'SAP', 'NOVO', 'TM')),
    'VTIAX': ('stocks', 'International', 'Total intl', 0.09, ('TSM', 'NESN', 'ASML', 'SAP', 'NOVO', 'TM')),
    'IXUS': ('stocks', 'International', 'Total intl', 0.07, ('TSM', 'NESN', 'ASML', 'SAP', 'NOVO', 'TM')),
    'VEA': ('stocks', 'International', 'Developed', 0.03, ('NESN', 'ASML', 'SAP', 'NOVO', 'TM')),
    'IEFA': ('stocks', 'International', 'Developed', 0.07, ('NESN', 'ASML', 'SAP', 'NOVO', 'TM')),
    'VWO': ('stocks', 'Emerging', 'Emerging markets', 0.07, ('TSM', 'TCEHY', 'BABA')),
    'IEMG': ('stocks', 'Emerging', 'Emerging markets', 0.09, ('TSM', 'TCEHY', 'BABA')),
    'FTIHX': ('stocks', 'International', 'Total intl', 0.06, ()), 'FZILX': ('stocks', 'International', 'Total intl', 0.0, ()),
    'VT': ('stocks', 'Global', 'Total world', 0.06, _SP500_TOP[:6]),
    'BND': ('bonds', 'US', 'Aggregate bonds', 0.03, ()), 'AGG': ('bonds', 'US', 'Aggregate bonds', 0.03, ()),
    'VBTLX': ('bonds', 'US', 'Aggregate bonds', 0.04, ()), 'FXNAX': ('bonds', 'US', 'Aggregate bonds', 0.025, ()),
    'SCHZ': ('bonds', 'US', 'Aggregate bonds', 0.03, ()), 'BNDX': ('bonds', 'International', 'Intl bonds', 0.07, ()),
    'VGIT': ('bonds', 'US', 'Treasuries', 0.04, ()), 'SHY': ('bonds', 'US', 'Short treasuries', 0.15, ()),
    'TLT': ('bonds', 'US', 'Long treasuries', 0.15, ()), 'TIP': ('bonds', 'US', 'TIPS', 0.18, ()),
    'VTIP': ('bonds', 'US', 'TIPS', 0.04, ()), 'MUB': ('bonds', 'US', 'Municipal', 0.05, ()),
    'VTEB': ('bonds', 'US', 'Municipal', 0.03, ()), 'BIL': ('cash', 'US', 'T-bills', 0.14, ()),
    'SGOV': ('cash', 'US', 'T-bills', 0.09, ()), 'VMFXX': ('cash', 'US', 'Money market', 0.11, ()),
    'SPAXX': ('cash', 'US', 'Money market', 0.42, ()), 'SWVXX': ('cash', 'US', 'Money market', 0.34, ()),
    'FDRXX': ('cash', 'US', 'Money market', 0.37, ()), 'CASH': ('cash', 'US', 'Cash', 0.0, ()),
    'VNQ': ('real_estate', 'US', 'REITs', 0.13, ()),
    'VFFVX': ('target_date', 'Global', 'Target 2055', 0.08, ()), 'VTTSX': ('target_date', 'Global', 'Target 2060', 0.08, ()),
    'VFIFX': ('target_date', 'Global', 'Target 2050', 0.08, ()), 'VTIVX': ('target_date', 'Global', 'Target 2045', 0.08, ()),
    'VTHRX': ('target_date', 'Global', 'Target 2030', 0.08, ()), 'VTTVX': ('target_date', 'Global', 'Target 2025', 0.08, ()),
    'VFORX': ('target_date', 'Global', 'Target 2040', 0.08, ()), 'VTTHX': ('target_date', 'Global', 'Target 2035', 0.08, ()),
    'AAPL': ('stocks', 'US', 'Technology', None, ()), 'MSFT': ('stocks', 'US', 'Technology', None, ()),
    'NVDA': ('stocks', 'US', 'Technology', None, ()), 'AMZN': ('stocks', 'US', 'Consumer discretionary', None, ()),
    'GOOGL': ('stocks', 'US', 'Communication services', None, ()), 'GOOG': ('stocks', 'US', 'Communication services', None, ()),
    'META': ('stocks', 'US', 'Communication services', None, ()), 'TSLA': ('stocks', 'US', 'Consumer discretionary', None, ()),
    'BRK.B': ('stocks', 'US', 'Financials', None, ()), 'JPM': ('stocks', 'US', 'Financials', None, ()),
    'AVGO': ('stocks', 'US', 'Technology', None, ()), 'LLY': ('stocks', 'US', 'Healthcare', None, ()),
    'V': ('stocks', 'US', 'Financials', None, ()), 'UNH': ('stocks', 'US', 'Healthcare', None, ()),
    'XOM': ('stocks', 'US', 'Energy', None, ()), 'JNJ': ('stocks', 'US', 'Healthcare', None, ()),
    'WMT': ('stocks', 'US', 'Consumer staples', None, ()), 'COST': ('stocks', 'US', 'Consumer staples', None, ()),
    'NFLX': ('stocks', 'US', 'Communication services', None, ()), 'KO': ('stocks', 'US', 'Consumer staples', None, ()),
}

# Approximate stock share of target-date funds, by target year.
def target_date_equity_share(name: str) -> float:
    import re
    match = re.search(r'20(\d\d)', name)
    if not match:
        return 0.6
    years_to_target = 2000 + int(match.group(1)) - date.today().year
    return max(0.3, min(0.9, 0.5 + years_to_target * 0.015))


@dataclass
class Position:
    account_id: int
    account_type: str
    tax_treatment: str
    symbol: str
    name: str
    asset_class: str
    region: str
    sector: str
    value_cents: int
    cost_basis_cents: int | None
    expense_ratio: float | None
    quantity: float = 0.0
    price: float = 0.0


def classify(symbol: str, name: str = '', given_class: str | None = None) -> tuple[str, str, str, float | None]:
    ref = REFERENCE.get(symbol.upper())
    if ref:
        return ref[0], ref[1], ref[2], ref[3]
    text = f'{symbol} {name} {given_class or ""}'.upper()
    if any(w in text for w in ('MONEY MARKET', 'CASH', 'SWEEP', 'TREASURY BILL', 'T-BILL')):
        return 'cash', 'US', 'Cash', None
    if any(w in text for w in ('BOND', 'FIXED INCOME', 'TREASURY', 'MUNI', 'INCOME FUND', 'AGGREGATE')):
        return 'bonds', 'International' if 'INTL' in text or 'INTERNATIONAL' in text else 'US', 'Bonds', None
    if any(w in text for w in ('TARGET', 'RETIREMENT 20', 'LIFECYCLE', 'FREEDOM 20')):
        return 'target_date', 'Global', 'Target date', None
    if 'REIT' in text or 'REAL ESTATE' in text:
        return 'real_estate', 'US', 'REITs', None
    if any(w in text for w in ('INTL', 'INTERNATIONAL', 'EMERGING', 'DEVELOPED', 'EX US', 'EX-US', 'WORLD')):
        return 'stocks', 'International', 'International', None
    return 'stocks', 'US', 'Unclassified', None


@dataclass
class PortfolioAnalysis:
    total_cents: int
    cost_basis_cents: int
    unrealized_gain_cents: int
    allocation: dict[str, float]             # stocks / bonds / cash / real_estate / other, % (target-date funds split)
    by_asset_class: dict[str, int]
    by_region: dict[str, int]
    by_sector: dict[str, int]
    by_account_type: dict[str, int]
    weighted_expense_ratio: float | None
    annual_fee_cents: int
    concentration: list[tuple[str, float]]   # positions > 10% of portfolio
    overlaps: list[tuple[str, str, list[str]]]
    unrealized_losses_taxable: list[tuple[str, float]]
    unclassified_cents: int = 0
    positions: list[Position] = field(default_factory=list)


def analyze(positions: list[Position]) -> PortfolioAnalysis:
    total = sum(p.value_cents for p in positions)
    known_total = sum(p.value_cents for p in positions if p.asset_class != 'unknown')
    by_class: dict[str, int] = defaultdict(int)
    by_region: dict[str, int] = defaultdict(int)
    by_sector: dict[str, int] = defaultdict(int)
    by_account: dict[str, int] = defaultdict(int)
    stock_equiv = bond_equiv = cash_equiv = re_equiv = 0.0
    fee_weighted, fee_base = 0.0, 0
    for p in positions:
        by_class[p.asset_class] += p.value_cents
        by_region[p.region] += p.value_cents
        by_sector[p.sector] += p.value_cents
        by_account[p.account_type] += p.value_cents
        if p.asset_class == 'target_date':
            share = target_date_equity_share(p.name or p.sector)
            stock_equiv += p.value_cents * share
            bond_equiv += p.value_cents * (1 - share)
        elif p.asset_class == 'stocks':
            stock_equiv += p.value_cents
        elif p.asset_class == 'bonds':
            bond_equiv += p.value_cents
        elif p.asset_class == 'cash':
            cash_equiv += p.value_cents
        elif p.asset_class == 'real_estate':
            re_equiv += p.value_cents
        elif p.asset_class != 'unknown':
            stock_equiv += p.value_cents
        if p.expense_ratio is not None:
            fee_weighted += p.expense_ratio * p.value_cents
            fee_base += p.value_cents
    allocation = {k: round(v / known_total * 100, 1) if known_total else 0.0 for k, v in
                  (('stocks', stock_equiv), ('bonds', bond_equiv), ('cash', cash_equiv), ('real_estate', re_equiv))}
    by_symbol: dict[str, int] = defaultdict(int)
    for p in positions:
        by_symbol[p.symbol] += p.value_cents
    concentration = sorted(((s, round(v / total * 100, 1)) for s, v in by_symbol.items()
                            if total and v / total > 0.10 and REFERENCE.get(s, ('stocks', '', '', None, ()))[3] is None
                            and s not in ('CASH', 'UNSPECIFIED')), key=lambda x: -x[1])
    overlaps = []
    held = list(by_symbol)
    for i, a in enumerate(held):
        for b in held[i + 1:]:
            top_a, top_b = set(REFERENCE.get(a, ('', '', '', None, ()))[4]), set(REFERENCE.get(b, ('', '', '', None, ()))[4])
            shared = sorted(top_a & top_b)
            if len(shared) >= 4:
                overlaps.append((a, b, shared))
        # A single stock also held inside a fund you own.
        for fund in held:
            if a in REFERENCE.get(fund, ('', '', '', None, ()))[4]:
                overlaps.append((a, fund, [a]))
    weighted_er = round(fee_weighted / fee_base, 3) if fee_base else None
    cost = sum(p.cost_basis_cents or 0 for p in positions if p.cost_basis_cents is not None)
    value_with_cost = sum(p.value_cents for p in positions if p.cost_basis_cents is not None)
    losses = sorted(((p.symbol, (p.cost_basis_cents - p.value_cents) / 100) for p in positions
                     if p.tax_treatment == 'taxable' and p.cost_basis_cents and p.value_cents < p.cost_basis_cents),
                    key=lambda x: -x[1])
    return PortfolioAnalysis(
        total_cents=total, cost_basis_cents=cost, unrealized_gain_cents=value_with_cost - cost,
        allocation=allocation, by_asset_class=dict(by_class), by_region=dict(by_region), by_sector=dict(by_sector),
        by_account_type=dict(by_account), weighted_expense_ratio=weighted_er,
        annual_fee_cents=round(fee_weighted / 100) if fee_base else 0, concentration=concentration,
        overlaps=overlaps, unrealized_losses_taxable=losses, unclassified_cents=total - known_total,
        positions=positions)


def target_stock_allocation(age: int, risk_tolerance: str, years_to_retirement: int) -> float:
    """Age/risk-based guideline for the stock share (%). A planning heuristic,
    not a recommendation: 110 - age, shifted by risk tolerance, bounded 20-95."""
    base = 110 - age
    shift = {'conservative': -15, 'moderate': 0, 'aggressive': 10}.get((risk_tolerance or 'moderate').lower(), 0)
    if years_to_retirement <= 5:
        shift -= 5
    return float(max(20, min(95, base + shift)))


def allocation_assessment(analysis: PortfolioAnalysis, age: int, risk_tolerance: str, years_to_retirement: int) -> dict:
    target = target_stock_allocation(age, risk_tolerance, years_to_retirement)
    actual = analysis.allocation.get('stocks', 0.0)
    drift = round(actual - target, 1)
    if abs(drift) <= 5:
        verdict = 'Your stock allocation is in line with the guideline for your age and risk tolerance.'
    elif drift > 0:
        verdict = (f'You hold {drift:.0f} points more stock than the guideline: higher expected growth but deeper '
                   f'drawdowns{" close to retirement" if years_to_retirement <= 10 else ""}.')
    else:
        verdict = (f'You hold {-drift:.0f} points less stock than the guideline: smoother ride, but lower expected '
                   'growth may slow progress toward retirement.')
    return {'target_stocks_pct': target, 'actual_stocks_pct': actual, 'drift_pct': drift, 'verdict': verdict}


def xirr(cash_flows: list[tuple[date, float]]) -> float | None:
    """Money-weighted annualized return. Flows: deposits negative, final value positive."""
    if len(cash_flows) < 2 or not any(v > 0 for _, v in cash_flows) or not any(v < 0 for _, v in cash_flows):
        return None
    start = min(d for d, _ in cash_flows)

    def npv(rate: float) -> float:
        return sum(v / (1 + rate) ** ((d - start).days / 365.0) for d, v in cash_flows)
    low, high = -0.99, 10.0
    if npv(low) * npv(high) > 0:
        return None
    for _ in range(200):
        mid = (low + high) / 2
        if npv(low) * npv(mid) <= 0:
            high = mid
        else:
            low = mid
    return round((low + high) / 2 * 100, 2)


def performance(value_history: list[tuple[date, int]], contributions: list[tuple[date, int]]) -> dict:
    """Annualized money-weighted return over the available history, plus the
    simple growth split into contributions vs. market growth."""
    if len(value_history) < 2:
        return {'annualized_return_pct': None, 'growth_cents': 0, 'contributions_cents': 0, 'market_gain_cents': 0}
    (start_date, start_value), (end_date, end_value) = value_history[0], value_history[-1]
    contrib = [(d, c) for d, c in contributions if start_date < d <= end_date]
    flows = [(start_date, -start_value / 100)] + [(d, -c / 100) for d, c in contrib] + [(end_date, end_value / 100)]
    contributed = sum(c for _, c in contrib)
    return {'annualized_return_pct': xirr(flows) if (end_date - start_date).days >= 60 else None,
            'growth_cents': end_value - start_value, 'contributions_cents': contributed,
            'market_gain_cents': end_value - start_value - contributed,
            'period': (start_date, end_date)}


def blended_benchmark_return(allocation: dict[str, float], scenario: dict[str, float]) -> float:
    """Expected return of a benchmark portfolio with the same stock/bond/cash mix."""
    stocks, bonds, cash = (allocation.get(k, 0.0) for k in ('stocks', 'bonds', 'cash'))
    other = max(0.0, 100 - stocks - bonds - cash)
    return round((stocks + other) / 100 * scenario['stocks'] + bonds / 100 * scenario['bonds'] + cash / 100 * scenario['cash'], 2)


def employer_match_analysis(salary: float, contribution_pct: float, match_pct: float | None,
                            match_limit_pct: float | None) -> dict:
    """E.g. 50% match on the first 6% of salary."""
    if not salary or not match_pct or not match_limit_pct:
        return {'match_received': 0.0, 'match_available': 0.0, 'missed': 0.0}
    available = salary * match_limit_pct / 100 * match_pct / 100
    received = salary * min(contribution_pct, match_limit_pct) / 100 * match_pct / 100
    return {'match_received': received, 'match_available': available, 'missed': max(0.0, available - received)}
