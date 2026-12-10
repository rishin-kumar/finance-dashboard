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

"""US tax calculations (federal brackets, capital gains, Social Security
taxation, RMDs) and tax-planning opportunity detection.

Estimates for planning only: not tax advice and no substitute for a
qualified tax professional. All rates/thresholds come from the editable,
versioned assumptions.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# IRS Uniform Lifetime Table (2022+), distribution period by age.
UNIFORM_LIFETIME = {
    72: 27.4, 73: 26.5, 74: 25.5, 75: 24.6, 76: 23.7, 77: 22.9, 78: 22.0, 79: 21.1, 80: 20.2, 81: 19.4, 82: 18.5,
    83: 17.7, 84: 16.8, 85: 16.0, 86: 15.2, 87: 14.4, 88: 13.7, 89: 12.9, 90: 12.2, 91: 11.5, 92: 10.8, 93: 10.1,
    94: 9.5, 95: 8.9, 96: 8.4, 97: 7.8, 98: 7.3, 99: 6.8, 100: 6.4, 101: 6.0, 102: 5.6, 103: 5.2, 104: 4.9,
    105: 4.6, 106: 4.3, 107: 4.1, 108: 3.9, 109: 3.7, 110: 3.5,
}


def filing_key(status: str | None) -> str:
    status = (status or 'single').lower()
    if status.startswith('married') and 'separ' not in status:
        return 'married_joint'
    if status.startswith('head'):
        return 'head_of_household'
    return 'single'


def bracket_tax(income: float, brackets: list[list]) -> float:
    tax, lower = 0.0, 0.0
    for upper, rate in brackets:
        top = float('inf') if upper is None else float(upper)
        if income > lower:
            tax += (min(income, top) - lower) * rate / 100
        lower = top
    return tax


def marginal_rate(income: float, brackets: list[list]) -> float:
    lower = 0.0
    for upper, rate in brackets:
        top = float('inf') if upper is None else float(upper)
        if income < top:
            return float(rate)
        lower = top
    return float(brackets[-1][1])


def bracket_room(income: float, brackets: list[list], target_rate: float) -> float:
    """Dollars of additional ordinary income before leaving the ``target_rate`` bracket."""
    for upper, rate in brackets:
        if rate == target_rate and upper is not None:
            return max(0.0, float(upper) - income)
    return 0.0


def taxable_social_security(ss_benefits: float, other_income: float, status: str) -> float:
    """Portion of Social Security that is taxable (provisional-income method)."""
    base1, base2 = (32000, 44000) if status == 'married_joint' else (25000, 34000)
    provisional = other_income + ss_benefits / 2
    if provisional <= base1:
        return 0.0
    if provisional <= base2:
        return min(0.5 * (provisional - base1), 0.5 * ss_benefits)
    return min(0.85 * ss_benefits, 0.85 * (provisional - base2) + min(0.5 * (base2 - base1), 0.5 * ss_benefits))


@dataclass
class TaxResult:
    gross_income: float
    taxable_ordinary: float
    federal_ordinary: float
    federal_ltcg: float
    niit: float
    state: float
    fica: float
    total: float
    effective_rate_pct: float
    marginal_rate_pct: float
    details: dict = field(default_factory=dict)


def compute_tax(tax_cfg: dict, status: str, ordinary_income: float, ltcg_and_qualified_div: float = 0.0,
                social_security: float = 0.0, pretax_deductions: float = 0.0, wages_for_fica: float = 0.0,
                state_rate_pct: float = 0.0, itemized: float = 0.0) -> TaxResult:
    key = filing_key(status)
    brackets = tax_cfg['federal_brackets'][key]
    deduction = max(tax_cfg['standard_deduction'][key], itemized)
    agi_ordinary = max(0.0, ordinary_income - pretax_deductions)
    ss_taxable = taxable_social_security(social_security, agi_ordinary + ltcg_and_qualified_div, key)
    taxable_ordinary = max(0.0, agi_ordinary + ss_taxable - deduction)
    federal_ordinary = bracket_tax(taxable_ordinary, brackets)
    # Long-term gains stack on top of ordinary income.
    remaining_deduction = max(0.0, deduction - agi_ordinary - ss_taxable)
    ltcg_taxable = max(0.0, ltcg_and_qualified_div - remaining_deduction)
    federal_ltcg = bracket_tax(taxable_ordinary + ltcg_taxable, tax_cfg['ltcg_brackets'][key]) - \
        bracket_tax(taxable_ordinary, tax_cfg['ltcg_brackets'][key])
    magi = agi_ordinary + ss_taxable + ltcg_and_qualified_div
    niit = max(0.0, min(ltcg_and_qualified_div, magi - tax_cfg['niit_threshold'][key])) * tax_cfg['niit_rate'] / 100
    state = max(0.0, agi_ordinary + ltcg_and_qualified_div - deduction) * state_rate_pct / 100
    fica = (min(wages_for_fica, tax_cfg['fica_ss_wage_base']) * tax_cfg['fica_ss_rate'] / 100
            + wages_for_fica * tax_cfg['fica_medicare_rate'] / 100) if wages_for_fica else 0.0
    total = federal_ordinary + federal_ltcg + niit + state + fica
    gross = ordinary_income + ltcg_and_qualified_div + social_security
    return TaxResult(
        gross_income=gross, taxable_ordinary=taxable_ordinary, federal_ordinary=federal_ordinary,
        federal_ltcg=federal_ltcg, niit=niit, state=state, fica=fica, total=total,
        effective_rate_pct=total / gross * 100 if gross else 0.0,
        marginal_rate_pct=marginal_rate(taxable_ordinary, brackets) + state_rate_pct,
        details={'deduction': deduction, 'ss_taxable': ss_taxable, 'ltcg_taxable': ltcg_taxable},
    )


def gross_up_for_net(tax_cfg: dict, status: str, net_needed: float, social_security: float = 0.0,
                     other_ordinary: float = 0.0, state_rate_pct: float = 0.0) -> tuple[float, float]:
    """Find the traditional-account withdrawal that leaves ``net_needed`` after tax
    (on top of Social Security and other ordinary income). Returns (withdrawal, tax)."""
    if net_needed <= 0:
        return 0.0, 0.0
    base = compute_tax(tax_cfg, status, other_ordinary, social_security=social_security, state_rate_pct=state_rate_pct).total
    low, high = net_needed, net_needed * 2 + 50000
    for _ in range(60):
        mid = (low + high) / 2
        tax = compute_tax(tax_cfg, status, other_ordinary + mid, social_security=social_security,
                          state_rate_pct=state_rate_pct).total - base
        if mid - tax < net_needed:
            low = mid
        else:
            high = mid
    tax = compute_tax(tax_cfg, status, other_ordinary + high, social_security=social_security,
                      state_rate_pct=state_rate_pct).total - base
    return high, tax


def rmd_start_age(birth_year: int) -> int:
    return 75 if birth_year >= 1960 else 73


def rmd_amount(age: int, prior_year_end_balance: float, birth_year: int) -> float:
    if age < rmd_start_age(birth_year) or prior_year_end_balance <= 0:
        return 0.0
    return prior_year_end_balance / UNIFORM_LIFETIME.get(age, 3.5)


def social_security_benefit(pia_monthly_at_fra: float, claim_age: float, fra: float = 67) -> float:
    """Monthly benefit when claiming at ``claim_age`` given the benefit at full retirement age."""
    months = round((claim_age - fra) * 12)
    if months < 0:
        early = -months
        reduction = min(early, 36) * 5 / 9 / 100 + max(0, early - 36) * 5 / 12 / 100
        return pia_monthly_at_fra * (1 - reduction)
    return pia_monthly_at_fra * (1 + min(months, (70 - fra) * 12) * (2 / 3) / 100)


@dataclass
class TaxOpportunity:
    title: str
    detail: str
    estimated_annual_impact: float | None = None
    category: str = 'tax'


def find_opportunities(*, tax_cfg: dict, status: str, ages: list[int], gross_income: float, pretax_contrib: float,
                       roth_contrib: float, employer_match_missed: float, has_hdhp: bool, hsa_contrib: float,
                       has_children: bool, has_529: bool, unrealized_losses: list[tuple[str, float]],
                       traditional_balance: float, years_to_retirement: int, state_rate_pct: float,
                       retirement_marginal_estimate: float) -> list[TaxOpportunity]:
    key = filing_key(status)
    limits = tax_cfg['limits']
    taxable_now = max(0.0, gross_income - pretax_contrib - tax_cfg['standard_deduction'][key])
    marginal_now = marginal_rate(taxable_now, tax_cfg['federal_brackets'][key]) + state_rate_pct
    opportunities: list[TaxOpportunity] = []
    oldest = max(ages) if ages else 40
    employee_limit = limits['401k_employee'] + (limits['401k_catchup_50'] if oldest >= 50 else 0)
    if employer_match_missed > 0:
        opportunities.append(TaxOpportunity(
            'Capture the full employer match',
            f'You are leaving about ${employer_match_missed:,.0f}/yr of employer matching on the table. '
            'This is typically the highest-return, lowest-risk move available.', employer_match_missed, 'retirement'))
    room = employee_limit * max(1, len([a for a in ages if a < 75])) - pretax_contrib - roth_contrib
    if room > 1000 and gross_income > 0:
        opportunities.append(TaxOpportunity(
            'Room to contribute more to workplace retirement plans',
            f'About ${room:,.0f} of unused 401(k)/403(b) contribution room this year '
            f'(limit ${employee_limit:,.0f} per person). At a {marginal_now:.0f}% marginal rate, pre-tax '
            f'contributions would cut this year\'s tax by up to ${room * marginal_now / 100:,.0f}.',
            room * marginal_now / 100))
    if marginal_now > retirement_marginal_estimate + 5:
        opportunities.append(TaxOpportunity(
            'Favor Traditional (pre-tax) contributions',
            f'Your marginal rate now (~{marginal_now:.0f}%) looks higher than the estimate for retirement '
            f'(~{retirement_marginal_estimate:.0f}%), so deferring tax is likely worth more than paying it now.'))
    elif marginal_now + 3 < retirement_marginal_estimate or marginal_now <= 15:
        opportunities.append(TaxOpportunity(
            'Favor Roth contributions',
            f'Your marginal rate now (~{marginal_now:.0f}%) is low relative to the retirement estimate '
            f'(~{retirement_marginal_estimate:.0f}%); paying tax now via Roth may reduce lifetime taxes.'))
    phaseout = tax_cfg.get('roth_ira_phaseout', {}).get(key)
    if phaseout and gross_income - pretax_contrib > phaseout[1]:
        opportunities.append(TaxOpportunity(
            'Backdoor Roth IRA',
            f'Income appears above the Roth IRA limit (${phaseout[1]:,.0f}). A non-deductible Traditional IRA '
            'contribution followed by a Roth conversion may work; watch the pro-rata rule if you hold '
            'pre-tax IRA balances. Confirm with a tax professional.'))
    if traditional_balance > 250000 and years_to_retirement <= 10:
        opportunities.append(TaxOpportunity(
            'Plan Roth conversions in low-income years',
            f'With ${traditional_balance:,.0f} in pre-tax accounts, required minimum distributions could push '
            'you into higher brackets later. The years between retirement and Social Security/RMDs are often '
            'ideal for partial Roth conversions that fill the 12%/22% brackets.'))
    if has_hdhp:
        hsa_limit = limits['hsa_family'] if key == 'married_joint' else limits['hsa_self']
        if hsa_contrib < hsa_limit:
            opportunities.append(TaxOpportunity(
                'Max out your HSA',
                f'HSAs are triple tax-advantaged. Unused room about ${hsa_limit - hsa_contrib:,.0f} this year.',
                (hsa_limit - hsa_contrib) * marginal_now / 100))
    if has_children and not has_529:
        opportunities.append(TaxOpportunity(
            'Consider a 529 education savings plan',
            'Earnings grow tax-free for qualified education costs, and many states give a deduction for contributions.'))
    harvestable = sum(loss for _, loss in unrealized_losses)
    if harvestable > 1000:
        names = ', '.join(sym for sym, _ in unrealized_losses[:4])
        opportunities.append(TaxOpportunity(
            'Tax-loss harvesting',
            f'Taxable positions with about ${harvestable:,.0f} of unrealized losses ({names}). Selling and buying a '
            'similar (not substantially identical) fund can offset gains plus up to $3,000 of ordinary income. '
            'Avoid wash sales (repurchasing within 30 days).', min(harvestable, 3000) * marginal_now / 100))
    if oldest >= 70:
        opportunities.append(TaxOpportunity(
            'Qualified charitable distributions',
            'From age 70½ you can give directly from an IRA to charity (counts toward RMDs, excluded from income).'))
    return opportunities
