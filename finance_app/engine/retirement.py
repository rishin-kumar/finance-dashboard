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

"""Retirement planning: corpus requirement, deterministic projection, Monte
Carlo simulation, withdrawal strategies, tax-efficient sequencing, stress
tests and what-if scenarios.

Model ``RETIRE-MC 1.0`` (versioned; every run logs version, seed and an
input fingerprint so results are reproducible).

Key modeling choices (all documented in the UI next to the results):
* One pooled portfolio for Monte Carlo; account-level detail (taxable,
  traditional, Roth, HSA, RMDs) is handled by the deterministic withdrawal
  sequencing model, which also supplies the effective tax rate on
  withdrawals used by Monte Carlo.
* Stock returns: Student-t (fat tails); bonds: normal, correlated with
  stocks; inflation: AR(1) around the configured mean.
* Expense buckets inflate at their own rates: general, lifestyle/travel,
  housing/property tax, healthcare.
* Stochastic longevity: Gompertz mortality with modal age set from each
  person's life-expectancy input.
* Values are nominal unless labeled "today's dollars" (deflated by the
  simulated general price index).
"""
from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field, replace

import numpy as np

from .investments import target_stock_allocation
from .networth import required_monthly
from .tax import compute_tax, gross_up_for_net, rmd_amount, social_security_benefit

MODEL_VERSION = 'RETIRE-MC 1.0'
SURVIVOR_EXPENSE_FACTOR = 0.72     # a surviving spouse typically needs ~70-80% of the couple's spending
PENSION_SURVIVOR_SHARE = 0.5
GOMPERTZ_B = 0.1
MAX_AGE = 110


@dataclass
class Person:
    name: str
    age: int
    birth_year: int
    retirement_age: int
    life_expectancy: int = 92
    gross_salary: float = 0.0
    salary_growth_pct: float = 3.0
    ss_monthly_at_fra: float = 0.0       # today's dollars, from the SSA statement
    ss_claim_age: int = 67
    pension_annual: float = 0.0          # today's dollars
    pension_start_age: int | None = None
    pension_cola: bool = False
    contrib_pct: float = 0.0             # employee workplace-plan contribution, % of salary
    roth_share_pct: float = 0.0          # share of that contribution going to Roth 401(k)
    employer_match_pct: float = 0.0      # e.g. 50 (% of employee contribution matched)
    employer_match_limit_pct: float = 0.0  # e.g. 6 (% of salary eligible for match)
    ira_annual: float = 0.0
    hsa_annual: float = 0.0
    death_age_override: int | None = None  # stress testing

    def employer_match(self, salary: float) -> float:
        return salary * min(self.contrib_pct, self.employer_match_limit_pct) / 100 * self.employer_match_pct / 100


@dataclass
class Shock:
    kind: str            # market_drop | expense | return_penalty | inflation_add | income_loss | annual_expense | ss_cut | inflow
    year_offset: int
    value: float
    years: int = 1


@dataclass
class PlanInputs:
    year: int
    people: list[Person]
    filing_status: str
    state: str | None
    retirement_state: str | None
    balances: dict[str, float]                 # taxable, traditional, roth, hsa
    taxable_savings_annual: float              # today's dollars per year into taxable (negative = drawing down)
    current_expenses_annual: float             # today's dollars, total household spending
    housing_expenses_annual: float
    healthcare_expenses_annual: float
    mortgage_payment_annual: float
    mortgage_payoff_year: int | None
    assumptions: dict
    retirement_expense_pct: float = 80.0
    extra_retirement_travel: float = 0.0
    other_retirement_income: float = 0.0
    stock_pct: float = 60.0
    glide_path: bool = True
    risk_tolerance: str = 'moderate'
    scenario: str | None = None
    shocks: list[Shock] = field(default_factory=list)
    expense_multiplier: float = 1.0
    retirement_expense_multiplier: float = 1.0
    plan_to_age: int | None = None
    stochastic_longevity: bool | None = None

    @property
    def primary(self) -> Person:
        return self.people[0]

    @property
    def years_to_retirement(self) -> int:
        return max(0, self.primary.retirement_age - self.primary.age)

    @property
    def horizon_age(self) -> int:
        return self.plan_to_age or int(self.assumptions['retirement']['plan_to_age'])

    def with_changes(self, **changes) -> 'PlanInputs':
        clone = copy.deepcopy(self)
        for key, value in changes.items():
            setattr(clone, key, value)
        return clone


@dataclass
class YearRow:
    year: int
    age: int
    start_balance: float
    contributions: float
    expenses: float
    income: float
    withdrawal: float
    end_balance: float
    price_index: float

    @property
    def end_balance_real(self) -> float:
        return self.end_balance / self.price_index


@dataclass
class DeterministicResult:
    rows: list[YearRow]
    corpus_at_retirement: float
    corpus_required: float
    gap: float                                 # required - projected (positive = shortfall)
    additional_monthly_savings: float          # nominal $/month to close the gap
    additional_monthly_savings_today: float
    first_year_expenses: float
    first_year_income: float
    first_year_withdrawal: float
    effective_tax_rate_pct: float
    ending_balance: float
    depletion_age: int | None
    retirement_price_index: float
    retirement_year: int
    expected_return_pct: float
    expense_breakdown_today: dict[str, float]

    @property
    def corpus_at_retirement_today(self) -> float:
        return self.corpus_at_retirement / self.retirement_price_index

    @property
    def corpus_required_today(self) -> float:
        return self.corpus_required / self.retirement_price_index


@dataclass
class MonteCarloResult:
    runs: int
    seed: int
    success_rate: float                         # % of runs funding the plan for the household's lifetime/horizon
    survival_by_age: dict[int, float]           # % of runs with money left at age X (if you live that long)
    percentiles_nominal: dict[str, list[float]]  # p10/p25/p50/p75/p90 by year
    percentiles_real: dict[str, list[float]]
    ages: list[int]
    median_depletion_age: float | None
    spending_shortfall_rate: float
    median_balance_at_retirement: float
    median_balance_at_retirement_real: float
    model_version: str = MODEL_VERSION


# --------------------------------------------------------------------------- helpers
def retirement_expense_buckets(inputs: PlanInputs) -> dict[str, float]:
    """Annual retirement spending in today's dollars by inflation bucket
    (healthcare is computed per person per year in the simulation)."""
    ret_year = inputs.year + inputs.years_to_retirement
    mortgage_ends = inputs.mortgage_payoff_year is not None and inputs.mortgage_payoff_year <= ret_year
    housing = inputs.housing_expenses_annual - (inputs.mortgage_payment_annual if mortgage_ends else 0)
    base = max(0.0, inputs.current_expenses_annual - inputs.housing_expenses_annual - inputs.healthcare_expenses_annual)
    pct = inputs.retirement_expense_pct / 100
    mult = inputs.expense_multiplier * inputs.retirement_expense_multiplier
    return {
        'general': base * pct * 0.7 * mult,
        'lifestyle': (base * pct * 0.3 + inputs.extra_retirement_travel) * mult,
        'housing': max(0.0, housing) * mult,
    }


def healthcare_cost_today(age: int, assumptions: dict) -> float:
    ret = assumptions['retirement']
    return ret['healthcare_medicare_per_person'] if age >= ret['medicare_age'] else ret['healthcare_pre_medicare_per_person']


def allocation_for(inputs: PlanInputs, age: int) -> tuple[float, float, float]:
    stock = (target_stock_allocation(age, inputs.risk_tolerance, max(0, inputs.primary.retirement_age - age))
             if inputs.glide_path else inputs.stock_pct)
    rest = 100 - stock
    return stock / 100, rest * 0.9 / 100, rest * 0.1 / 100


def effective_withdrawal_tax(inputs: PlanInputs) -> float:
    """Effective tax rate on portfolio withdrawals in the first retirement year
    (today's dollars, today's brackets: brackets are inflation-indexed)."""
    override = inputs.assumptions['tax'].get('retirement_effective_tax_override_pct')
    if override is not None:
        return float(override) / 100
    from .assumptions import state_tax_rate
    total = sum(max(0.0, v) for v in inputs.balances.values()) or 1.0
    trad_share = max(0.0, inputs.balances.get('traditional', 0.0)) / total
    taxable_share = max(0.0, inputs.balances.get('taxable', 0.0)) / total
    buckets = retirement_expense_buckets(inputs)
    ages = [p.age + inputs.years_to_retirement for p in inputs.people]
    need = sum(buckets.values()) + sum(healthcare_cost_today(a, inputs.assumptions) for a in ages)
    ss = sum(social_security_benefit(p.ss_monthly_at_fra, p.ss_claim_age) * 12 for p in inputs.people
             if p.age + inputs.years_to_retirement >= p.ss_claim_age)
    pension = sum(p.pension_annual for p in inputs.people)
    net_need = max(0.0, need - ss - pension - inputs.other_retirement_income)
    if net_need <= 0:
        return 0.0
    state_rate = state_tax_rate(inputs.assumptions, inputs.retirement_state or inputs.state)
    trad_part = net_need * trad_share
    gross, tax = gross_up_for_net(inputs.assumptions['tax'], inputs.filing_status, trad_part, social_security=ss,
                                  other_ordinary=pension, state_rate_pct=state_rate)
    # Taxable-account withdrawals: assume ~40% of each dollar is long-term gain.
    gain_part = net_need * taxable_share * 0.4
    ltcg = compute_tax(inputs.assumptions['tax'], inputs.filing_status, gross + pension, gain_part, ss,
                       state_rate_pct=state_rate).total - compute_tax(inputs.assumptions['tax'], inputs.filing_status,
                                                                      gross + pension, 0, ss, state_rate_pct=state_rate).total
    return min(0.5, (tax + ltcg) / (net_need + tax + ltcg))


def _gompertz_death_ages(rng: np.random.Generator, current_age: int, life_expectancy: int, n: int) -> np.ndarray:
    modal = life_expectancy + 3
    u = rng.random(n)
    inner = np.exp(GOMPERTZ_B * (current_age - modal)) - np.log(u)
    return np.minimum(MAX_AGE, modal + np.log(inner) / GOMPERTZ_B)


# --------------------------------------------------------------------------- core simulation
def _simulate(inputs: PlanInputs, runs: int, seed: int, stochastic: bool, longevity: bool,
              horizon_age: int, strategy: str | None = None) -> dict:
    a = inputs.assumptions
    scenario = a['returns']['scenarios'][inputs.scenario or a['returns']['selected_scenario']]
    vol = a['returns']['volatility']
    infl = a['inflation']
    ret_cfg = a['retirement']
    strategy = strategy or ret_cfg['withdrawal_strategy']
    fee = a['returns']['portfolio_fee_pct'] / 100
    primary = inputs.primary
    years = max(1, horizon_age - primary.age + 1)
    t_ret = inputs.years_to_retirement
    rng = np.random.default_rng(seed)
    n = runs

    # Draw all randomness up front (reproducible for a given seed).
    if stochastic:
        dof = a['returns'].get('fat_tails_dof') or 0
        if dof and dof > 2:
            z_s = rng.standard_t(dof, size=(n, years)) * math.sqrt((dof - 2) / dof)
        else:
            z_s = rng.standard_normal((n, years))
        rho = a['returns']['correlation_stocks_bonds']
        z_b = rho * z_s + math.sqrt(1 - rho ** 2) * rng.standard_normal((n, years))
        z_c = rng.standard_normal((n, years))
        z_i = rng.standard_normal((n, years))
        shock_draw = rng.random((n, years))
    else:
        z_s = z_b = z_c = z_i = np.zeros((n, years))
        shock_draw = np.ones((n, years))
    stock_r = scenario['stocks'] / 100 + vol['stocks'] / 100 * z_s
    bond_r = scenario['bonds'] / 100 + vol['bonds'] / 100 * z_b
    cash_r = scenario['cash'] / 100 + vol['cash'] / 100 * z_c
    infl_mean = infl['general'] / 100
    infl_vol = infl.get('volatility', 1.2) / 100

    # Per-person death ages.
    death_ages = []
    for p in inputs.people:
        if p.death_age_override is not None:
            death_ages.append(np.full(n, float(p.death_age_override)))
        elif longevity and stochastic:
            death_ages.append(_gompertz_death_ages(rng, p.age, p.life_expectancy, n))
        else:
            death_ages.append(np.full(n, float(MAX_AGE + 1)))

    buckets = retirement_expense_buckets(inputs)
    spreads = {'general': 0.0, 'lifestyle': (infl['lifestyle'] - infl['general']) / 100,
               'housing': (infl['housing'] - infl['general']) / 100,
               'healthcare': (infl['healthcare'] - infl['general']) / 100}
    idx = {k: np.ones(n) for k in spreads}
    pi_prev = np.full(n, infl_mean)
    balance = np.full(n, float(sum(max(0.0, v) for v in inputs.balances.values())))
    depleted_at = np.full(n, np.nan)
    shortfall = np.zeros(n, dtype=bool)
    balances = np.zeros((n, years))
    price_hist = np.ones((n, years))
    eff_tax = effective_withdrawal_tax(inputs)
    gross_factor = 1 / (1 - eff_tax)
    withdrawal_state = np.zeros(n)
    initial_rate = np.zeros(n)
    ss_mult = np.ones(n)
    rows: list[YearRow] = []
    first = {'expenses': 0.0, 'income': 0.0, 'withdrawal': 0.0}
    ret_price_index = 1.0

    for t in range(years):
        age = primary.age + t
        extra_infl = sum(s.value for s in inputs.shocks if s.kind == 'inflation_add' and s.year_offset <= t < s.year_offset + s.years)
        pi = infl_mean + 0.5 * (pi_prev - infl_mean) + infl_vol * z_i[:, t] + extra_infl / 100 if stochastic \
            else np.full(n, infl_mean + extra_infl / 100)
        pi = np.maximum(pi, -0.02)
        if t > 0:
            for key, spread in spreads.items():
                idx[key] = idx[key] * (1 + pi + spread)
        pi_prev = pi
        gen = idx['general']
        start_balance = balance.copy()
        alive = [age_p_alive(p, t, d) for p, d in zip(inputs.people, death_ages)]
        anyone_alive = np.logical_or.reduce(alive) if len(alive) > 1 else alive[0]
        both_alive = np.logical_and.reduce(alive) if len(alive) > 1 else alive[0]

        contributions = np.zeros(n)
        working_income = np.zeros(n)
        for p, p_alive in zip(inputs.people, alive):
            p_age = p.age + t
            if p_age < p.retirement_age and p.gross_salary:
                salary = p.gross_salary * (1 + p.salary_growth_pct / 100) ** t
                loss = any(s.kind == 'income_loss' and s.year_offset <= t < s.year_offset + s.years and
                           (s.value == 0 or inputs.people.index(p) == int(s.value) - 1) for s in inputs.shocks)
                if loss:
                    continue
                contrib = salary * p.contrib_pct / 100 + p.employer_match(salary) + (p.ira_annual + p.hsa_annual) * gen
                contributions += np.where(p_alive, contrib, 0.0)
                if t >= t_ret:
                    working_income += np.where(p_alive, salary * 0.7 - salary * p.contrib_pct / 100, 0.0)
        if t < t_ret:
            contributions += inputs.taxable_savings_annual * gen

        expenses = np.zeros(n)
        income = np.zeros(n)
        withdrawal = np.zeros(n)
        if t >= t_ret:
            survivor = np.where(both_alive, 1.0, SURVIVOR_EXPENSE_FACTOR) if len(inputs.people) > 1 else 1.0
            expenses = (buckets['general'] * idx['general'] + buckets['lifestyle'] * idx['lifestyle']
                        + buckets['housing'] * idx['housing']) * survivor
            for p, p_alive in zip(inputs.people, alive):
                expenses = expenses + np.where(p_alive, healthcare_cost_today(p.age + t, inputs.assumptions)
                                               * inputs.expense_multiplier * idx['healthcare'], 0.0)
            # Social Security: COLA follows general inflation; survivor keeps the larger benefit.
            for s in inputs.shocks:
                if s.kind == 'ss_cut' and t == s.year_offset:
                    ss_mult = ss_mult * (1 - s.value / 100)
            benefits = []
            for p in inputs.people:
                claimed = (p.age + t) >= p.ss_claim_age
                benefits.append(social_security_benefit(p.ss_monthly_at_fra, p.ss_claim_age) * 12 * claimed * gen * ss_mult)
            if len(inputs.people) > 1:
                b0, b1 = benefits[0], benefits[1]
                ss = np.where(both_alive, b0 + b1, np.where(anyone_alive, np.maximum(b0, b1), 0.0))
            else:
                ss = np.where(alive[0], benefits[0], 0.0)
            pension = np.zeros(n)
            for p, p_alive in zip(inputs.people, alive):
                start_age = p.pension_start_age or p.retirement_age
                if p.pension_annual and p.age + t >= start_age:
                    # COLA pensions track inflation; others are fixed in nominal terms from the start year.
                    base = p.pension_annual * (gen if p.pension_cola else (1 + infl_mean) ** max(0, start_age - p.age))
                    pension = pension + np.where(p_alive, base, base * PENSION_SURVIVOR_SHARE * anyone_alive)
            other = inputs.other_retirement_income * gen
            income = ss + pension + other + working_income
            need_gross = np.maximum(0.0, expenses - income) * gross_factor
            need_gross = np.where(anyone_alive, need_gross, 0.0)
            if strategy == 'fixed':
                if t == t_ret:
                    withdrawal_state = need_gross.copy()
                withdrawal = withdrawal_state
            elif strategy == 'percentage':
                withdrawal = np.maximum(0.0, balance) * ret_cfg['percentage_withdrawal_pct'] / 100
            elif strategy == 'guardrails':
                if t == t_ret:
                    withdrawal_state = need_gross.copy()
                    initial_rate = np.divide(withdrawal_state, balance, out=np.zeros(n), where=balance > 0)
                else:
                    withdrawal_state = withdrawal_state * (1 + pi)
                    rate = np.divide(withdrawal_state, balance, out=np.full(n, np.inf), where=balance > 0)
                    band = ret_cfg['guardrail_band_pct'] / 100
                    adj = ret_cfg['guardrail_adjust_pct'] / 100
                    withdrawal_state = np.where(rate > initial_rate * (1 + band), withdrawal_state * (1 - adj),
                                                np.where(rate < initial_rate * (1 - band), withdrawal_state * (1 + adj),
                                                         withdrawal_state))
                withdrawal = withdrawal_state
            else:  # inflation_adjusted: meet each year's actual need
                withdrawal = need_gross
            withdrawal = np.where(anyone_alive, withdrawal, 0.0)
            shortfall |= anyone_alive & (withdrawal < need_gross * 0.75)
            if t == t_ret:
                ret_price_index = float(np.median(gen))
                first = {'expenses': float(np.median(expenses)), 'income': float(np.median(income)),
                         'withdrawal': float(np.median(withdrawal))}

        lump = np.zeros(n)
        for s in inputs.shocks:
            if s.kind == 'expense' and s.year_offset == t:
                lump += s.value * gen
            elif s.kind == 'annual_expense' and s.year_offset <= t < s.year_offset + s.years:
                lump += s.value * gen
            elif s.kind == 'inflow' and s.year_offset == t:
                lump -= s.value * gen
        if stochastic:
            p_shock = ret_cfg['unexpected_expense_probability_pct'] / 100
            lump += np.where(shock_draw[:, t] < p_shock, ret_cfg['unexpected_expense_amount'] * gen, 0.0)
        else:
            lump += ret_cfg['unexpected_expense_probability_pct'] / 100 * ret_cfg['unexpected_expense_amount'] * gen

        s_w, b_w, c_w = allocation_for(inputs, age)
        for s in inputs.shocks:
            if s.kind == 'market_drop' and s.year_offset == t:
                balance = balance * (1 - s.value / 100 * s_w)
        balance = balance + contributions - withdrawal - lump
        newly_depleted = (balance <= 0) & np.isnan(depleted_at) & anyone_alive & ((t >= t_ret) | (balance < 0))
        depleted_at = np.where(newly_depleted, age, depleted_at)
        balance = np.maximum(balance, 0.0)
        penalty = sum(s.value for s in inputs.shocks if s.kind == 'return_penalty' and s.year_offset <= t < s.year_offset + s.years) / 100
        port = s_w * stock_r[:, t] + b_w * bond_r[:, t] + c_w * cash_r[:, t] - fee - penalty
        balance = balance * (1 + port)
        balances[:, t] = balance
        price_hist[:, t] = gen
        if not stochastic:
            rows.append(YearRow(inputs.year + t, age, float(start_balance[0]), float(contributions[0]),
                                float(expenses[0]), float(income[0]), float(withdrawal[0] + lump[0]),
                                float(balance[0]), float(gen[0])))
    return {'balances': balances, 'depleted_at': depleted_at, 'death_ages': death_ages, 'rows': rows,
            'first': first, 'eff_tax': eff_tax, 'shortfall': shortfall, 'years': years,
            'ret_price_index': ret_price_index, 'price_hist': price_hist}


def age_p_alive(person: Person, t: int, death_age: np.ndarray) -> np.ndarray:
    return (person.age + t) < death_age


# --------------------------------------------------------------------------- public API
def deterministic(inputs: PlanInputs, strategy: str | None = None) -> DeterministicResult:
    """Single path at expected returns and inflation (no volatility)."""
    sim = _simulate(inputs, 1, 0, stochastic=False, longevity=False, horizon_age=inputs.horizon_age, strategy=strategy)
    rows: list[YearRow] = sim['rows']
    t_ret = inputs.years_to_retirement
    a = inputs.assumptions
    scenario = a['returns']['scenarios'][inputs.scenario or a['returns']['selected_scenario']]
    corpus_at_ret = rows[t_ret].start_balance if t_ret < len(rows) else rows[-1].end_balance
    # Required corpus: present value (at retirement) of every withdrawal the plan needs,
    # discounted at the portfolio's expected return path.
    required, discount = 0.0, 1.0
    for row in rows[t_ret:]:
        s_w, b_w, c_w = allocation_for(inputs, row.age)
        r = s_w * scenario['stocks'] / 100 + b_w * scenario['bonds'] / 100 + c_w * scenario['cash'] / 100 - a['returns']['portfolio_fee_pct'] / 100
        required += row.withdrawal / discount
        discount *= 1 + r
    gap = required - corpus_at_ret
    s_w, b_w, c_w = allocation_for(inputs, inputs.primary.age)
    pre_ret_return = (s_w * scenario['stocks'] + b_w * scenario['bonds'] + c_w * scenario['cash']) - a['returns']['portfolio_fee_pct']
    months = t_ret * 12
    extra = required_monthly(0.0, gap, months, pre_ret_return) if gap > 0 and months > 0 else (gap if gap > 0 else 0.0)
    depletion = next((r.age for r in rows[t_ret:] if r.end_balance <= 0), None)
    ret_index = rows[t_ret].price_index if t_ret < len(rows) else 1.0
    real_return = pre_ret_return - a['inflation']['general']
    extra_today = (required_monthly(0.0, gap / ret_index, months, real_return) if gap > 0 and months > 0
                   else max(0.0, gap / ret_index))
    buckets = retirement_expense_buckets(inputs)
    buckets['healthcare'] = sum(healthcare_cost_today(p.age + t_ret, a) for p in inputs.people)
    return DeterministicResult(
        rows=rows, corpus_at_retirement=corpus_at_ret, corpus_required=required, gap=gap,
        additional_monthly_savings=extra, additional_monthly_savings_today=extra_today,
        first_year_expenses=sim['first']['expenses'], first_year_income=sim['first']['income'],
        first_year_withdrawal=sim['first']['withdrawal'], effective_tax_rate_pct=round(sim['eff_tax'] * 100, 1),
        ending_balance=rows[-1].end_balance, depletion_age=depletion, retirement_price_index=ret_index,
        retirement_year=inputs.year + t_ret, expected_return_pct=round(pre_ret_return, 2),
        expense_breakdown_today=buckets)


def monte_carlo(inputs: PlanInputs, runs: int | None = None, seed: int | None = None,
                strategy: str | None = None) -> MonteCarloResult:
    a = inputs.assumptions
    runs = runs or int(a['monte_carlo']['runs'])
    seed = int(a['monte_carlo']['seed'] if seed is None else seed)
    stochastic_longevity = inputs.stochastic_longevity if inputs.stochastic_longevity is not None \
        else a['retirement']['use_stochastic_longevity']
    primary = inputs.primary
    t_ret = inputs.years_to_retirement
    # Pass 1: "if you live to X" survival (no mortality), horizon age 100.
    survive_sim = _simulate(inputs, runs, seed, stochastic=True, longevity=False, horizon_age=max(100, inputs.horizon_age),
                            strategy=strategy)
    survival = {}
    for target_age in (85, 90, 95, 100):
        t = target_age - primary.age
        if t < 0 or t >= survive_sim['years']:
            continue
        survival[target_age] = round(float(np.mean(np.isnan(survive_sim['depleted_at']) | (survive_sim['depleted_at'] > target_age))) * 100, 1)
    # Pass 2: plan success over the household's (stochastic) lifetime or the plan horizon.
    horizon = MAX_AGE if stochastic_longevity else inputs.horizon_age
    sim = _simulate(inputs, runs, seed, stochastic=True, longevity=stochastic_longevity,
                    horizon_age=min(horizon, primary.age + 80), strategy=strategy)
    failed = ~np.isnan(sim['depleted_at'])
    # Success = the portfolio never runs out while anyone in the household is alive (or within
    # the plan horizon). For strategies that let spending drift (fixed, percentage, guardrails)
    # the risk of spending falling below 75% of need is reported separately.
    success = ~failed
    ages = list(range(primary.age, primary.age + survive_sim['years']))
    bal = survive_sim['balances']
    pct_keys = {'p10': 10, 'p25': 25, 'p50': 50, 'p75': 75, 'p90': 90}
    nominal = {k: [float(x) for x in np.percentile(bal, q, axis=0)] for k, q in pct_keys.items()}
    real_matrix = bal / survive_sim['price_hist']
    real = {k: [float(x) for x in np.percentile(real_matrix, q, axis=0)] for k, q in pct_keys.items()}
    depletion_ages = sim['depleted_at'][failed]
    at_ret = bal[:, max(0, t_ret - 1)] if t_ret > 0 else bal[:, 0]
    return MonteCarloResult(
        runs=runs, seed=seed, success_rate=round(float(np.mean(success)) * 100, 1), survival_by_age=survival,
        percentiles_nominal=nominal, percentiles_real=real, ages=ages,
        median_depletion_age=float(np.median(depletion_ages)) if depletion_ages.size else None,
        spending_shortfall_rate=round(float(np.mean(sim['shortfall'])) * 100, 1),
        median_balance_at_retirement=float(np.median(at_ret)),
        median_balance_at_retirement_real=float(np.median(real_matrix[:, max(0, t_ret - 1)])),
    )


def projected_retirement_age(inputs: PlanInputs, max_age: int = 75) -> int | None:
    """Earliest age at which the projected corpus covers the required corpus."""
    for age in range(max(inputs.primary.age, 40), max_age + 1):
        trial = inputs.with_changes()
        trial.people[0].retirement_age = age
        for other in trial.people[1:]:
            other.retirement_age = max(other.age, other.retirement_age + (age - inputs.primary.retirement_age))
        result = deterministic(trial)
        if result.gap <= 0:
            return age
    return None


# --------------------------------------------------------------------------- withdrawal sequencing
@dataclass
class SequencingResult:
    strategy: str
    lifetime_taxes: float
    first_year_tax: float
    ending_balances: dict[str, float]
    after_tax_ending_value: float      # traditional taxed at 22%, taxable gains at 15% on ~40%; Roth/HSA tax-free
    depletion_age: int | None
    total_rmds: float
    notes: str


def withdrawal_sequencing(inputs: PlanInputs) -> list[SequencingResult]:
    """Compare tax-efficient orders of withdrawal (deterministic, account level).

    * conventional: taxable -> traditional -> Roth (HSA for healthcare first)
    * bracket_fill: draw traditional up to the top of the 12% bracket each year, then taxable, Roth last
    * proportional: draw from every account in proportion to its balance
    RMDs are taken from traditional accounts regardless of strategy.
    """
    from .assumptions import state_tax_rate
    det = deterministic(inputs)
    a = inputs.assumptions
    tax_cfg = a['tax']
    state_rate = state_tax_rate(a, inputs.retirement_state or inputs.state)
    t_ret = inputs.years_to_retirement
    start = det.rows[t_ret] if t_ret < len(det.rows) else det.rows[-1]
    total = sum(max(0.0, v) for v in inputs.balances.values()) or 1.0
    share = {k: max(0.0, inputs.balances.get(k, 0.0)) / total for k in ('taxable', 'traditional', 'roth', 'hsa')}
    scenario = a['returns']['scenarios'][inputs.scenario or a['returns']['selected_scenario']]
    birth_year = inputs.primary.birth_year
    results = []
    for strategy in ('conventional', 'bracket_fill', 'proportional'):
        accounts = {k: start.start_balance * share[k] for k in share}
        lifetime_tax, total_rmds, first_tax, depletion = 0.0, 0.0, None, None
        for row in det.rows[t_ret:]:
            price = row.price_index
            s_w, b_w, c_w = allocation_for(inputs, row.age)
            growth = s_w * scenario['stocks'] / 100 + b_w * scenario['bonds'] / 100 + c_w * scenario['cash'] / 100
            ss_income = row.income  # includes pension/other; treat as ordinary for tax (SS handled via provisional method below)
            need = max(0.0, row.expenses - ss_income)
            rmd = rmd_amount(row.age, accounts['traditional'], birth_year)
            draws = {k: 0.0 for k in accounts}
            draws['traditional'] = min(accounts['traditional'], rmd)
            total_rmds += draws['traditional']
            remaining = need - draws['traditional']
            healthcare = sum(healthcare_cost_today(p.age + (row.age - inputs.primary.age), a) for p in inputs.people) * price
            hsa_draw = min(accounts['hsa'], healthcare, max(0.0, remaining))
            draws['hsa'] += hsa_draw
            remaining -= hsa_draw
            if strategy == 'bracket_fill' and remaining > 0:
                deduction = tax_cfg['standard_deduction'][_fk(inputs.filing_status)] * price
                twelve_top = next(u for u, r in tax_cfg['federal_brackets'][_fk(inputs.filing_status)] if r == 12) * price
                room = max(0.0, twelve_top + deduction - draws['traditional'])
                extra = min(room, remaining, accounts['traditional'] - draws['traditional'])
                draws['traditional'] += extra
                remaining -= extra
            order = {'conventional': ['taxable', 'traditional', 'roth'], 'bracket_fill': ['taxable', 'traditional', 'roth'],
                     'proportional': []}[strategy]
            if strategy == 'proportional' and remaining > 0:
                pool = sum(accounts[k] - draws[k] for k in ('taxable', 'traditional', 'roth'))
                for k in ('taxable', 'traditional', 'roth'):
                    if pool > 0:
                        take = min(accounts[k] - draws[k], remaining * (accounts[k] - draws[k]) / pool)
                        draws[k] += take
                remaining = max(0.0, need - sum(draws.values()))
            for k in order:
                if remaining <= 0:
                    break
                take = min(accounts[k] - draws[k], remaining)
                draws[k] += take
                remaining -= take
            # Taxes on this year's draws (brackets indexed: compute in today's dollars, scale back).
            ordinary = draws['traditional'] / price
            gains = draws['taxable'] * 0.4 / price
            ss_today = ss_income / price
            tax_today = compute_tax(tax_cfg, inputs.filing_status, ordinary, gains, ss_today, state_rate_pct=state_rate).total
            tax = tax_today * price
            lifetime_tax += tax
            # Pay the tax from taxable, then traditional (which creates more tax; one extra iteration).
            for k in ('taxable', 'traditional', 'roth'):
                pay = min(accounts[k] - draws[k], tax)
                draws[k] += pay
                tax -= pay
            if first_tax is None:
                first_tax = tax_today
            for k in accounts:
                accounts[k] = max(0.0, (accounts[k] - draws[k]) * (1 + growth))
            if depletion is None and remaining > 1 and sum(accounts.values()) <= 1:
                depletion = row.age
        results.append(SequencingResult(
            strategy=strategy, lifetime_taxes=lifetime_tax, first_year_tax=first_tax or 0.0,
            ending_balances=accounts,
            after_tax_ending_value=accounts['traditional'] * 0.78 + accounts['taxable'] * 0.94 + accounts['roth'] + accounts['hsa'],
            depletion_age=depletion, total_rmds=total_rmds,
            notes={'conventional': 'Simple and defers taxes, but can bunch traditional withdrawals into later, higher brackets.',
                   'bracket_fill': 'Uses low brackets every year, smoothing taxes and shrinking future RMDs.',
                   'proportional': 'Even, predictable tax bill across retirement.'}[strategy]))
    return results


def _fk(status: str) -> str:
    from .tax import filing_key
    return filing_key(status)


def social_security_options(person: Person, life_expectancy: int | None = None) -> list[dict]:
    """Lifetime benefits (today's dollars, undiscounted and 2% real discounted) by claiming age."""
    life = life_expectancy or person.life_expectancy
    options = []
    for claim in (62, 65, 67, 70):
        monthly = social_security_benefit(person.ss_monthly_at_fra, claim)
        years = max(0, life - claim)
        discounted = sum(monthly * 12 / 1.02 ** (claim - person.age + y) for y in range(years))
        options.append({'claim_age': claim, 'monthly': monthly, 'lifetime': monthly * 12 * years,
                        'lifetime_discounted': discounted})
    best = max(options, key=lambda o: o['lifetime_discounted'])
    for o in options:
        o['best'] = o is best
    return options


# --------------------------------------------------------------------------- stress tests & what-ifs
STRESS_SCENARIOS = [
    ('retire_5_early', 'Retire 5 years earlier than planned'),
    ('market_drop_20', 'Stock market falls 20% at retirement'),
    ('market_drop_30', 'Stock market falls 30% at retirement'),
    ('market_drop_40', 'Stock market falls 40% at retirement'),
    ('low_returns', 'Returns 2 points lower for the first 10 years of retirement'),
    ('high_inflation', 'Inflation 2 points higher for 10 years'),
    ('healthcare_spike', 'Healthcare costs 50% higher than expected'),
    ('job_loss', 'Loss of employment for one year (next year)'),
    ('home_repair', 'Unexpected $40,000 home repair next year'),
    ('long_term_care', 'Long-term care: $110,000/yr for 3 years from age 82'),
    ('spouse_dies', 'One spouse passes away at 75'),
    ('long_life', 'One spouse lives to 100'),
    ('ss_cut', 'Social Security benefits cut 23% from 2033'),
    ('family_commitment', 'Major family commitment: $75,000 in 3 years'),
]


def apply_stress(inputs: PlanInputs, key: str) -> PlanInputs | None:
    trial = inputs.with_changes(shocks=list(inputs.shocks))
    t_ret = inputs.years_to_retirement
    primary = trial.primary
    if key == 'retire_5_early':
        primary.retirement_age = max(primary.age, primary.retirement_age - 5)
    elif key.startswith('market_drop_'):
        trial.shocks.append(Shock('market_drop', t_ret, float(key.rsplit('_', 1)[1])))
    elif key == 'low_returns':
        trial.shocks.append(Shock('return_penalty', t_ret, 2.0, 10))
    elif key == 'high_inflation':
        trial.shocks.append(Shock('inflation_add', 0, 2.0, 10))
    elif key == 'healthcare_spike':
        ret = trial.assumptions['retirement']
        ret['healthcare_pre_medicare_per_person'] *= 1.5
        ret['healthcare_medicare_per_person'] *= 1.5
    elif key == 'job_loss':
        if t_ret == 0:
            return None
        trial.shocks.append(Shock('income_loss', 1, 0, 1))
        trial.shocks.append(Shock('expense', 1, inputs.current_expenses_annual * 0.5))
    elif key == 'home_repair':
        trial.shocks.append(Shock('expense', 1, 40000))
    elif key == 'long_term_care':
        trial.shocks.append(Shock('annual_expense', max(0, 82 - primary.age), 110000, 3))
    elif key == 'spouse_dies':
        if len(trial.people) < 2:
            return None
        trial.people[1].death_age_override = max(trial.people[1].age + 1, 75)
        trial.stochastic_longevity = False
    elif key == 'long_life':
        trial.plan_to_age = 100
        trial.stochastic_longevity = False
    elif key == 'ss_cut':
        trial.shocks.append(Shock('ss_cut', max(0, 2033 - inputs.year), 23.0))
    elif key == 'family_commitment':
        trial.shocks.append(Shock('expense', 3, 75000))
    return trial


@dataclass
class StressResult:
    key: str
    label: str
    success_rate: float
    baseline_success: float
    change: float
    gap: float
    corrective_actions: list[str]


def corrective_actions(trial: PlanInputs, target_success: float, runs: int, seed: int) -> list[str]:
    """Concrete fixes that bring success back to the target: extra savings,
    working longer, or spending less in retirement."""
    actions: list[str] = []
    base = monte_carlo(trial, runs, seed).success_rate
    if base >= target_success:
        return ['No change needed: the plan still meets your success target.']
    t_ret = trial.years_to_retirement
    if t_ret > 0:
        low, high = 0.0, 10000.0
        found = None
        for _ in range(8):
            mid = (low + high) / 2
            attempt = trial.with_changes(taxable_savings_annual=trial.taxable_savings_annual + mid * 12)
            if monte_carlo(attempt, runs, seed).success_rate >= target_success:
                found, high = mid, mid
            else:
                low = mid
        if found is not None:
            actions.append(f'Save about ${math.ceil(found / 50) * 50:,.0f} more per month (today\'s dollars) until retirement.')
    for extra_years in range(1, 6):
        attempt = trial.with_changes()
        attempt.people[0].retirement_age = trial.primary.retirement_age + extra_years
        if monte_carlo(attempt, runs, seed).success_rate >= target_success:
            actions.append(f'Work {extra_years} more year{"s" if extra_years > 1 else ""} '
                           f'(retire at {attempt.primary.retirement_age}).')
            break
    for cut in (5, 10, 15, 20, 25):
        attempt = trial.with_changes(retirement_expense_multiplier=trial.retirement_expense_multiplier * (1 - cut / 100))
        if monte_carlo(attempt, runs, seed).success_rate >= target_success:
            actions.append(f'Plan to spend {cut}% less in retirement.')
            break
    return actions or ['The gap is large: combine higher savings, a later retirement date and lower retirement spending, '
                       'and review with a financial planner.']


def stress_test(inputs: PlanInputs, keys: list[str] | None = None, runs: int = 1500) -> list[StressResult]:
    seed = int(inputs.assumptions['monte_carlo']['seed'])
    target = float(inputs.assumptions['retirement']['success_threshold_pct'])
    baseline = monte_carlo(inputs, runs, seed).success_rate
    results = []
    for key, label in STRESS_SCENARIOS:
        if keys and key not in keys:
            continue
        trial = apply_stress(inputs, key)
        if trial is None:
            continue
        mc = monte_carlo(trial, runs, seed)
        det = deterministic(trial)
        actions = corrective_actions(trial, max(target, min(baseline, 95.0)) if mc.success_rate < baseline - 2 else target,
                                     max(400, runs // 3), seed) if mc.success_rate < target or mc.success_rate < baseline - 5 \
            else ['Plan remains resilient to this scenario; no change needed.']
        results.append(StressResult(key, label, mc.success_rate, baseline, round(mc.success_rate - baseline, 1),
                                    det.gap, actions))
    return results


def summary_dict(det: DeterministicResult, mc: MonteCarloResult | None, inputs: PlanInputs) -> dict:
    return {
        'model_version': MODEL_VERSION, 'retirement_age': inputs.primary.retirement_age,
        'retirement_year': det.retirement_year, 'corpus_required': round(det.corpus_required),
        'corpus_required_today': round(det.corpus_required_today), 'projected_corpus': round(det.corpus_at_retirement),
        'projected_corpus_today': round(det.corpus_at_retirement_today), 'gap': round(det.gap),
        'additional_monthly_savings': round(det.additional_monthly_savings),
        'first_year_expenses': round(det.first_year_expenses), 'first_year_income': round(det.first_year_income),
        'first_year_withdrawal': round(det.first_year_withdrawal), 'effective_tax_rate_pct': det.effective_tax_rate_pct,
        'depletion_age': det.depletion_age, 'ending_balance': round(det.ending_balance),
        'success_rate': mc.success_rate if mc else None, 'survival_by_age': mc.survival_by_age if mc else None,
    }


__all__ = ['Person', 'PlanInputs', 'Shock', 'summary_dict', 'deterministic', 'monte_carlo', 'stress_test', 'withdrawal_sequencing',
           'projected_retirement_age', 'social_security_options', 'apply_stress', 'STRESS_SCENARIOS', 'replace']
