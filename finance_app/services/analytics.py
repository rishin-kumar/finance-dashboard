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

"""Builds engine inputs from the encrypted store and computes every metric
the dashboards, alerts, reports and AI advisor use.

One ``Analytics`` object is built per data version (cached), so the
dashboard loads instantly after the first computation.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from functools import cached_property

from ..engine import budget as budget_engine
from ..engine import cashflow, categories as cat, investments, networth, planning, risk, tax
from ..engine.assumptions import fingerprint, merged, scenario_returns, state_tax_rate
from ..engine.goals import evaluate_goal
from ..engine.models import (INVESTMENT_TYPES, LIABILITY_TYPES, LIQUID_TYPES, TAX_TREATMENT_DEFAULTS, Account, Txn)
from ..engine.retirement import Person, PlanInputs, deterministic, monte_carlo
from ..engine.transactions import detect_anomalies, detect_recurring, find_possible_duplicates
from ..storage.db import Store
from .profile import adults, age_of, dependents, normalized

_CACHE: dict[tuple[int, int, str], 'Analytics'] = {}
VALID_CLASSES = ('stocks', 'bonds', 'cash', 'real_estate', 'target_date', 'other')


def get_analytics(store: Store, today: date | None = None) -> 'Analytics':
    today = today or date.today()
    key = (id(store), store.version, today.isoformat())
    if key not in _CACHE:
        _CACHE.clear()
        _CACHE[key] = Analytics(store, today)
    return _CACHE[key]


@dataclass
class DataLabel:
    """Provenance labels shown next to numbers (spec section 5)."""
    ACTUAL = 'Actual'
    BALANCE = 'Current balance'
    ASSUMPTION = 'Assumption'
    ESTIMATE = 'Estimate'


class Analytics:
    def __init__(self, store: Store, today: date):
        self.store = store
        self.today = today
        self.current_month = today.strftime('%Y-%m')

    # ------------------------------------------------------------------ raw data
    @cached_property
    def profile(self) -> dict:
        return normalized(self.store.get_profile())

    @cached_property
    def assumptions(self) -> dict:
        return merged(self.store.get_assumptions())

    @cached_property
    def settings(self) -> dict:
        return self.store.all_settings()

    @cached_property
    def account_rows(self) -> list[dict]:
        return self.store.accounts()

    @cached_property
    def txns(self) -> list[Txn]:
        result = []
        for r in self.store.transactions():
            result.append(Txn(id=r['id'], account_id=r['account_id'], date=date.fromisoformat(r['date']),
                              description=r['description'], merchant=r['merchant'] or r['description'],
                              cents=r['cents'], category=r['category'], kind=r['kind'], status=r['status'] or 'posted',
                              account_type=r['account_type'], account_name=r['account_name'],
                              member=r['member'] or r['account_owner'], transfer_group=r['transfer_group'],
                              category_source=r['category_source'] or 'rule', review_flag=r['review_flag']))
        return result

    @cached_property
    def posted(self) -> list[Txn]:
        return [t for t in self.txns if t.status == 'posted']

    @cached_property
    def budgets(self) -> list[dict]:
        return self.store.budgets()

    @cached_property
    def accounts(self) -> list[Account]:
        """Accounts with reconstructed balance histories.

        Anchors are known balances (statement closing balances, running
        balances, manual entries, holdings values). Between anchors, the
        balance is rolled forward/backward through the transactions, giving
        month-end balances for the net-worth history.
        """
        balance_rows = defaultdict(list)
        for b in self.store.balances():
            balance_rows[b['account_id']].append(b)
        txns_by_account: dict[int, list[Txn]] = defaultdict(list)
        for t in self.posted:
            txns_by_account[t.account_id].append(t)
        result = []
        for row in self.account_rows:
            account = Account(id=row['id'], name=row['name'], type=row['type'], institution=row['institution'],
                              last4=row['last4'], owner=row['owner'] or 'Joint',
                              tax_treatment=row['tax_treatment'] or TAX_TREATMENT_DEFAULTS.get(row['type'], 'none'),
                              interest_rate=row['interest_rate'], monthly_payment=row['monthly_payment'],
                              credit_limit=row['credit_limit'], employer_match_pct=row['employer_match_pct'],
                              employer_match_limit_pct=row['employer_match_limit_pct'], closed=bool(row['closed']))
            anchors = sorted((date.fromisoformat(b['date']), b['cents'], b['source']) for b in balance_rows[row['id']])
            # Prefer manual > statement > other when several anchors share a date.
            by_date: dict[date, int] = {}
            priority = {'manual': 3, 'statement': 2, 'plaid': 2, 'holdings': 2, 'running': 1}
            best_priority: dict[date, int] = {}
            for when, cents, source in anchors:
                if priority.get(source, 0) >= best_priority.get(when, -1):
                    by_date[when], best_priority[when] = cents, priority.get(source, 0)
            account_txns = sorted(txns_by_account.get(row['id'], []), key=lambda t: t.date)
            account.balance_history = self._history(account.type, by_date, account_txns)
            result.append(account)
        return result

    def _history(self, acct_type: str, anchors: dict[date, int], txns: list[Txn]) -> list[tuple[date, int]]:
        if not anchors:
            return []
        liability = acct_type in LIABILITY_TYPES
        sign = -1 if liability else 1
        if not txns:
            return sorted(anchors.items())
        anchor_dates = sorted(anchors)
        cumulative: list[tuple[date, int]] = []
        running = 0
        for t in txns:
            running += t.cents
            cumulative.append((t.date, running))

        def flow_through(d: date) -> int:
            total = 0
            for when, value in cumulative:
                if when <= d:
                    total = value
                else:
                    break
            return total

        def balance_on(d: date) -> int:
            past = [a for a in anchor_dates if a <= d]
            anchor = past[-1] if past else anchor_dates[0]
            return anchors[anchor] + sign * (flow_through(d) - flow_through(anchor))
        start = min(txns[0].date, anchor_dates[0])
        points = {d: balance_on(d) for d in networth.month_ends(start, self.today)}
        points.update(anchors)
        return sorted(points.items())

    # ------------------------------------------------------------------ cash flow & spending
    @cached_property
    def summaries(self) -> list[cashflow.MonthSummary]:
        return cashflow.monthly_summaries(self.posted, end=self.current_month) if self.posted else []

    @cached_property
    def complete_summaries(self) -> list[cashflow.MonthSummary]:
        return cashflow.complete_months(self.summaries, self.today)

    @cached_property
    def trailing(self) -> dict:
        return cashflow.trailing_summary(self.complete_summaries or self.summaries, 12)

    @cached_property
    def recurring(self) -> list:
        return detect_recurring(self.posted, self.today)

    @cached_property
    def recurring_merchants(self) -> set[str]:
        return {r.merchant for r in self.recurring}

    @cached_property
    def anomalies(self) -> list:
        recent_cutoff = self.today - timedelta(days=90)
        recent = [t for t in self.posted if t.date >= recent_cutoff]
        return detect_anomalies(recent, self.posted)

    @cached_property
    def duplicates(self) -> list:
        recent_cutoff = self.today - timedelta(days=180)
        return find_possible_duplicates([t for t in self.posted if t.date >= recent_cutoff])

    def budget_report(self, month: str | None = None) -> budget_engine.BudgetReport:
        return budget_engine.budget_report(self.posted, self.budgets, month or self.current_month, self.today,
                                           self.recurring_merchants)

    def month_summary(self, month: str) -> cashflow.MonthSummary:
        return next((s for s in self.summaries if s.month == month), cashflow.MonthSummary(month, 0, 0, 0, 0, 0, {}))

    @cached_property
    def months_available(self) -> list[str]:
        return sorted({t.month for t in self.txns}, reverse=True) or [self.current_month]

    # ------------------------------------------------------------------ net worth
    @cached_property
    def networth_now(self) -> networth.NetWorthSnapshot:
        return networth.snapshot(self.accounts, self.today)

    @cached_property
    def networth_history(self) -> list[networth.NetWorthSnapshot]:
        return networth.history(self.accounts, self.today)

    @cached_property
    def liquid_cash_cents(self) -> int:
        return networth.liquid_cash(self.accounts, self.today)

    @cached_property
    def liquid_net_worth_cents(self) -> int:
        return networth.liquid_net_worth(self.accounts, self.today)

    def networth_on(self, on: date) -> networth.NetWorthSnapshot:
        return networth.snapshot(self.accounts, on)

    @cached_property
    def accounts_missing_balance(self) -> list[Account]:
        return [a for a in self.accounts if not a.balance_history and not a.closed]

    @cached_property
    def cards_paid_in_full(self) -> set[int]:
        """Credit cards whose payments over the last ~4 months cover what was charged
        (a transactor, not a revolver): no interest cost, not "debt" to pay down."""
        result = set()
        start = self.today - timedelta(days=120)
        for account in self.accounts:
            if account.type != 'credit_card':
                continue
            window = [t for t in self.posted if t.account_id == account.id and t.date >= start]
            payments = sum(t.cents for t in window if t.cents > 0 and t.kind == cat.TRANSFER)
            charges = -sum(t.cents for t in window if t.cents < 0 and t.date < self.today - timedelta(days=30))
            if charges > 0 and payments >= charges * 0.95:
                result.add(account.id)
        return result

    @cached_property
    def debt_plans(self) -> list[networth.PayoffPlan]:
        return networth.debt_payoff_forecast(self.accounts, self.today, paid_in_full=self.cards_paid_in_full)

    # ------------------------------------------------------------------ investments
    @cached_property
    def positions(self) -> list[investments.Position]:
        by_id = {a.id: a for a in self.accounts}
        result = []
        for h in self.store.rows('holdings'):
            account = by_id.get(h['account_id'])
            if account is None:
                continue
            asset_class, region, sector, er = investments.classify(h['symbol'] or '', h['name'] or '', h['asset_class'])
            result.append(investments.Position(
                account_id=account.id, account_type=account.type, tax_treatment=account.tax_treatment,
                symbol=h['symbol'] or '?', name=h['name'] or h['symbol'] or '',
                asset_class=h['asset_class'] if h['asset_class'] in VALID_CLASSES else asset_class,
                region=h['region'] or region, sector=h['sector'] or sector,
                value_cents=h['value_cents'] or 0, cost_basis_cents=h['cost_basis_cents'],
                expense_ratio=h['expense_ratio'] if h['expense_ratio'] is not None else er,
                quantity=h['quantity'] or 0, price=h['price'] or 0))
        # Investment accounts with a balance but no holdings detail count as unclassified.
        held_accounts = {p.account_id for p in result}
        for account in self.accounts:
            if account.type in INVESTMENT_TYPES and account.id not in held_accounts and account.current_balance > 0:
                result.append(investments.Position(account.id, account.type, account.tax_treatment, 'UNSPECIFIED',
                                                   f'{account.name} (no holdings detail)', 'unknown', 'Unknown', 'Unclassified',
                                                   account.current_balance, None, None))
        return result

    @cached_property
    def portfolio(self) -> investments.PortfolioAnalysis:
        return investments.analyze(self.positions)

    @cached_property
    def primary(self) -> dict | None:
        people = adults(self.profile)
        return people[0] if people else None

    @cached_property
    def primary_age(self) -> int:
        return (age_of(self.primary, self.today) if self.primary else None) or 40

    @cached_property
    def allocation_check(self) -> dict:
        years = max(0, (self.primary or {}).get('retirement_age', 65) - self.primary_age)
        return investments.allocation_assessment(self.portfolio, self.primary_age, self.profile['risk_tolerance'], years)

    @cached_property
    def payroll_contrib_monthly(self) -> float:
        """Estimated monthly 401(k)/IRA/HSA contributions incl. employer match (dollars),
        from the profile: these never pass through a bank account."""
        total = 0.0
        for m in adults(self.profile):
            salary = float(m.get('gross_salary') or 0)
            pct = float(m.get('contrib_pct') or 0)
            match = salary * min(pct, float(m.get('employer_match_limit_pct') or 0)) / 100 \
                * float(m.get('employer_match_pct') or 0) / 100
            total += (salary * pct / 100 + match + float(m.get('ira_annual') or 0) + float(m.get('hsa_annual') or 0)) / 12
        return total

    @cached_property
    def investment_performance(self) -> dict:
        history = []
        investment_accounts = [a for a in self.accounts if a.type in INVESTMENT_TYPES]
        dates = sorted({d for a in investment_accounts for d, _ in a.balance_history})
        for d in dates:
            history.append((d, sum(a.balance_on(d) or 0 for a in investment_accounts)))
        contributions = [(t.date, -t.cents) for t in self.posted if t.kind == cat.SAVINGS and t.cents < 0]
        # Payroll 401(k)/403(b) contributions never pass through a bank account; estimate them
        # from the profile so they are not mistaken for market growth.
        if history:
            monthly_payroll = self.payroll_contrib_monthly
            if monthly_payroll:
                for d in networth.month_ends(history[0][0], history[-1][0])[1:]:
                    contributions.append((d, round(monthly_payroll * 100)))
        perf = investments.performance(history, contributions)
        perf['includes_estimated_payroll_contributions'] = bool(history)
        perf['benchmark_return_pct'] = investments.blended_benchmark_return(
            self.portfolio.allocation, scenario_returns(self.assumptions))
        perf['dividends_interest_12m_cents'] = sum(t.cents for t in self.posted
                                                   if t.category == 'Income > Dividends and interest'
                                                   and t.date >= self.today - timedelta(days=365))
        realized = self.store.query('SELECT SUM(realized_gain_cents) AS g FROM investment_txns')
        perf['realized_gain_cents'] = (realized[0]['g'] or 0) if realized else 0
        return perf

    # ------------------------------------------------------------------ retirement
    def _balances_by_treatment(self) -> dict[str, float]:
        totals = {'taxable': 0.0, 'traditional': 0.0, 'roth': 0.0, 'hsa': 0.0}
        for account in self.accounts:
            if account.type in INVESTMENT_TYPES and account.type != '529':
                treatment = account.tax_treatment if account.tax_treatment in totals else 'taxable'
                totals[treatment] += account.current_balance / 100
        return totals

    def _spend_in_groups(self, groups: tuple[str, ...]) -> float:
        months = (self.complete_summaries or self.summaries)[-12:]
        if not months:
            return 0.0
        window = {s.month for s in months}
        total = sum(t.spend_cents for t in self.posted if t.month in window and cat.group_of(t.category) in groups)
        return total / 100 / len(months) * 12

    @cached_property
    def mortgage(self) -> Account | None:
        return next((a for a in self.accounts if a.type == 'mortgage' and not a.closed and a.current_balance > 0), None)

    def plan_inputs(self, scenario: str | None = None) -> PlanInputs | None:
        people_rows = adults(self.profile)
        if not people_rows:
            return None
        people = []
        for m in people_rows:
            age = age_of(m, self.today) or 40
            people.append(Person(
                name=m['name'] or m['relationship'].title(), age=age, birth_year=self.today.year - age,
                retirement_age=int(m.get('retirement_age') or 65), life_expectancy=int(m.get('life_expectancy') or 92),
                gross_salary=float(m.get('gross_salary') or 0) + float(m.get('annual_bonus') or 0),
                salary_growth_pct=float(m.get('salary_growth_pct') or self.assumptions['income']['salary_growth_pct']),
                ss_monthly_at_fra=float(m.get('ss_monthly_at_fra') or 0), ss_claim_age=int(m.get('ss_claim_age') or 67),
                pension_annual=float(m.get('pension_annual') or 0), pension_start_age=m.get('pension_start_age'),
                pension_cola=bool(m.get('pension_cola')), contrib_pct=float(m.get('contrib_pct') or 0),
                roth_share_pct=float(m.get('roth_share_pct') or 0),
                employer_match_pct=float(m.get('employer_match_pct') or 0),
                employer_match_limit_pct=float(m.get('employer_match_limit_pct') or 0),
                ira_annual=float(m.get('ira_annual') or 0), hsa_annual=float(m.get('hsa_annual') or 0)))
        expenses = self.profile.get('retirement_expenses_override')
        annual_expenses = self.trailing['annualized_expense_cents'] / 100 if self.trailing['months'] else 0.0
        mortgage = self.mortgage
        mortgage_payment = (mortgage.monthly_payment or 0) * 12 if mortgage else 0.0
        payoff_year = None
        if mortgage and mortgage.monthly_payment:
            plan = networth.amortize(mortgage.current_balance / 100, mortgage.interest_rate or 6.0,
                                     mortgage.monthly_payment, self.today)
            payoff_year = plan.payoff_date.year if plan.payoff_date else None
        savings_override = self.profile.get('annual_taxable_savings_override')
        if savings_override is not None:
            taxable_savings = float(savings_override)
        else:
            recent = [t for t in self.posted if t.kind == cat.SAVINGS and t.cents < 0
                      and t.date >= self.today - timedelta(days=365)]
            taxable_savings = sum(-t.cents for t in recent if t.category == cat.INVESTMENT_CONTRIB) / 100
            if not any(p.ira_annual for p in people):
                taxable_savings += sum(-t.cents for t in recent if t.category == cat.RETIREMENT_CONTRIB) / 100
        return PlanInputs(
            year=self.today.year, people=people, filing_status=self.profile['filing_status'],
            state=self.profile.get('state') or None, retirement_state=self.profile.get('retirement_state') or None,
            balances=self._balances_by_treatment(), taxable_savings_annual=taxable_savings,
            current_expenses_annual=float(expenses) if expenses else annual_expenses,
            housing_expenses_annual=self._spend_in_groups(('Housing',)),
            healthcare_expenses_annual=self._spend_in_groups(('Healthcare',)),
            mortgage_payment_annual=mortgage_payment, mortgage_payoff_year=payoff_year, assumptions=self.assumptions,
            retirement_expense_pct=float(self.profile.get('retirement_expense_pct') or 80),
            extra_retirement_travel=float(self.profile.get('extra_retirement_travel') or 0),
            other_retirement_income=float(self.profile.get('other_retirement_income') or 0),
            stock_pct=self.portfolio.allocation.get('stocks', 60.0) or 60.0,
            glide_path=bool(self.profile.get('glide_path', True)), risk_tolerance=self.profile['risk_tolerance'],
            scenario=scenario)

    @cached_property
    def retirement(self):
        inputs = self.plan_inputs()
        return deterministic(inputs) if inputs else None

    def retirement_scenarios(self) -> dict[str, object]:
        result = {}
        for name in ('conservative', 'moderate', 'optimistic'):
            inputs = self.plan_inputs(name)
            if inputs:
                result[name] = deterministic(inputs)
        return result

    @cached_property
    def monte_carlo(self):
        """Full Monte Carlo (cached per data version); logs model version, seed, input hash."""
        inputs = self.plan_inputs()
        if not inputs:
            return None
        runs = int(self.settings.get('monte_carlo_runs') or self.assumptions['monte_carlo']['runs'])
        result = monte_carlo(inputs, runs)
        try:
            self.store.log_forecast('retirement_monte_carlo', result.model_version, result.seed,
                                    fingerprint({'inputs': repr(inputs.people), 'balances': inputs.balances,
                                                 'expenses': inputs.current_expenses_annual,
                                                 'assumptions': self.assumptions}),
                                    {'success_rate': result.success_rate, 'survival': result.survival_by_age,
                                     'runs': runs})
        except Exception:  # logging must never block the dashboard
            pass
        return result

    # ------------------------------------------------------------------ risk, goals, tax
    @cached_property
    def emergency(self) -> risk.EmergencyFundStatus:
        essential = self.trailing['monthly_essential_cents'] or round(self.trailing['annualized_expense_cents'] / 12 * 0.6)
        people = adults(self.profile)
        earners = sum(1 for m in people if (m.get('gross_salary') or 0) > 0)
        months, why = risk.recommended_emergency_months(
            earners=earners, dependents=len(dependents(self.profile)),
            income_variability=self.profile.get('income_variability', 'stable'),
            homeowner=any(a.type == 'real_estate' for a in self.accounts),
            override=int(self.settings.get('emergency_fund_months') or 0),
            base=int(self.assumptions['emergency_fund']['base_months']))
        return risk.emergency_fund(essential, self.liquid_cash_cents, months, why)

    @cached_property
    def goals(self) -> list:
        return sorted((evaluate_goal(g, self.today) for g in self.store.rows('goals')), key=lambda g: (g.priority, g.name))

    @cached_property
    def insurance_gaps(self) -> list[risk.InsuranceGap]:
        members = []
        for m in self.profile['members']:
            members.append({**m, 'age': age_of(m, self.today)})
        kids = [m for m in dependents(self.profile)]
        youngest = min((age_of(k, self.today) or 10 for k in kids), default=None)
        snap = self.networth_now
        return risk.insurance_gaps(
            self.store.rows('insurance'), members=members,
            annual_income=sum(float(m.get('gross_salary') or 0) for m in adults(self.profile)),
            total_debt=snap.total_liabilities / 100, net_worth=snap.net_worth / 100,
            owns_home=any(a.type == 'real_estate' for a in self.accounts),
            owns_vehicle=any(a.type == 'vehicle' for a in self.accounts) or
            any(t.category.startswith('Transportation > Car payments') for t in self.posted[-500:]),
            dependents=len(kids), years_to_support=(18 - youngest) if youngest is not None and youngest < 18 else 0,
            education_need=sum(max(0, 18 - (age_of(k, self.today) or 18)) > 0 for k in kids) * 100000.0,
            liquid_assets=self.liquid_net_worth_cents / 100, today=self.today)

    @cached_property
    def estate_reminders(self) -> list[risk.EstateReminder]:
        return risk.estate_reminders(
            self.store.rows('estate_items', 'item'), self.today, net_worth=self.networth_now.net_worth / 100,
            state=self.profile.get('state'), exemption=self.assumptions['tax']['estate_exemption_per_person'] *
            (2 if self.profile['filing_status'] == 'married_joint' else 1),
            estate_tax_states=self.assumptions['tax']['states_with_estate_tax'], has_children=bool(dependents(self.profile)))

    @cached_property
    def tax_summary(self) -> dict:
        people = adults(self.profile)
        tax_cfg = self.assumptions['tax']
        status = self.profile['filing_status']
        wages = [float(m.get('gross_salary') or 0) + float(m.get('annual_bonus') or 0) for m in people]
        pretax = sum(w * float(m.get('contrib_pct') or 0) / 100 * (1 - float(m.get('roth_share_pct') or 0) / 100)
                     + float(m.get('hsa_annual') or 0) for w, m in zip(wages, people))
        roth = sum(w * float(m.get('contrib_pct') or 0) / 100 * float(m.get('roth_share_pct') or 0) / 100
                   for w, m in zip(wages, people))
        investment_income = self.investment_performance.get('dividends_interest_12m_cents', 0) / 100
        state_rate = state_tax_rate(self.assumptions, self.profile.get('state'))
        result = tax.compute_tax(tax_cfg, status, sum(wages) + investment_income, 0.0, 0.0, pretax, 0.0, state_rate)
        fica = sum(tax.compute_tax(tax_cfg, status, 0, wages_for_fica=w).fica for w in wages)
        missed = 0.0
        for w, m in zip(wages, people):
            missed += investments.employer_match_analysis(w, float(m.get('contrib_pct') or 0),
                                                          float(m.get('employer_match_pct') or 0),
                                                          float(m.get('employer_match_limit_pct') or 0))['missed']
        balances = self._balances_by_treatment()
        ret = self.retirement
        retirement_marginal = 12.0 + state_tax_rate(self.assumptions, self.profile.get('retirement_state') or self.profile.get('state'))
        if ret and ret.effective_tax_rate_pct > 10:
            retirement_marginal = 22.0
        opportunities = tax.find_opportunities(
            tax_cfg=tax_cfg, status=status, ages=[age_of(m, self.today) or 40 for m in people],
            gross_income=sum(wages), pretax_contrib=pretax, roth_contrib=roth, employer_match_missed=missed,
            has_hdhp=any(m.get('has_hdhp') for m in people), hsa_contrib=sum(float(m.get('hsa_annual') or 0) for m in people),
            has_children=bool(dependents(self.profile)), has_529=any(a.type == '529' for a in self.accounts),
            unrealized_losses=self.portfolio.unrealized_losses_taxable, traditional_balance=balances['traditional'],
            years_to_retirement=max(0, int((self.primary or {}).get('retirement_age') or 65) - self.primary_age),
            state_rate_pct=state_rate, retirement_marginal_estimate=retirement_marginal)
        return {'result': result, 'fica': fica, 'pretax': pretax, 'roth': roth, 'wages': sum(wages),
                'employer_match_missed': missed, 'opportunities': opportunities, 'state_rate': state_rate,
                'after_tax_income': sum(wages) + investment_income - result.total - fica - pretax}

    # ------------------------------------------------------------------ score & extras
    def budget_adherence(self) -> float | None:
        within, total = 0, 0
        for month in [budget_engine.shift_month(self.current_month, -i) for i in range(1, 4)]:
            report = budget_engine.budget_report(self.posted, self.budgets, month, self.today, self.recurring_merchants)
            for row in report.rows:
                if row.budget_cents is not None:
                    total += 1
                    within += row.actual_cents <= row.budget_cents
        return round(within / total * 100, 1) if total else None

    def health(self, include_monte_carlo: bool = True) -> tuple[float, dict]:
        snap = self.networth_now
        year_ago = self.networth_on(self.today - timedelta(days=365))
        nw_growth = None
        if year_ago.total_assets and year_ago.net_worth:
            nw_growth = (snap.net_worth - year_ago.net_worth) / abs(year_ago.net_worth) * 100
        debt_payments = sum((a.monthly_payment or 0) * 12 for a in self.accounts
                            if a.type in LIABILITY_TYPES and a.current_balance > 0)
        if not debt_payments:
            debt_payments = sum(-t.cents for t in self.posted if t.date >= self.today - timedelta(days=365) and
                                t.category in ('Financial Commitments > Loan payments', 'Transportation > Car payments',
                                               'Housing > Mortgage or rent')) / 100
        gross = sum(float(m.get('gross_salary') or 0) + float(m.get('annual_bonus') or 0) for m in adults(self.profile)) \
            or self.trailing['annualized_income_cents'] / 100
        div_score = None
        if self.portfolio.total_cents:
            div_score = 100 - 15 * len(self.portfolio.concentration) - max(0, abs(self.allocation_check['drift_pct']) - 5) * 2
        gaps = self.insurance_gaps
        mc = self.monte_carlo if include_monte_carlo else None
        metrics = {
            'savings_rate': self.trailing['savings_rate'],
            'emergency_months_ratio': min(1.0, self.emergency.current_cents / self.emergency.target_cents)
            if self.emergency.target_cents else None,
            'debt_to_income': debt_payments / gross * 100 if gross else None,
            'net_worth_growth_pct': nw_growth, 'diversification': div_score,
            'retirement_success': mc.success_rate if mc else None,
            'budget_adherence': self.budget_adherence(),
            'insurance_score': 100 - 30 * sum(g.severity == 'critical' for g in gaps) - 10 * sum(g.severity == 'warning' for g in gaps),
        }
        return planning.health_score(metrics)

    @cached_property
    def lifestyle(self) -> dict:
        s = self.complete_summaries
        window = 12 if len(s) >= 24 else 6 if len(s) >= 12 else 0
        if not window:
            return {'detected': False, 'ratio': None, 'message': 'Needs at least 12 months of history.'}
        recent, before = s[-window:], s[-2 * window:-window]
        recent_months, before_months = {m.month for m in recent}, {m.month for m in before}
        disc_now = sum(t.spend_cents for t in self.posted if t.month in recent_months and t.category in cat.DISCRETIONARY_CATEGORIES)
        disc_before = sum(t.spend_cents for t in self.posted if t.month in before_months and t.category in cat.DISCRETIONARY_CATEGORIES)
        inc_now, inc_before = sum(m.income_cents for m in recent), sum(m.income_cents for m in before)
        sr = lambda ms: (sum(m.net_cents for m in ms) / sum(m.income_cents for m in ms) * 100) if sum(m.income_cents for m in ms) else None
        years = max(0, int((self.primary or {}).get('retirement_age') or 65) - self.primary_age)
        result = planning.lifestyle_inflation((inc_now - inc_before) * 12 // window, (disc_now - disc_before) * 12 // window,
                                              sr(recent), sr(before), years)
        result['window_months'] = window
        return result

    @cached_property
    def financial_independence(self) -> dict:
        balances = self._balances_by_treatment()
        invested = sum(balances.values())
        annual = self.trailing['annualized_expense_cents'] / 100
        savings = self.trailing['net_cents'] / 100 / max(1, self.trailing['months']) * 12
        ret = self.retirement
        scenario = scenario_returns(self.assumptions)
        real = scenario['stocks'] * 0.7 + scenario['bonds'] * 0.3 - self.assumptions['inflation']['general'] \
            - self.assumptions['returns']['portfolio_fee_pct']
        return planning.financial_independence(
            annual, invested, max(0.0, savings), self.assumptions['retirement']['safe_withdrawal_rate_pct'], real,
            ret.effective_tax_rate_pct if ret else 10.0, self.primary_age)

    @cached_property
    def benchmarks(self) -> list[dict]:
        balances = self._balances_by_treatment()
        salary = sum(float(m.get('gross_salary') or 0) for m in adults(self.profile))
        return planning.benchmark(self.primary_age, self.networth_now.net_worth / 100, salary,
                                  balances['traditional'] + balances['roth'] + balances['hsa'],
                                  self.trailing['savings_rate'], self.assumptions['benchmarks'])

    def spend_by_category(self, start: date, end: date) -> dict[str, int]:
        totals: dict[str, int] = defaultdict(int)
        for t in self.posted:
            if start <= t.date <= end and t.kind in (cat.EXPENSE, cat.REFUND):
                totals[t.category] += t.spend_cents
        return dict(totals)

    def search(self, text: str = '', category: str | None = None, account_id: int | None = None,
               start: date | None = None, end: date | None = None, limit: int = 2000) -> list[Txn]:
        needle = text.upper().strip()
        result = []
        for t in reversed(self.txns):
            if needle and needle not in t.description.upper() and needle not in t.merchant.upper() \
                    and needle not in t.category.upper():
                continue
            if category and not t.category.startswith(category):
                continue
            if account_id and t.account_id != account_id:
                continue
            if start and t.date < start or end and t.date > end:
                continue
            result.append(t)
            if len(result) >= limit:
                break
        return result

    def median_monthly(self, category: str) -> float:
        values = [s for s in budget_engine.spend_by_month_category(self.posted).values()]
        return statistics.median([v.get(category, 0) for v in values]) if values else 0.0
