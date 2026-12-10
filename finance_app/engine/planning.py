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

"""Financial health score, what-if simulator, lifestyle inflation,
financial-independence calculator and population benchmarks."""
from __future__ import annotations

from dataclasses import dataclass, field

from .networth import amortize, months_to_target, payment_for_term
from .retirement import PlanInputs, Shock, deterministic, monte_carlo

# --------------------------------------------------------------------------- health score
HEALTH_WEIGHTS = {
    'savings_rate': 15, 'emergency_fund': 15, 'debt_to_income': 15, 'net_worth_growth': 10,
    'diversification': 10, 'retirement_readiness': 20, 'expense_management': 10, 'insurance': 5,
}


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, value))


def health_score(metrics: dict) -> tuple[float, dict[str, dict]]:
    """Score 0-100 from eight components. Missing inputs are skipped and the
    remaining weights re-normalized, so the score never invents data."""
    components: dict[str, dict] = {}

    def add(key: str, score: float | None, detail: str) -> None:
        if score is not None:
            components[key] = {'score': round(_clamp(score), 1), 'weight': HEALTH_WEIGHTS[key], 'detail': detail}
    sr = metrics.get('savings_rate')
    add('savings_rate', None if sr is None else sr / 20 * 100,
        f'Savings rate {sr:.0f}% (20%+ scores full marks).' if sr is not None else '')
    ef = metrics.get('emergency_months_ratio')
    add('emergency_fund', None if ef is None else ef * 100,
        f'Emergency fund covers {ef * 100:.0f}% of the recommended target.' if ef is not None else '')
    dti = metrics.get('debt_to_income')
    add('debt_to_income', None if dti is None else 100 - max(0.0, dti - 10) * 2.5,
        f'Debt payments are {dti:.0f}% of gross income (under 10% is ideal; 36%+ is stretched).' if dti is not None else '')
    nwg = metrics.get('net_worth_growth_pct')
    add('net_worth_growth', None if nwg is None else 50 + nwg * 5,
        f'Net worth changed {nwg:+.1f}% over the last year.' if nwg is not None else '')
    div = metrics.get('diversification')
    add('diversification', div, 'Penalized for single positions over 10% and large drift from the target allocation.'
        if div is not None else '')
    rr = metrics.get('retirement_success')
    add('retirement_readiness', None if rr is None else (rr - 50) * 2,
        f'Monte Carlo success probability {rr:.0f}%.' if rr is not None else '')
    em = metrics.get('budget_adherence')
    add('expense_management', em, f'{em:.0f}% of budgeted categories within budget recently.' if em is not None else '')
    ins = metrics.get('insurance_score')
    add('insurance', ins, 'Deductions for each critical or warning insurance gap.' if ins is not None else '')
    if not components:
        return 0.0, {}
    total_weight = sum(c['weight'] for c in components.values())
    score = sum(c['score'] * c['weight'] for c in components.values()) / total_weight
    return round(score, 1), components


# --------------------------------------------------------------------------- lifestyle inflation
def lifestyle_inflation(income_change_cents: int, discretionary_change_cents: int, savings_rate_now: float | None,
                        savings_rate_before: float | None, years_to_retirement: int, real_return_pct: float = 4.5) -> dict:
    """Spending that rises with income. Ratio = extra discretionary spend per
    extra dollar of income. The retirement impact is the future value of
    that extra spending had it been invested instead."""
    if income_change_cents <= 0:
        return {'detected': False, 'ratio': None, 'message': 'Income has not risen over the comparison window.'}
    ratio = discretionary_change_cents / income_change_cents
    detected = ratio > 0.5 and discretionary_change_cents > 0 and (
        savings_rate_now is None or savings_rate_before is None or savings_rate_now < savings_rate_before)
    annual_extra = max(0, discretionary_change_cents) / 100
    rate = real_return_pct / 100
    impact = sum(annual_extra * (1 + rate) ** y for y in range(years_to_retirement)) if years_to_retirement else 0.0
    message = (f'{ratio * 100:.0f} cents of every extra income dollar went to discretionary spending. Investing that '
               f'${annual_extra:,.0f}/yr instead could add ~${impact:,.0f} (today\'s dollars) by retirement.'
               if detected else f'Spending grew {ratio * 100:.0f}% as fast as income; no significant lifestyle inflation.')
    return {'detected': detected, 'ratio': round(ratio, 2), 'annual_extra': annual_extra,
            'retirement_impact_today': round(impact), 'message': message}


# --------------------------------------------------------------------------- FI calculator
def financial_independence(annual_expenses: float, invested: float, annual_savings: float, withdrawal_rate_pct: float,
                           real_return_pct: float, effective_tax_pct: float, age: int) -> dict:
    """FI number = after-tax annual spending grossed up for tax / withdrawal rate."""
    gross_need = annual_expenses / (1 - effective_tax_pct / 100)
    fi_number = gross_need / (withdrawal_rate_pct / 100)
    months = months_to_target(invested, annual_savings / 12, real_return_pct, fi_number)
    coast_age = None
    rate = real_return_pct / 100
    for years_left in range(0, 60):
        if invested * (1 + rate) ** years_left >= fi_number:
            coast_age = age + years_left
            break
    return {'fi_number': round(fi_number), 'progress_pct': round(invested / fi_number * 100, 1) if fi_number else 0,
            'years_to_fi': round(months / 12, 1) if months is not None else None,
            'fi_age': round(age + months / 12, 1) if months is not None else None,
            'coast_fi_age': coast_age, 'gross_annual_need': round(gross_need)}


# --------------------------------------------------------------------------- benchmarks
def benchmark(age: int, net_worth: float, salary: float, retirement_savings: float, savings_rate: float | None,
              bench: dict) -> list[dict]:
    """Population benchmarks: what is typical, NOT what is right for you."""
    rows = []
    for upper, median in bench['median_net_worth_by_age']:
        if age < upper:
            rows.append({'metric': 'Net worth vs. median for your age group', 'you': net_worth, 'benchmark': median,
                         'source': bench['source_net_worth'], 'kind': 'population'})
            break
    if salary:
        multiple = next((m for a, m in reversed(bench['savings_multiple_by_age']) if age >= a), None)
        if multiple:
            rows.append({'metric': 'Retirement savings as a multiple of salary', 'you': round(retirement_savings / salary, 1),
                         'benchmark': multiple, 'source': bench['source_savings_multiple'], 'kind': 'rule of thumb'})
    if savings_rate is not None:
        rows.append({'metric': 'Savings rate (%)', 'you': savings_rate, 'benchmark': bench['us_personal_saving_rate_pct'],
                     'source': bench['source_savings_rate'], 'kind': 'population'})
    return rows


# --------------------------------------------------------------------------- what-if simulator
WHAT_IF_TYPES = {
    'buy_car': 'Purchase a vehicle', 'invest_more': 'Invest more every month', 'pay_mortgage_early': 'Pay extra on the mortgage',
    'retire_at': 'Retire at a different age', 'expenses_change': 'Change annual expenses',
    'relocate_retirement': 'Move to a lower-cost state in retirement', 'inheritance': 'Receive an inheritance',
    'spouse_stops_working': 'One spouse stops working', 'one_time_purchase': 'Large one-time purchase',
}


@dataclass
class WhatIfResult:
    title: str
    monthly_cashflow_change: float
    net_worth_change_10y: float
    portfolio_at_retirement_change: float
    retirement_success_before: float
    retirement_success_after: float
    retirement_gap_before: float
    retirement_gap_after: float
    details: list[str] = field(default_factory=list)
    verdict: str = ''


def apply_what_if(base: PlanInputs, kind: str, params: dict, mortgage_balance: float = 0.0,
                  mortgage_rate: float = 0.0) -> tuple[PlanInputs, float, float, list[str]]:
    """Returns (modified inputs, monthly cash-flow change, extra 10-year net-worth
    effect outside the portfolio, explanation lines)."""
    trial = base.with_changes(shocks=list(base.shocks))
    details: list[str] = []
    monthly_change, other_nw = 0.0, 0.0
    if kind == 'buy_car':
        price = float(params.get('price', 50000))
        down = float(params.get('down_payment', price * 0.2))
        rate = float(params.get('loan_rate', 7.0))
        years = int(params.get('loan_years', 5))
        running = float(params.get('extra_annual_costs', price * 0.04))
        loan = max(0.0, price - down)
        payment = payment_for_term(loan, rate, years * 12) if loan else 0.0
        trial.shocks.append(Shock('expense', 0, down))
        if loan:
            trial.shocks.append(Shock('annual_expense', 0, payment * 12, years))
        trial.shocks.append(Shock('annual_expense', 0, running, 10))
        monthly_change = -(payment + running / 12)
        car_value_10 = price * 0.85 ** 10
        other_nw = car_value_10
        details += [f'Down payment ${down:,.0f}; loan ${loan:,.0f} at {rate}% for {years} years = ${payment:,.0f}/month.',
                    f'Running costs (insurance, fuel, maintenance increase) ~${running:,.0f}/yr.',
                    f'Vehicles depreciate ~15%/yr: worth about ${car_value_10:,.0f} in 10 years.',
                    f'Total interest paid: ${payment * years * 12 - loan:,.0f}.']
    elif kind in ('invest_more',):
        amount = float(params.get('monthly', 2000))
        trial.taxable_savings_annual += amount * 12
        monthly_change = -amount
        details.append(f'${amount:,.0f}/month invested until retirement at the selected return scenario.')
    elif kind == 'pay_mortgage_early':
        extra = float(params.get('extra_monthly', 500))
        payment = base.mortgage_payment_annual / 12
        if not mortgage_balance or not payment:
            details.append('No mortgage balance/payment recorded: add your mortgage in Accounts first.')
        else:
            from datetime import date
            today = date(base.year, 1, 1)
            before = amortize(mortgage_balance, mortgage_rate, payment, today)
            after = amortize(mortgage_balance, mortgage_rate, payment + extra, today)
            if before.months and after.months:
                years_extra = after.months / 12
                freed_years = (before.months - after.months) / 12
                trial.shocks.append(Shock('annual_expense', 0, extra * 12, max(1, round(years_extra))))
                trial.shocks.append(Shock('annual_expense', max(1, round(years_extra)), -payment * 12, max(1, round(freed_years))))
                trial.mortgage_payoff_year = after.payoff_date.year
                details += [f'Payoff moves from {before.payoff_date:%b %Y} to {after.payoff_date:%b %Y}.',
                            f'Interest saved: ${(before.total_interest_cents - after.total_interest_cents) / 100:,.0f}.',
                            'After payoff, the freed-up mortgage payment is assumed to be invested.',
                            f'Compare: the guaranteed "return" is your mortgage rate ({mortgage_rate}%) vs. the '
                            'expected (not guaranteed) portfolio return.']
            monthly_change = -extra
    elif kind == 'retire_at':
        age = int(params.get('age', base.primary.retirement_age))
        shift = age - trial.primary.retirement_age
        trial.primary.retirement_age = age
        for other in trial.people[1:]:
            other.retirement_age = max(other.age, other.retirement_age + shift)
        details.append(f'Retirement at {age} instead of {base.primary.retirement_age}.')
    elif kind == 'expenses_change':
        pct = float(params.get('pct', 10))
        trial.expense_multiplier *= 1 + pct / 100
        extra = base.current_expenses_annual * pct / 100
        trial.taxable_savings_annual -= extra
        monthly_change = -extra / 12
        details.append(f'Annual spending {pct:+.0f}% (${extra:+,.0f}/yr) now and in retirement.')
    elif kind == 'relocate_retirement':
        pct = float(params.get('expense_reduction_pct', 15))
        trial.retirement_expense_multiplier *= 1 - pct / 100
        if params.get('state'):
            trial.retirement_state = params['state']
        details.append(f'Retirement spending {-pct:.0f}% after moving'
                       f'{" to " + params["state"] if params.get("state") else ""}; state tax follows the new state.')
    elif kind == 'inheritance':
        amount = float(params.get('amount', 100000))
        years = int(params.get('years_from_now', 5))
        trial.shocks.append(Shock('inflow', years, amount))
        details.append(f'${amount:,.0f} (today\'s dollars) received in {years} years and invested.')
    elif kind == 'spouse_stops_working':
        index = min(len(trial.people) - 1, int(params.get('person_index', 1)))
        person = trial.people[index]
        net = person.gross_salary * 0.7 - person.gross_salary * person.contrib_pct / 100
        person.gross_salary = 0.0
        trial.taxable_savings_annual -= net
        monthly_change = -net / 12
        details.append(f'{person.name} stops working: about ${net:,.0f}/yr of take-home pay and their retirement '
                       'contributions and employer match stop.')
    elif kind == 'one_time_purchase':
        amount = float(params.get('amount', 25000))
        trial.shocks.append(Shock('expense', 0, amount))
        details.append(f'One-time ${amount:,.0f} paid from savings today.')
    return trial, monthly_change, other_nw, details


def what_if(base: PlanInputs, kind: str, params: dict, runs: int = 1500, mortgage_balance: float = 0.0,
            mortgage_rate: float = 0.0) -> WhatIfResult:
    trial, monthly_change, other_nw, details = apply_what_if(base, kind, params, mortgage_balance, mortgage_rate)
    seed = int(base.assumptions['monte_carlo']['seed'])
    det_before, det_after = deterministic(base), deterministic(trial)
    mc_before, mc_after = monte_carlo(base, runs, seed), monte_carlo(trial, runs, seed)
    idx10 = min(10, len(det_before.rows) - 1, len(det_after.rows) - 1)
    nw_change = det_after.rows[idx10].end_balance - det_before.rows[idx10].end_balance + other_nw
    nw_change_today = nw_change / det_before.rows[idx10].price_index
    port_change = det_after.corpus_at_retirement - det_before.corpus_at_retirement
    threshold = base.assumptions['retirement']['success_threshold_pct']
    if mc_after.success_rate >= threshold and mc_after.success_rate >= mc_before.success_rate - 5:
        verdict = 'Affordable: your retirement plan stays on track.'
    elif mc_after.success_rate >= threshold:
        verdict = 'Affordable, but it noticeably reduces your retirement margin of safety.'
    else:
        verdict = (f'Risky: retirement success would fall to {mc_after.success_rate:.0f}% '
                   f'(target {threshold:.0f}%). Consider a smaller amount or offsetting savings.')
    return WhatIfResult(
        title=WHAT_IF_TYPES.get(kind, kind), monthly_cashflow_change=round(monthly_change),
        net_worth_change_10y=round(nw_change_today), portfolio_at_retirement_change=round(port_change),
        retirement_success_before=mc_before.success_rate, retirement_success_after=mc_after.success_rate,
        retirement_gap_before=round(det_before.gap), retirement_gap_after=round(det_after.gap),
        details=details + ['Net-worth change is in today\'s dollars; retirement figures are nominal estimates.'],
        verdict=verdict)
