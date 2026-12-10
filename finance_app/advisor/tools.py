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

"""Deterministic advisor tools.

Every number the advisor (local or Claude) reports comes from these functions,
which call the tested calculation engines. Results are plain JSON-able dicts in
dollars (not cents) and always carry the assumptions that produced them.
No account numbers or institution identifiers are included.
"""
from __future__ import annotations

from datetime import date, timedelta

from ..engine import budget as budget_engine
from ..engine import categories as cat
from ..engine import retirement
from ..engine.assumptions import scenario_returns
from ..engine.networth import months_to_target, required_monthly
from ..engine.planning import WHAT_IF_TYPES, what_if
from ..services.analytics import Analytics
from ..services.profile import adults


def _d(cents: int | float | None) -> float | None:
    return None if cents is None else round(cents / 100, 2)


def safe_name(name: str | None) -> str:
    """Account names without account-number fragments (never sent to an AI service)."""
    import re
    return re.sub(r'\s*(?:••|x{2,}|\*{2,}|#)\s*\d{2,}|\b\d{4,}\b', '', name or '', flags=re.I).strip() or 'Account'


def _short(category: str) -> str:
    return category.split(' > ')[-1]


def _return_assumption(a: Analytics) -> dict:
    s = scenario_returns(a.assumptions)
    return {'stocks_pct': s['stocks'], 'bonds_pct': s['bonds'], 'cash_pct': s['cash'],
            'inflation_pct': a.assumptions['inflation']['general'],
            'scenario': a.assumptions['returns']['selected_scenario']}


class AdvisorTools:
    """Callable tool set bound to one Analytics snapshot."""

    def __init__(self, analytics: Analytics):
        self.a = analytics

    # ------------------------------------------------------------------ registry
    def specs(self) -> list[dict]:
        """Tool definitions for the Claude Messages API."""
        def spec(name, description, properties=None, required=None):
            return {'name': name, 'description': description,
                    'input_schema': {'type': 'object', 'properties': properties or {}, 'required': required or [],
                                     'additionalProperties': False}}
        month = {'type': 'string', 'description': 'Month as YYYY-MM. Omit for the current month.'}
        return [
            spec('financial_overview', 'Snapshot of the household: net worth, cash, debts, trailing-12-month income, '
                 'expenses, savings and savings rate, emergency fund, health score. Start here for broad questions.'),
            spec('budget_report', 'Budget vs. actual for one month by category, with variance ($ and %), previous month, '
                 'same month last year, 12-month average, trend, month-end forecast and explanation of increases.',
                 {'month': month}),
            spec('spending_by_category', 'Total spending per category between two dates (inclusive). Spending excludes '
                 'transfers, card payments and savings contributions.',
                 {'start': {'type': 'string', 'description': 'YYYY-MM-DD'}, 'end': {'type': 'string', 'description': 'YYYY-MM-DD'},
                  'category_contains': {'type': 'string', 'description': 'Optional case-insensitive filter, e.g. "restaurant".'}},
                 ['start', 'end']),
            spec('category_changes', 'Categories whose spending changed most vs. the prior month and vs. the 12-month '
                 'average, for a given month.', {'month': month}),
            spec('cash_flow_history', 'Monthly income, expenses, net cash flow and savings rate for recent months.',
                 {'months': {'type': 'integer', 'description': 'How many recent months (default 12).'}}),
            spec('retirement_plan', 'Retirement projection: required corpus, projected corpus, gap, extra monthly savings '
                 'needed, Monte Carlo success and survival to 85/90/95/100. Optionally test a different retirement age.',
                 {'retirement_age': {'type': 'integer', 'description': 'Optional retirement age for the primary person.'},
                  'scenario': {'type': 'string', 'enum': ['conservative', 'moderate', 'optimistic']}}),
            spec('stress_test', 'Retirement stress tests with corrective actions. Keys: ' +
                 ', '.join(k for k, _ in retirement.STRESS_SCENARIOS),
                 {'keys': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Scenario keys; omit for all.'}}),
            spec('what_if', 'Simulate a decision against the full plan (cash flow, 10-year net worth, retirement '
                 'success). kind: ' + ', '.join(f'{k} ({v})' for k, v in WHAT_IF_TYPES.items()) +
                 '. params by kind: buy_car {price, down_payment, loan_rate, loan_years}; invest_more {monthly}; '
                 'pay_mortgage_early {extra_monthly}; retire_at {age}; expenses_change {pct}; relocate_retirement '
                 '{expense_reduction_pct, state}; inheritance {amount, years_from_now}; spouse_stops_working '
                 '{person_index}; one_time_purchase {amount}.',
                 {'kind': {'type': 'string', 'enum': list(WHAT_IF_TYPES)}, 'params': {'type': 'object'}}, ['kind']),
            spec('savings_target', 'Monthly investment needed to reach a target portfolio value by an age or date, '
                 'and when the target is reached at the current savings pace.',
                 {'target': {'type': 'number', 'description': 'Target value in dollars.'},
                  'by_age': {'type': 'integer'}, 'include_retirement_accounts': {'type': 'boolean'}}, ['target']),
            spec('investments', 'Portfolio value, allocation (stocks/bonds/cash), target allocation and drift, '
                 'concentration, overlapping funds, fees, performance vs. benchmark.'),
            spec('emergency_preparedness', 'Emergency fund status and how long liquid savings cover essential expenses, '
                 'plus a job-loss stress test.'),
            spec('debts', 'Debts with balance, rate, payment and payoff forecast.'),
            spec('goals', 'Financial goals with probability of success and required monthly contributions.'),
            spec('tax_opportunities', 'Estimated federal/state tax and tax-optimization opportunities '
                 '(401k, Roth vs. Traditional, backdoor Roth, HSA, 529, tax-loss harvesting).'),
            spec('protection', 'Insurance gaps and estate-planning reminders.'),
            spec('subscriptions_and_recurring', 'Recurring charges and subscriptions with annual cost and price changes.'),
            spec('action_plan', 'Prioritized action plan with estimated impact.'),
            spec('withdrawal_strategies', 'Compare retirement withdrawal sequencing (lifetime taxes) and Social '
                 'Security claiming ages.'),
        ]

    def call(self, name: str, args: dict | None = None) -> dict:
        args = args or {}
        fn = getattr(self, f'tool_{name}', None)
        if fn is None:
            raise ValueError(f'Unknown tool: {name}')
        return fn(**args)

    # ------------------------------------------------------------------ tools
    def tool_financial_overview(self) -> dict:
        a = self.a
        nw = a.networth_now
        t = a.trailing
        ef = a.emergency
        score, _ = a.health(include_monte_carlo=False)
        return {
            'as_of': a.today.isoformat(),
            'net_worth': _d(nw.net_worth), 'total_assets': _d(nw.total_assets), 'total_liabilities': _d(nw.total_liabilities),
            'assets_by_bucket': {k: _d(v) for k, v in nw.buckets.items()},
            'liabilities_by_type': {k: _d(v) for k, v in nw.liabilities.items()},
            'liquid_cash': _d(a.liquid_cash_cents),
            'trailing_months': t['months'], 'annual_income': _d(t['annualized_income_cents']),
            'annual_spending': _d(t['annualized_expense_cents']), 'annual_net_cash_flow': _d(t['annualized_income_cents'] - t['annualized_expense_cents']),
            'savings_rate_pct': t['savings_rate'],
            'monthly_essential_spending': _d(t['monthly_essential_cents']),
            'emergency_fund_months_covered': ef.months_covered, 'emergency_fund_recommended_months': ef.recommended_months,
            'health_score_excluding_retirement_simulation': score,
            'labels': {'net_worth': 'current balance (latest statement/manual values)',
                       'income_spending': f'actual, last {t["months"]} complete months, annualized'},
            'notes': ['Income is take-home deposits seen in bank accounts; payroll deductions (401k, taxes) are not included.',
                      'Savings rate = (income - spending) / income from actual transactions.'],
        }

    def tool_budget_report(self, month: str | None = None) -> dict:
        a = self.a
        month = month or a.current_month
        r = a.budget_report(month)
        total_var, total_pct = r.total_variance
        rows = []
        for row in sorted(r.rows, key=lambda x: -(x.variance_cents or 0)):
            rows.append({'category': row.category, 'budget': _d(row.budget_cents), 'actual': _d(row.actual_cents),
                         'variance': _d(row.variance_cents), 'variance_pct': row.variance_pct,
                         'previous_month': _d(row.previous_month_cents), 'same_month_last_year': _d(row.same_month_last_year_cents),
                         'avg_12_months': _d(row.avg_12m_cents), 'trend': row.trend,
                         'forecast_month_end': _d(row.forecast_cents) if r.is_current_month else None,
                         'status': row.status, 'explanation': row.explanation or None, 'increase_type': row.increase_type})
        return {'month': month, 'is_current_month': r.is_current_month, 'total_budget': _d(r.total_budget_cents),
                'actual_in_budgeted_categories': _d(r.budgeted_actual_cents), 'total_spending_all_categories': _d(r.total_actual_cents),
                'total_variance': _d(total_var), 'total_variance_pct': total_pct,
                'forecast_month_end_budgeted': _d(r.budgeted_forecast_cents) if r.is_current_month else None,
                'categories': rows,
                'notes': ['Variance = actual - budget; positive means over budget.',
                          'Month-end forecast blends the current pace with the 12-month average (estimate).']}

    def tool_spending_by_category(self, start: str, end: str, category_contains: str | None = None) -> dict:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
        totals = self.a.spend_by_category(s, e)
        if category_contains:
            needle = category_contains.lower()
            totals = {k: v for k, v in totals.items() if needle in k.lower()}
        ordered = sorted(totals.items(), key=lambda kv: -kv[1])
        return {'start': start, 'end': end, 'total': _d(sum(totals.values())),
                'by_category': [{'category': k, 'amount': _d(v)} for k, v in ordered],
                'label': 'actual (net of refunds)'}

    def tool_category_changes(self, month: str | None = None) -> dict:
        r = self.a.budget_report(month or self.a.current_month)
        changes = []
        for row in r.rows:
            vs_prev = row.actual_cents - row.previous_month_cents
            vs_avg = row.actual_cents - (row.avg_12m_cents or 0) if row.avg_12m_cents is not None else None
            changes.append({'category': row.category, 'actual': _d(row.actual_cents), 'change_vs_previous_month': _d(vs_prev),
                            'change_vs_12m_average': _d(vs_avg), 'explanation': row.explanation or None,
                            'increase_type': row.increase_type})
        changes.sort(key=lambda c: -(c['change_vs_previous_month'] or 0))
        return {'month': r.month, 'is_partial_month': r.is_current_month, 'largest_increases': changes[:6],
                'largest_decreases': sorted(changes, key=lambda c: c['change_vs_previous_month'] or 0)[:3]}

    def tool_cash_flow_history(self, months: int = 12) -> dict:
        rows = self.a.complete_summaries[-int(months):]
        return {'months': [{'month': m.month, 'income': _d(m.income_cents), 'spending': _d(m.expense_cents),
                            'net': _d(m.net_cents), 'savings_rate_pct': m.savings_rate,
                            'savings_and_investment_transfers': _d(m.savings_contrib_cents)} for m in rows],
                'total_income': _d(sum(m.income_cents for m in rows)), 'total_spending': _d(sum(m.expense_cents for m in rows)),
                'total_saved': _d(sum(m.net_cents for m in rows)), 'label': 'actual'}

    def _plan_payload(self, inputs, det, mc) -> dict:
        out = retirement.summary_dict(det, mc, inputs)
        out['corpus_required_today_dollars'] = out.pop('corpus_required_today')
        out['projected_corpus_today_dollars'] = out.pop('projected_corpus_today')
        out['additional_monthly_savings_today_dollars'] = round(det.additional_monthly_savings_today)
        out['expected_portfolio_return_pct'] = det.expected_return_pct
        out['people'] = [{'name': p.name, 'age': p.age, 'retirement_age': p.retirement_age,
                          'social_security_claim_age': p.ss_claim_age} for p in inputs.people]
        out['assumptions'] = {**_return_assumption(self.a), 'scenario': inputs.scenario or 'selected',
                              'retirement_spending_pct_of_today': inputs.retirement_expense_pct,
                              'plan_to_age': inputs.plan_to_age or self.a.assumptions['retirement']['plan_to_age'],
                              'withdrawal_strategy': self.a.assumptions['retirement']['withdrawal_strategy'],
                              'monte_carlo_runs': mc.runs if mc else None, 'seed': mc.seed if mc else None}
        out['labels'] = {'gap': 'required - projected; negative means a surplus',
                         'dollars': 'nominal unless marked today_dollars', 'all_figures': 'estimate, not guaranteed'}
        return out

    def tool_retirement_plan(self, retirement_age: int | None = None, scenario: str | None = None) -> dict:
        a = self.a
        inputs = a.plan_inputs(scenario)
        if inputs is None:
            return {'error': 'Retirement planning needs a household profile with a date of birth (Settings > Profile).'}
        if retirement_age:
            trial = inputs.with_changes()
            shift = int(retirement_age) - trial.primary.retirement_age
            trial.primary.retirement_age = int(retirement_age)
            for other in trial.people[1:]:
                other.retirement_age = max(other.age, other.retirement_age + shift)
            inputs = trial
        det = retirement.deterministic(inputs)
        mc = a.monte_carlo if (not retirement_age and not scenario) else retirement.monte_carlo(inputs, 2000)
        out = self._plan_payload(inputs, det, mc)
        out['success_threshold_pct'] = a.assumptions['retirement']['success_threshold_pct']
        out['earliest_feasible_retirement_age'] = retirement.projected_retirement_age(inputs)
        return out

    def tool_stress_test(self, keys: list[str] | None = None) -> dict:
        inputs = self.a.plan_inputs()
        if inputs is None:
            return {'error': 'Needs a household profile with dates of birth.'}
        results = retirement.stress_test(inputs, keys or None, runs=1000)
        return {'baseline_success_pct': results[0].baseline_success if results else None,
                'scenarios': [{'key': r.key, 'scenario': r.label, 'success_pct': r.success_rate, 'change_pts': r.change,
                               'retirement_gap': round(r.gap), 'corrective_actions': r.corrective_actions} for r in results],
                'assumptions': _return_assumption(self.a), 'label': 'estimate (Monte Carlo, 1,000 runs per scenario)'}

    def tool_what_if(self, kind: str, params: dict | None = None) -> dict:
        a = self.a
        inputs = a.plan_inputs()
        if inputs is None:
            return {'error': 'Needs a household profile with dates of birth.'}
        mortgage = a.mortgage
        r = what_if(inputs, kind, params or {}, runs=1500,
                    mortgage_balance=(mortgage.current_balance / 100) if mortgage else 0.0,
                    mortgage_rate=(mortgage.interest_rate or 0.0) if mortgage else 0.0)
        return {'scenario': r.title, 'params': params or {}, 'monthly_cash_flow_change': r.monthly_cashflow_change,
                'current_monthly_net_cash_flow': _d(a.trailing['net_cents'] / max(1, a.trailing['months'])),
                'net_worth_change_10y_today_dollars': r.net_worth_change_10y,
                'portfolio_at_retirement_change': r.portfolio_at_retirement_change,
                'retirement_success_before_pct': r.retirement_success_before,
                'retirement_success_after_pct': r.retirement_success_after,
                'retirement_gap_before': r.retirement_gap_before, 'retirement_gap_after': r.retirement_gap_after,
                'details': r.details, 'verdict': r.verdict, 'assumptions': _return_assumption(a),
                'label': 'estimate (deterministic + 1,500-run Monte Carlo)'}

    def tool_savings_target(self, target: float, by_age: int | None = None, include_retirement_accounts: bool = True) -> dict:
        a = self.a
        balances = a._balances_by_treatment()
        current = sum(balances.values()) if include_retirement_accounts else balances.get('taxable', 0.0)
        s = scenario_returns(a.assumptions)
        stock = a.allocation_check.get('actual_stocks_pct') or 70
        nominal = s['stocks'] * stock / 100 + s['bonds'] * (100 - stock) / 100 - a.assumptions['returns']['portfolio_fee_pct']
        monthly_now = max(0.0, a.trailing['net_cents'] / 100 / max(1, a.trailing['months']))
        payroll = sum(float(m.get('gross_salary') or 0) * float(m.get('contrib_pct') or 0) / 100 for m in adults(a.profile)) / 12
        pace = monthly_now + (payroll if include_retirement_accounts else 0)
        out = {'target': target, 'current_invested': round(current), 'expected_return_pct': round(nominal, 2),
               'current_monthly_saving_pace': round(pace),
               'assumptions': {**_return_assumption(a), 'stock_share_pct': stock,
                               'pace_basis': 'net cash flow (last 12 months) + workplace plan contributions from the profile'}}
        months_at_pace = months_to_target(current, pace, nominal, target)
        out['months_to_target_at_current_pace'] = months_at_pace
        out['age_reached_at_current_pace'] = round(a.primary_age + months_at_pace / 12, 1) if months_at_pace else None
        if by_age:
            months = max(1, (int(by_age) - a.primary_age) * 12)
            out['by_age'] = by_age
            out['required_monthly'] = round(required_monthly(current, target, months, nominal))
            out['required_monthly_conservative'] = round(required_monthly(current, target, months, nominal - 1.5))
        else:
            for years in (10, 15, 20, 25):
                out[f'required_monthly_for_{years}_years'] = round(required_monthly(current, target, years * 12, nominal))
        out['target_in_today_dollars_note'] = ('The target is nominal; at the assumed inflation rate, '
                                               f'${target:,.0f} in 20 years buys about '
                                               f'${target / (1 + a.assumptions["inflation"]["general"] / 100) ** 20:,.0f} today.')
        out['label'] = 'estimate (fixed expected return; markets vary)'
        return out

    def tool_investments(self) -> dict:
        a = self.a
        p = a.portfolio
        perf = a.investment_performance
        return {'total_value': _d(p.total_cents), 'classified_value': _d(p.total_cents - p.unclassified_cents),
                'unrealized_gain': _d(p.unrealized_gain_cents),
                'allocation_pct': p.allocation, 'unclassified_value': _d(p.unclassified_cents),
                'target_and_drift': a.allocation_check,
                'by_account_type': {k: _d(v) for k, v in p.by_account_type.items()},
                'by_region': {k: _d(v) for k, v in p.by_region.items()},
                'concentrated_positions_over_10pct': [{'symbol': s, 'pct': pct} for s, pct in p.concentration],
                'overlapping_funds': [{'a': x, 'b': y, 'shared_top_holdings': h} for x, y, h in p.overlaps],
                'weighted_expense_ratio_pct': p.weighted_expense_ratio, 'annual_fees': _d(p.annual_fee_cents),
                'annualized_return_pct': perf.get('annualized_return_pct'), 'benchmark_return_pct': perf.get('benchmark_return_pct'),
                'taxable_positions_with_losses': [{'symbol': s, 'loss': round(v)} for s, v in p.unrealized_losses_taxable],
                'notes': ['Allocation splits target-date/balanced funds into their stock and bond parts.',
                          'Accounts without holdings detail are counted in value but excluded from allocation percentages.']}

    def tool_emergency_preparedness(self) -> dict:
        a = self.a
        ef = a.emergency
        out = {'liquid_savings': _d(ef.current_cents), 'monthly_essential_expenses': _d(ef.essential_monthly_cents),
               'months_covered': ef.months_covered, 'recommended_months': ef.recommended_months,
               'target': _d(ef.target_cents), 'gap': _d(ef.gap_cents), 'why_this_target': ef.rationale,
               'coverage_options': {f'{m}_months': _d(ef.essential_monthly_cents * m) for m in (3, 6, 9, 12)}}
        inputs = a.plan_inputs()
        if inputs is not None:
            job = retirement.stress_test(inputs, ['job_loss'], runs=1000)
            if job:
                out['job_loss_stress_test'] = {'retirement_success_pct': job[0].success_rate,
                                               'baseline_pct': job[0].baseline_success, 'corrective_actions': job[0].corrective_actions}
        out['label'] = 'actual balances; essential spending = 12-month average of essential categories'
        return out

    def tool_debts(self) -> dict:
        plans = self.a.debt_plans
        return {'debts': [{'name': safe_name(p.name), 'balance': _d(p.balance_cents), 'rate_pct': p.rate_pct, 'payment': _d(p.payment_cents),
                           'payoff_date': p.payoff_date.isoformat() if p.payoff_date else None,
                           'total_interest_remaining': _d(p.total_interest_cents)} for p in plans],
                'total_debt': _d(sum(p.balance_cents for p in plans))}

    def tool_goals(self) -> dict:
        return {'goals': [{'name': g.name, 'type': g.goal_type, 'priority': g.priority, 'target': _d(g.target_cents),
                           'current': _d(g.current_cents), 'target_date': g.target_date.isoformat() if g.target_date else None,
                           'monthly_contribution': _d(g.monthly_contribution_cents),
                           'required_monthly': _d(g.required_monthly_cents),
                           'projected_completion': g.projected_completion.isoformat() if g.projected_completion else None,
                           'probability_pct': g.probability_pct, 'on_track': g.on_track,
                           'assumed_return_pct': g.expected_return_pct, 'note': g.note} for g in self.a.goals]}

    def tool_tax_opportunities(self) -> dict:
        t = self.a.tax_summary
        r = t['result']
        return {'estimated_income_tax': round(r.total), 'federal': round(r.federal_ordinary + r.federal_ltcg + r.niit), 'state': round(r.state),
                'effective_rate_pct': r.effective_rate_pct, 'marginal_rate_pct': r.marginal_rate_pct,
                'fica': round(t['fica']), 'pretax_contributions': round(t['pretax']),
                'employer_match_missed': round(t['employer_match_missed']),
                'opportunities': [{'title': o.title, 'detail': o.detail, 'estimated_annual_impact': o.estimated_annual_impact}
                                  for o in t['opportunities']],
                'tax_year_figures': self.a.assumptions['tax'].get('year', self.a.assumptions.get('version')),
                'disclaimer': 'Educational estimate using simplified rules; confirm with a tax professional.'}

    def tool_protection(self) -> dict:
        return {'insurance_gaps': [{'type': g.policy_type, 'severity': g.severity, 'message': g.message,
                                    'recommended_coverage': g.recommended_coverage} for g in self.a.insurance_gaps],
                'estate_reminders': [{'item': e.item, 'severity': e.severity, 'message': e.message}
                                     for e in self.a.estate_reminders],
                'disclaimer': 'Not legal advice; consult an estate attorney for documents.'}

    def tool_subscriptions_and_recurring(self) -> dict:
        items = []
        for r in self.a.recurring:
            items.append({'merchant': r.merchant, 'cadence': r.cadence, 'typical_amount': _d(r.typical_cents),
                          'annual_cost': _d(r.annual_cents), 'is_subscription': r.is_subscription, 'is_income': r.is_income,
                          'price_change_pct': r.price_change_pct,
                          'next_expected': r.next_expected.isoformat() if r.next_expected else None})
        subs = [i for i in items if i['is_subscription']]
        return {'subscriptions': subs, 'subscriptions_annual_total': round(sum(i['annual_cost'] or 0 for i in subs), 2),
                'other_recurring': [i for i in items if not i['is_subscription']][:20]}

    def tool_action_plan(self) -> dict:
        from ..services.insights import action_plan
        return {'actions': [{'priority': x.priority, 'title': x.title, 'detail': x.detail, 'horizon': x.horizon,
                             'impact': x.impact} for x in action_plan(self.a)]}

    def tool_withdrawal_strategies(self) -> dict:
        inputs = self.a.plan_inputs()
        if inputs is None:
            return {'error': 'Needs a household profile with dates of birth.'}
        seq = retirement.withdrawal_sequencing(inputs)
        return {'sequencing': [{'strategy': s.strategy, 'lifetime_taxes': round(s.lifetime_taxes),
                                'after_tax_ending_value': round(s.after_tax_ending_value), 'depletion_age': s.depletion_age,
                                'total_rmds': round(s.total_rmds), 'notes': s.notes} for s in seq],
                'social_security': {p.name: retirement.social_security_options(p) for p in inputs.people
                                    if p.ss_monthly_at_fra},
                'label': 'estimate'}


# Convenience used by the local advisor.
def previous_month(a: Analytics) -> str:
    return budget_engine.shift_month(a.current_month, -1)


def year_to_date(a: Analytics) -> tuple[date, date]:
    return date(a.today.year, 1, 1), a.today


def last_n_days(a: Analytics, days: int) -> tuple[date, date]:
    return a.today - timedelta(days=days), a.today


__all__ = ['AdvisorTools', 'previous_month', 'year_to_date', 'last_n_days', 'cat']
