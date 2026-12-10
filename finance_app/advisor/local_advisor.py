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

"""Offline, rule-based advisor.

Works with no network and no AI: matches the question to an intent, runs the
deterministic tools, and writes a structured answer (answer, why, assumptions,
impact, risks, alternatives). Every number comes from ``AdvisorTools``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from ..engine.budget import month_label
from ..services.analytics import Analytics
from .tools import AdvisorTools, previous_month

DISCLAIMER = ('Educational guidance based on your data and stated assumptions, not personalized investment, tax or legal '
              'advice. Projections are estimates, not guarantees.')


@dataclass
class Answer:
    question: str
    answer: str
    why: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    impact: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    alternatives: list[str] = field(default_factory=list)
    data: dict = field(default_factory=dict)
    source: str = 'Local advisor (deterministic engines)'

    def markdown(self) -> str:
        parts = [self.answer]
        for title, items in (('Why', self.why), ('Assumptions', self.assumptions), ('Estimated impact', self.impact),
                             ('Risks', self.risks), ('Alternatives', self.alternatives)):
            if items:
                parts.append(f'**{title}**\n' + '\n'.join(f'- {i}' for i in items))
        parts.append(f'_{DISCLAIMER}_')
        return '\n\n'.join(parts)


def money(x: float | None) -> str:
    if x is None:
        return 'n/a'
    return f'-${-x:,.0f}' if x < 0 else f'${x:,.0f}'


def _number(text: str, default: float | None = None) -> float | None:
    """First dollar amount in the text: '$50,000', '50k', '3 million', '$3M'."""
    m = re.search(r'\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|thousand|m|mm|million|b|billion)?\b', text, re.I)
    if not m:
        return default
    value = float(m.group(1).replace(',', ''))
    unit = (m.group(2) or '').lower()
    value *= {'k': 1e3, 'thousand': 1e3, 'm': 1e6, 'mm': 1e6, 'million': 1e6, 'b': 1e9, 'billion': 1e9}.get(unit, 1)
    return value


def _age(text: str) -> int | None:
    m = re.search(r'\b(?:at|age|by)\s+(\d{2})\b', text, re.I)
    return int(m.group(1)) if m else None


def _pct(text: str) -> float | None:
    m = re.search(r'(\d+(?:\.\d+)?)\s*(?:%|percent)', text, re.I)
    return float(m.group(1)) if m else None


def _ret_assumptions(d: dict) -> list[str]:
    a = d.get('assumptions', {})
    lines = []
    if a:
        lines.append(f'{a.get("scenario", "moderate").title()} returns: stocks {a.get("stocks_pct")}%, bonds '
                     f'{a.get("bonds_pct")}%, inflation {a.get("inflation_pct")}% a year.')
    if a.get('retirement_spending_pct_of_today'):
        lines.append(f'Retirement spending at {a["retirement_spending_pct_of_today"]:.0f}% of today\'s spending '
                     'plus healthcare, inflated by category.')
    if a.get('plan_to_age'):
        lines.append(f'Plan horizon to age {a["plan_to_age"]}; {a.get("withdrawal_strategy", "").replace("_", " ")} withdrawals.')
    if a.get('monte_carlo_runs'):
        lines.append(f'Monte Carlo: {a["monte_carlo_runs"]:,} simulations, seed {a["seed"]} (reproducible).')
    return lines


class LocalAdvisor:
    def __init__(self, analytics: Analytics):
        self.a = analytics
        self.tools = AdvisorTools(analytics)
        self.intents = [
            (r'(categor\w*).*(increase|grew|went up|rose|jump)|(increase|grew|went up|rose).*(categor\w*)', self.category_increase),
            (r'(expense|spending|cost|bill)s?\b.*(increase|grow|grew|go up|went up|rise|rose|jump|higher)', self.category_increase),
            (r'how much.*(spend|spent).*\bon\b|(spend|spent).*on\b.*(this|last) (year|month)', self.spend_on),
            (r'spending more than|overspend|spend too much|spending too much', self.overspending),
            (r'savings rate', self.savings_rate),
            (r'(how much|what).*(sav|put away).*(year|annual|month)|saving annually', self.savings_amount),
            (r'(stock market|market).*(drop|fall|crash|decline)|(drop|fall|crash)s? \d+\s*%', self.market_drop),
            (r'(retire|retirement).*(earlier|early|later|sooner)|(\d+|five|ten|three) years (earlier|early|later)', self.retire_shift),
            (r'on track.*retire|retire at \d{2}|can i retire', self.retire_on_track),
            (r'need.*(at|for|in) retirement|how much.*retire', self.retirement_need),
            (r'invest.*(monthly|per month|each month|a month).*(reach|get to|hit)|(reach|get to|hit).*(portfolio|million)',
             self.savings_target),
            (r'afford|buy a|purchase', self.afford),
            (r'net worth', self.net_worth),
            (r'exposed|exposure|allocation|stocks?\b.*portfolio|portfolio.*stocks?', self.stock_exposure),
            (r'job loss|lose my job|laid off|unemploy|emergency fund|prepared', self.job_loss),
            (r'tax', self.taxes),
            (r'subscription', self.subscriptions),
            (r'goal', self.goals),
            (r'debt|loan|pay off|payoff', self.debts),
            (r'insurance|estate|will\b|beneficiar', self.protection),
            (r'what should i|recommend|priorit|action plan|next step', self.action_plan),
        ]

    def ask(self, question: str) -> Answer:
        q = question.strip()
        for pattern, handler in self.intents:
            if re.search(pattern, q, re.I):
                try:
                    return handler(q)
                except Exception as exc:  # never crash the chat; explain instead
                    return Answer(q, f'I could not compute that: {exc}')
        return self.help(q)

    # ------------------------------------------------------------------ intents
    def help(self, q: str) -> Answer:
        return Answer(q, 'I can answer questions about your spending, budget, savings, net worth, investments, '
                         'retirement, goals, taxes, insurance and "what if" decisions. Try one of these:',
                      alternatives=['Am I spending more than I should?', 'Which expense category increased the most this month?',
                                    'How much did I spend on restaurants this year?', 'What is my current savings rate?',
                                    'Am I on track to retire at 60?', 'What happens if the stock market drops 30%?',
                                    'Can I afford a $50,000 vehicle?', 'How much should I invest monthly to reach $3 million?',
                                    'Am I financially prepared for an unexpected job loss?'])

    def overspending(self, q: str) -> Answer:
        month = previous_month(self.a)
        b = self.tools.tool_budget_report(month)
        o = self.tools.tool_financial_overview()
        over = [c for c in b['categories'] if c['status'] == 'over' and c['variance']]
        target = self.a.profile.get('savings_target_pct') or 20
        sr = o['savings_rate_pct']
        verdict = []
        if b['total_variance'] is not None:
            verdict.append(f'In {month_label(month)} you spent {money(b["actual_in_budgeted_categories"])} in budgeted categories '
                           f'against a {money(b["total_budget"])} budget ({money(b["total_variance"])}, '
                           f'{b["total_variance_pct"]:+.1f}%).')
        if sr is not None:
            verdict.append(f'Over the last {o["trailing_months"]} months your savings rate is {sr:.1f}% '
                           f'vs. your {target:.0f}% target.')
        too_much = (b['total_variance'] or 0) > 0 or (sr is not None and sr < target)
        answer = ('Yes, in places. ' if too_much else 'Overall, no. ') + ' '.join(verdict)
        why = [f'{c["category"]}: {money(c["actual"])} vs {money(c["budget"])} budget ({money(c["variance"])}, '
               f'{c["variance_pct"]:+.1f}%). {c["explanation"] or ""}'.strip() for c in over[:5]]
        impact = []
        if over:
            excess = sum(c['variance'] for c in over)
            impact.append(f'Bringing over-budget categories back to budget frees about {money(excess)}/month '
                          f'({money(excess * 12)}/year).')
        return Answer(q, answer, why=why,
                      assumptions=['"Spending" excludes transfers, credit-card payments and savings contributions.',
                                   'Budgets come from your Budget page; savings rate from actual deposits and spending.'],
                      impact=impact,
                      risks=['One-time purchases can make a single month look worse than your normal pattern.'] if over else [],
                      alternatives=['Raise a budget that is consistently unrealistic rather than missing it every month.',
                                    'Automate savings on payday so overspending shows up as a smaller balance, not lost savings.'],
                      data={'budget': b})

    def category_increase(self, q: str) -> Answer:
        month = self.a.current_month if 'this month' in q.lower() else previous_month(self.a)
        if 'last month' in q.lower():
            month = previous_month(self.a)
        named = self._named_category(q)
        if named:
            return self._one_category_change(q, named, month)
        d = self.tools.tool_category_changes(month)
        top = d['largest_increases'][:3]
        if d['is_partial_month'] and (not top or (top[0]['change_vs_previous_month'] or 0) <= 0):
            month = previous_month(self.a)  # early in the month: report the last complete month instead
            d = self.tools.tool_category_changes(month)
            top = d['largest_increases'][:3]
        if not top or (top[0]['change_vs_previous_month'] or 0) <= 0:
            return Answer(q, f'No category increased in {month_label(month)} compared with the month before.')
        first = top[0]
        answer = (f'{first["category"]} increased the most in {month_label(month)}: {money(first["actual"])}, up '
                  f'{money(first["change_vs_previous_month"])} from the previous month'
                  + (f' and {money(first["change_vs_12m_average"])} vs. its 12-month average' if first['change_vs_12m_average'] is not None else '')
                  + '.')
        if d['is_partial_month']:
            answer += ' (This month is not over yet, so totals are partial.)'
        why = [first['explanation']] if first['explanation'] else []
        if first['increase_type']:
            why.append({'one-time': 'This looks like a one-time increase rather than a lasting change.',
                        'recurring': 'This looks like a recurring increase that will repeat unless you change it.',
                        'mixed': 'Part of the increase looks one-time and part recurring.'}[first['increase_type']])
        why += [f'Next: {c["category"]} (+{money(c["change_vs_previous_month"])}).' for c in top[1:] if (c['change_vs_previous_month'] or 0) > 0]
        return Answer(q, answer, why=why, assumptions=['Spending is net of refunds; transfers and card payments are excluded.'],
                      data=d)

    CATEGORY_WORDS = {'dining': 'restaurant', 'restaurant': 'restaurant', 'eating out': 'restaurant', 'grocer': 'groceries',
                      'coffee': 'coffee', 'gas': 'fuel', 'fuel': 'fuel', 'travel': 'travel', 'shopping': 'shopping',
                      'utilit': 'utilities', 'subscription': 'subscription', 'entertainment': 'entertainment',
                      'medical': 'medical', 'health': 'health', 'insurance': 'insurance', 'childcare': 'childcare',
                      'education': 'education', 'pet': 'pet', 'home': 'home', 'car': 'auto', 'auto': 'auto'}

    def _named_category(self, q: str) -> str | None:
        low = q.lower()
        return next((needle for word, needle in self.CATEGORY_WORDS.items() if re.search(rf'\b{word}', low)), None)

    def _one_category_change(self, q: str, needle: str, month: str) -> Answer:
        r = self.a.budget_report(month)
        rows = [x for x in r.rows if needle in x.category.lower()]
        if r.is_current_month and not any(x.actual_cents > x.previous_month_cents for x in rows):
            month = previous_month(self.a)  # early in the month: use the last complete month
            r = self.a.budget_report(month)
            rows = [x for x in r.rows if needle in x.category.lower()]
        if not rows:
            return Answer(q, f'I found no "{needle}" spending in {month_label(month)}.',
                          alternatives=['Which expense category increased the most this month?'])
        row = max(rows, key=lambda x: x.actual_cents - x.previous_month_cents)
        change = row.actual_cents - row.previous_month_cents
        direction = 'up' if change > 0 else 'down'
        answer = (f'{row.category} was {money(row.actual_cents / 100)} in {month_label(month)}, {direction} '
                  f'{money(abs(change) / 100)} from the month before')
        if row.avg_12m_cents is not None:
            answer += f' (12-month average {money(row.avg_12m_cents / 100)})'
        answer += '.'
        if r.is_current_month:
            answer += ' This month is not over yet, so the total is partial.'
        why = [row.explanation] if row.explanation else []
        if row.increase_type:
            why.append({'one-time': 'This looks like a one-time increase rather than a lasting change.',
                        'recurring': 'This looks like a recurring increase that will repeat unless you change it.',
                        'mixed': 'Part of the increase looks one-time and part recurring.'}[row.increase_type])
        if row.budget_cents:
            why.append(f'Budget {money(row.budget_cents / 100)}: {row.status}.')
        alternatives = ['Set or lower a budget for this category on the Budget page.',
                        'Review the individual transactions on the Transactions page (filter by category).']
        return Answer(q, answer, why=why, alternatives=alternatives,
                      assumptions=['Spending is net of refunds; transfers and card payments are excluded.'],
                      data={'category': row.category, 'month': month, 'actual': row.actual_cents / 100,
                            'previous_month': row.previous_month_cents / 100, 'trend': row.trend})

    def spend_on(self, q: str) -> Answer:
        m = re.search(r'\bon\s+([a-z &]+?)(?:\s+(?:this|last|in|during|so far)\b|\?|$)', q, re.I)
        term = (m.group(1).strip() if m else '').rstrip('s') if m else ''
        aliases = {'restaurant': 'restaurant', 'dining': 'dining', 'eating out': 'restaurant', 'food': 'food',
                   'grocerie': 'groceries', 'grocery': 'groceries', 'gas': 'fuel', 'fuel': 'fuel', 'coffee': 'coffee',
                   'travel': 'travel', 'subscription': 'subscription', 'shopping': 'shopping', 'utilitie': 'utilities'}
        needle = aliases.get(term.lower(), term.lower())
        today = self.a.today
        if 'last year' in q.lower():
            start, end, label = date(today.year - 1, 1, 1), date(today.year - 1, 12, 31), f'in {today.year - 1}'
        elif 'this month' in q.lower():
            start, end, label = today.replace(day=1), today, 'this month'
        elif 'last month' in q.lower():
            pm = previous_month(self.a)
            y, mo = map(int, pm.split('-'))
            import calendar
            start, end, label = date(y, mo, 1), date(y, mo, calendar.monthrange(y, mo)[1]), f'in {month_label(pm)}'
        else:
            start, end, label = date(today.year, 1, 1), today, f'so far in {today.year}'
        d = self.tools.tool_spending_by_category(start.isoformat(), end.isoformat(), needle or None)
        if not d['by_category']:
            return Answer(q, f'I found no spending matching "{term}" {label}.',
                          alternatives=['Check the category names on the Transactions page.'])
        months = max(1, (end.year - start.year) * 12 + end.month - start.month + (end.day / 31))
        answer = f'You spent {money(d["total"])} on {term or "that"} {label} (about {money(d["total"] / months)}/month).'
        why = [f'{c["category"]}: {money(c["amount"])}' for c in d['by_category']]
        return Answer(q, answer, why=why, assumptions=['Actual posted transactions, net of refunds.'], data=d)

    def savings_rate(self, q: str) -> Answer:
        o = self.tools.tool_financial_overview()
        target = self.a.profile.get('savings_target_pct') or 20
        sr = o['savings_rate_pct']
        if sr is None:
            return Answer(q, 'I need at least one complete month of income and spending to compute your savings rate.')
        bench = next((b for b in self.a.benchmarks if b.get('metric') == 'Savings rate' and b.get('kind') == 'population'), None)
        answer = (f'Your savings rate is {sr:.1f}% over the last {o["trailing_months"]} months: you kept '
                  f'{money(o["annual_net_cash_flow"])} of {money(o["annual_income"])} take-home income.')
        why = [f'Your target is {target:.0f}%: you are {"above" if sr >= target else "below"} it by {abs(sr - target):.1f} points.']
        if bench:
            why.append(f'Population benchmark: {bench.get("benchmark")} ({bench.get("source")}). Benchmarks are '
                       'national averages, not a personal target.')
        return Answer(q, answer, why=why,
                      assumptions=['Savings rate = (take-home income - spending) / take-home income.',
                                   'Payroll 401(k) contributions are not in take-home pay, so your true rate is higher.'],
                      data=o)

    def savings_amount(self, q: str) -> Answer:
        o = self.tools.tool_financial_overview()
        cf = self.tools.tool_cash_flow_history(12)
        payroll = sum(float(m.get('gross_salary') or 0) * float(m.get('contrib_pct') or 0) / 100
                      for m in self.a.profile.get('members', []))
        answer = (f'You are saving about {money(o["annual_net_cash_flow"])} a year from take-home pay '
                  f'({money(o["annual_net_cash_flow"] / 12)}/month), plus about {money(payroll)} a year in workplace '
                  f'retirement contributions from your paychecks.')
        why = [f'Last 12 months: income {money(cf["total_income"])}, spending {money(cf["total_spending"])}.']
        return Answer(q, answer, why=why, assumptions=['Actual transactions; payroll contributions estimated from your profile.'],
                      data={'overview': o, 'cash_flow': cf})

    def retire_on_track(self, q: str) -> Answer:
        age = _age(q)
        d = self.tools.tool_retirement_plan(retirement_age=age)
        if 'error' in d:
            return Answer(q, d['error'])
        thr = d['success_threshold_pct']
        sr = d['success_rate']
        on_track = sr is not None and sr >= thr and d['gap'] <= 0
        who = d['people'][0]
        answer = (f'{"Yes" if on_track else "Not yet"}: retiring at {who["retirement_age"]} ({d["retirement_year"]}) '
                  f'succeeds in {sr:.0f}% of simulated markets (your threshold: {thr:.0f}%). ')
        if d['gap'] <= 0:
            answer += (f'You are projected to have {money(d["projected_corpus"])} '
                       f'({money(d["projected_corpus_today_dollars"])} in today\'s dollars) vs. '
                       f'{money(d["corpus_required"])} required, a surplus of {money(-d["gap"])}.')
        else:
            answer += (f'Projected {money(d["projected_corpus"])} vs. {money(d["corpus_required"])} required: a gap of '
                       f'{money(d["gap"])}. Saving about {money(d["additional_monthly_savings_today_dollars"])}/month more '
                       '(today\'s dollars) would close it.')
        why = [f'First-year retirement spending {money(d["first_year_expenses"])} (nominal), of which '
               f'{money(d["first_year_income"])} is covered by Social Security/pension; the rest comes from savings.',
               f'Effective tax on withdrawals about {d["effective_tax_rate_pct"]:.1f}%.',
               'Chance of money lasting to: ' + ', '.join(f'{k}: {v:.0f}%' for k, v in (d['survival_by_age'] or {}).items())]
        if d.get('earliest_feasible_retirement_age'):
            why.append(f'Earliest age the plan works at the expected return: {d["earliest_feasible_retirement_age"]}.')
        return Answer(q, answer, why=why, assumptions=_ret_assumptions(d),
                      impact=[f'Each extra year of work adds contributions and one fewer year of withdrawals.'],
                      risks=['A market crash just before or after retirement (sequence risk).',
                             'Healthcare inflation running above assumptions.', 'Living past the plan horizon.'],
                      alternatives=['Retire later or part-time', 'Increase savings', 'Plan lower retirement spending',
                                    'Delay Social Security to 70 for a larger lifetime benefit'],
                      data=d)

    def retirement_need(self, q: str) -> Answer:
        d = self.tools.tool_retirement_plan()
        if 'error' in d:
            return Answer(q, d['error'])
        answer = (f'You will need about {money(d["corpus_required"])} at retirement in {d["retirement_year"]} '
                  f'(about {money(d["corpus_required_today_dollars"])} in today\'s dollars). You are projected to have '
                  f'{money(d["projected_corpus"])}.')
        why = [f'First-year spending {money(d["first_year_expenses"])} minus guaranteed income {money(d["first_year_income"])} '
               f'= {money(d["first_year_withdrawal"])} withdrawn in year one, growing with inflation.',
               'The required amount is the present value of all future withdrawals (after tax) at your expected return.']
        return Answer(q, answer, why=why, assumptions=_ret_assumptions(d), data=d)

    def retire_shift(self, q: str) -> Answer:
        words = {'three': 3, 'five': 5, 'ten': 10, 'two': 2, 'four': 4}
        m = re.search(r'(\d+|two|three|four|five|ten) years? (earlier|early|sooner|later)', q, re.I)
        base = self.tools.tool_retirement_plan()
        if 'error' in base:
            return Answer(q, base['error'])
        current = base['people'][0]['retirement_age']
        years = 5
        direction = -1
        if m:
            years = int(words.get(m.group(1).lower(), m.group(1)))
            direction = 1 if m.group(2).lower() == 'later' else -1
        new_age = current + direction * years
        d = self.tools.tool_what_if('retire_at', {'age': new_age})
        answer = (f'Retiring at {new_age} instead of {current}: estimated success moves from '
                  f'{d["retirement_success_before_pct"]:.0f}% to {d["retirement_success_after_pct"]:.0f}%, and the '
                  f'retirement gap from {money(d["retirement_gap_before"])} to {money(d["retirement_gap_after"])} '
                  '(negative = surplus).')
        why = [d['verdict']] + d['details']
        stress = self.tools.tool_stress_test(['retire_5_early']) if direction < 0 and years == 5 else None
        actions = stress['scenarios'][0]['corrective_actions'] if stress and stress['scenarios'] else []
        return Answer(q, answer, why=why, assumptions=_ret_assumptions(base),
                      impact=[f'Portfolio at retirement changes by {money(d["portfolio_at_retirement_change"])}.'],
                      risks=['Fewer years of saving and more years of withdrawals.',
                             'Health insurance before Medicare (65) costs more.'] if direction < 0 else
                      ['Working longer depends on health and the job market.'],
                      alternatives=actions or ['Phase into retirement with part-time work.'], data=d)

    def market_drop(self, q: str) -> Answer:
        pct = _pct(q) or 30
        key = min((20, 30, 40), key=lambda k: abs(k - pct))
        d = self.tools.tool_stress_test([f'market_drop_{key}'])
        if 'error' in d:
            return Answer(q, d['error'])
        s = d['scenarios'][0]
        inv = self.tools.tool_investments()
        stock_value = (inv['classified_value'] or 0) * (inv['allocation_pct'].get('stocks', 0) / 100)
        answer = (f'A {pct:.0f}% stock market drop would cut about {money(stock_value * pct / 100)} from your portfolio today '
                  f'(stocks are {inv["allocation_pct"].get("stocks", 0):.0f}% of it). If it happened at retirement, '
                  f'the plan\'s success would move from {d["baseline_success_pct"]:.0f}% to {s["success_pct"]:.0f}%.')
        why = ['Losses right before or after retirement hurt most, because withdrawals lock them in.']
        if key != pct:
            why.append(f'The stress test uses the closest standard scenario ({key}%).')
        return Answer(q, answer, why=why, assumptions=[f'Drop applied to stocks in the year you retire; '
                                                       'recovery follows the normal return assumptions.'],
                      risks=['Selling during a downturn turns paper losses into real ones.'],
                      alternatives=s['corrective_actions'] or ['Keep 1-2 years of spending in cash/bonds near retirement.'],
                      data=d)

    def savings_target(self, q: str) -> Answer:
        target = _number(q, 3_000_000)
        age = _age(q)
        d = self.tools.tool_savings_target(target, by_age=age)
        if age:
            answer = (f'To reach {money(target)} by age {age}, invest about {money(d["required_monthly"])}/month '
                      f'(about {money(d["required_monthly_conservative"])}/month with returns 1.5 points lower).')
        else:
            options = [f'{money(d[f"required_monthly_for_{y}_years"])}/month for {y} years' if d[f'required_monthly_for_{y}_years'] > 0
                       else f'nothing extra for {y} years (current investments grow there on their own)' for y in (10, 15, 20, 25)]
            answer = f'To reach {money(target)}, invest about: ' + '; '.join(options) + '.'
        if d['months_to_target_at_current_pace']:
            answer += (f' At your current pace (~{money(d["current_monthly_saving_pace"])}/month) you reach it in about '
                       f'{d["months_to_target_at_current_pace"] / 12:.1f} years (age {d["age_reached_at_current_pace"]}).')
        return Answer(q, answer, why=[f'You start from {money(d["current_invested"])} already invested.'],
                      assumptions=[f'Expected return {d["expected_return_pct"]}% a year after fees, compounded monthly.',
                                   d['target_in_today_dollars_note']],
                      risks=['Returns vary year to year; a fixed return is a simplification.'], data=d)

    def afford(self, q: str) -> Answer:
        amount = _number(q, 50000)
        is_vehicle = bool(re.search(r'car|vehicle|truck|suv', q, re.I))
        kind = 'buy_car' if is_vehicle else 'one_time_purchase'
        params = {'price': amount} if is_vehicle else {'amount': amount}
        d = self.tools.tool_what_if(kind, params)
        o = self.tools.tool_financial_overview()
        ef = self.tools.tool_emergency_preparedness()
        liquid_after = (ef['liquid_savings'] or 0) - (amount * 0.2 if is_vehicle else amount)
        months_after = liquid_after / ef['monthly_essential_expenses'] if ef['monthly_essential_expenses'] else None
        answer = f'{d["verdict"]} '
        answer += (f'Monthly cash flow changes by {money(d["monthly_cash_flow_change"])} (current net cash flow about '
                   f'{money(d["current_monthly_net_cash_flow"])}/month); retirement success '
                   f'{d["retirement_success_before_pct"]:.0f}% → {d["retirement_success_after_pct"]:.0f}%.')
        why = d['details']
        if months_after is not None:
            why.append(f'After the {"down payment" if is_vehicle else "purchase"}, liquid savings would cover '
                       f'{months_after:.1f} months of essential expenses (recommended: {ef["recommended_months"]}).')
        return Answer(q, answer, why=why,
                      assumptions=['Vehicle: 20% down, 5-year loan at 7%, ~4% of price per year in added running costs.'
                                   if is_vehicle else 'Paid in cash from savings today.'] + _ret_assumptions(d)[:1],
                      impact=[f'Net worth in 10 years: {money(d["net_worth_change_10y_today_dollars"])} (today\'s dollars).'],
                      risks=['Vehicles lose value quickly; a loan adds interest cost.'] if is_vehicle else
                      ['Draining savings leaves less cushion for emergencies.'],
                      alternatives=['A lower price or a lightly used model', 'A larger down payment to avoid interest',
                                    'Save for it over a few months first'] if is_vehicle else
                      ['Spread the purchase over time', 'Fund it from a dedicated goal'],
                      data={'what_if': d, 'overview': o})

    def net_worth(self, q: str) -> Answer:
        o = self.tools.tool_financial_overview()
        hist = self.a.networth_history
        year_ago = next((h for h in reversed(hist) if (self.a.today - h.as_of).days >= 360), None)
        answer = (f'Your net worth is {money(o["net_worth"])}: {money(o["total_assets"])} in assets minus '
                  f'{money(o["total_liabilities"])} in debts.')
        if year_ago:
            change = o['net_worth'] - year_ago.net_worth / 100
            answer += f' That is {"up" if change >= 0 else "down"} {money(abs(change))} from a year ago.'
        why = [f'{k}: {money(v)}' for k, v in o['assets_by_bucket'].items() if v] + \
              [f'{k} (owed): {money(v)}' for k, v in o['liabilities_by_type'].items() if v]
        return Answer(q, answer, why=why,
                      assumptions=['Current balances from your latest statements and manual values (e.g. home value).'],
                      data=o)

    def stock_exposure(self, q: str) -> Answer:
        d = self.tools.tool_investments()
        t = d['target_and_drift']
        alloc = d['allocation_pct']
        answer = (f'{alloc.get("stocks", 0):.0f}% of your investments are in stocks '
                  f'(about {money((d["classified_value"] or 0) * alloc.get("stocks", 0) / 100)}), '
                  f'{alloc.get("bonds", 0):.0f}% in bonds and {alloc.get("cash", 0):.0f}% in cash.')
        why = [t.get('verdict', '')] if t else []
        why += [f'{c["symbol"]} is {c["pct"]:.0f}% of the portfolio (concentration risk).' for c in d['concentrated_positions_over_10pct']]
        if d['unclassified_value']:
            why.append(f'{money(d["unclassified_value"])} sits in accounts without holdings detail and is not in these percentages.')
        return Answer(q, answer, why=why,
                      assumptions=[f'Guideline stock share {t.get("target_stocks_pct")}% for your age, risk tolerance '
                                   'and years to retirement.'] if t else [],
                      risks=['A 30% stock decline would reduce the stock portion by about '
                             f'{money((d["classified_value"] or 0) * alloc.get("stocks", 0) / 100 * 0.3)}.'],
                      alternatives=['Rebalance with new contributions instead of selling (avoids taxes).'], data=d)

    def job_loss(self, q: str) -> Answer:
        d = self.tools.tool_emergency_preparedness()
        months = d['months_covered']
        rec = d['recommended_months']
        answer = (f'{"Yes" if months >= rec else "Partly"}: your liquid savings of {money(d["liquid_savings"])} cover about '
                  f'{months:.1f} months of essential expenses ({money(d["monthly_essential_expenses"])}/month); '
                  f'{rec} months is recommended for your household.')
        why = d['why_this_target']
        if d.get('job_loss_stress_test'):
            j = d['job_loss_stress_test']
            why.append(f'A year without one income moves retirement success from {j["baseline_pct"]:.0f}% to '
                       f'{j["retirement_success_pct"]:.0f}%.')
        return Answer(q, answer, why=why,
                      assumptions=['Essential expenses = housing, utilities, groceries, insurance, healthcare, '
                                   'transportation, debt payments and childcare.'],
                      impact=[f'Gap to target: {money(d["gap"])}.'] if d['gap'] else [],
                      risks=['Severance, unemployment benefits and a partner\'s income are not counted (conservative).'],
                      alternatives=['Pause discretionary spending first', 'Keep an unused credit line as a last resort'],
                      data=d)

    def taxes(self, q: str) -> Answer:
        d = self.tools.tool_tax_opportunities()
        answer = (f'Estimated income tax this year: {money(d["estimated_income_tax"])} (effective {d["effective_rate_pct"]:.1f}%, '
                  f'marginal {d["marginal_rate_pct"]:.0f}%).')
        why = [f'{o["title"]}: {o["detail"]}' for o in d['opportunities']]
        return Answer(q, answer, why=why, assumptions=['Simplified current-year federal and state rules.', d['disclaimer']],
                      data=d)

    def subscriptions(self, q: str) -> Answer:
        d = self.tools.tool_subscriptions_and_recurring()
        subs = d['subscriptions']
        answer = f'You have {len(subs)} subscriptions costing {money(d["subscriptions_annual_total"])} a year.'
        why = [f'{s["merchant"].title()}: {money(s["typical_amount"])} {s["cadence"]} ({money(s["annual_cost"])}/yr)'
               + (f', price up {s["price_change_pct"]:.0f}%' if s['price_change_pct'] and s['price_change_pct'] > 0 else '')
               for s in subs]
        return Answer(q, answer, why=why, data=d)

    def goals(self, q: str) -> Answer:
        d = self.tools.tool_goals()
        if not d['goals']:
            return Answer(q, 'You have no goals yet. Add them on the Goals page or in Manual Data.')
        on = sum(g['on_track'] for g in d['goals'])
        why = [f'{g["name"]}: {g["probability_pct"]:.0f}% likely by {g["target_date"]}. {g["note"]}' for g in d['goals']]
        return Answer(q, f'{on} of {len(d["goals"])} goals are on track.', why=why,
                      assumptions=['Returns by horizon: cash-like under 3 years, balanced 3-7, growth beyond 7.'], data=d)

    def debts(self, q: str) -> Answer:
        d = self.tools.tool_debts()
        if not d['debts']:
            return Answer(q, 'You have no debts recorded.')
        why = [f'{x["name"]}: {money(x["balance"])} at {x["rate_pct"]}%, paid off {x["payoff_date"] or "never at this payment"}'
               for x in d['debts']]
        return Answer(q, f'You owe {money(d["total_debt"])} in total.', why=why,
                      alternatives=['Pay the highest-rate debt first (avalanche) to minimize interest.'], data=d)

    def protection(self, q: str) -> Answer:
        d = self.tools.tool_protection()
        why = [g['message'] for g in d['insurance_gaps']] + [e['message'] for e in d['estate_reminders']]
        return Answer(q, f'{len(d["insurance_gaps"])} insurance items and {len(d["estate_reminders"])} estate items need attention.',
                      why=why, assumptions=[d['disclaimer']], data=d)

    def action_plan(self, q: str) -> Answer:
        d = self.tools.tool_action_plan()
        why = [f'{x["priority"]}. {x["title"]} ({x["horizon"]}): {x["detail"]} Impact: {x["impact"]}' for x in d['actions'][:8]]
        return Answer(q, 'Here is your prioritized action plan:', why=why, data=d)
