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

"""Deterministic calculation engines (no database, no UI)."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from finance_app.engine import categories as cat
from finance_app.engine.assumptions import merged
from finance_app.engine.budget import budget_report, trend_label, variance
from finance_app.engine.categorize import categorize, infer_kind, normalize_merchant
from finance_app.engine.goals import goal_probability
from finance_app.engine.models import Account, Txn
from finance_app.engine.networth import amortize, future_value, required_monthly, snapshot
from finance_app.engine.planning import health_score, what_if
from finance_app.engine.retirement import (PlanInputs, Person, deterministic, monte_carlo, social_security_options,
                                           stress_test, withdrawal_sequencing)
from finance_app.engine.risk import recommended_emergency_months
from finance_app.engine.tax import compute_tax, rmd_amount, rmd_start_age, social_security_benefit
from finance_app.engine.transactions import dedupe_key, detect_recurring, pair_transfers


def txn(i, d, desc, cents, category='Uncategorized > Uncategorized', kind='expense', account=1, account_type='checking'):
    return Txn(i, account, d, desc, normalize_merchant(desc), cents, category, kind, account_type=account_type)


# --------------------------------------------------------------------------- budget
def test_spec_variance_example():
    # Spec: budget $800, actual $1,050 -> $250 over, 31.25%.
    assert variance(80000, 105000) == (25000, 31.25)
    assert variance(None, 105000) == (None, None)
    assert variance(80000, 60000) == (-20000, -25.0)


def test_trend_label():
    assert trend_label([100, 120, 140, 160, 180])[0] == 'rising'
    assert trend_label([180, 160, 140, 120, 100])[0] == 'falling'
    assert trend_label([100, 101, 99, 100, 100])[0] == 'stable'


def test_budget_report_columns_and_explanation():
    dining = 'Food and Dining > Restaurants'
    txns, i = [], 0
    for m in range(1, 13):
        for k in range(3):
            i += 1
            txns.append(txn(i, date(2025, m, 5 + k), 'HARBOR GRILL', -6000, dining))
    for k in range(6):  # December: twice the visits
        i += 1
        txns.append(txn(i, date(2025, 12, 10 + k), 'HARBOR GRILL', -6000, dining))
    report = budget_report(txns, [{'category': dining, 'month': '*', 'cents': 20000}], '2025-12', date(2026, 1, 15))
    row = next(r for r in report.rows if r.category == dining)
    assert row.actual_cents == 54000 and row.budget_cents == 20000
    assert row.variance_cents == 34000 and row.variance_pct == 170.0
    assert row.previous_month_cents == 18000
    assert row.status == 'over'
    assert 'transactions' in row.explanation  # explains the visit-count increase


# --------------------------------------------------------------------------- categorization
def test_categorize_and_kinds():
    assert categorize('SQ *BLUE BOTTLE COFFEE #12', -550, 'BLUE BOTTLE COFFEE', {})[0] == 'Food and Dining > Coffee and beverages'
    assert categorize('ACME CORP PAYROLL', 400000, 'ACME CORP PAYROLL', {})[0] == 'Income > Primary employment'
    learned = {'MYSTERY SHOP': 'Family and Lifestyle > Hobbies'}
    assert categorize('MYSTERY SHOP 123', -1000, 'MYSTERY SHOP', learned) == ('Family and Lifestyle > Hobbies', 'learned')
    payment, _ = categorize('PAYMENT THANK YOU', 50000, 'PAYMENT THANK YOU', {}, account_type='credit_card')
    assert payment == cat.CC_PAYMENT
    assert infer_kind(cat.CC_PAYMENT, 50000, 'credit_card') == cat.TRANSFER
    assert infer_kind('Family and Lifestyle > Shopping', 2500, 'credit_card') == cat.REFUND
    assert infer_kind('Family and Lifestyle > Shopping', -2500, 'credit_card') == cat.EXPENSE


def test_card_payment_is_not_double_counted():
    """A card purchase is spending once; paying the card from checking is a transfer."""
    d = date(2026, 3, 1)
    purchase = txn(1, d, 'GREEN VALLEY GROCERY', -10000, 'Food and Dining > Groceries', account=2, account_type='credit_card')
    pay_out = txn(2, d + timedelta(days=20), 'SUMMIT CARD ONLINE PAYMENT', -10000, cat.CC_PAYMENT, cat.TRANSFER)
    pay_in = txn(3, d + timedelta(days=20), 'PAYMENT THANK YOU', 10000, cat.CC_PAYMENT, cat.TRANSFER, 2, 'credit_card')
    groups = pair_transfers([purchase, pay_out, pay_in])
    assert groups.get(2) and groups.get(2) == groups.get(3) and 1 not in groups
    spending = sum(t.spend_cents for t in (purchase, pay_out, pay_in))
    assert spending == 10000


def test_dedupe_key_distinguishes_repeat_purchases():
    d = date(2026, 1, 5)
    assert dedupe_key(1, d, -500, 'COFFEE', 1) != dedupe_key(1, d, -500, 'COFFEE', 2)
    assert dedupe_key(1, d, -500, 'coffee  ', 1) == dedupe_key(1, d, -500, 'COFFEE', 1)


def test_detect_recurring_subscription_price_change():
    txns = [txn(i, date(2026, m, 5), 'STREAMFLIX SUBSCRIPTION', -1549 if m < 11 else -1799, 'Family and Lifestyle > Subscriptions')
            for i, m in enumerate(range(1, 12), 1)]
    found = detect_recurring(txns, date(2026, 11, 20))
    sub = next(r for r in found if 'STREAMFLIX' in r.merchant)
    assert sub.cadence == 'monthly' and sub.is_subscription
    assert sub.price_change_pct and sub.price_change_pct > 10


# --------------------------------------------------------------------------- net worth & debt
def test_networth_snapshot_signs():
    accts = [Account(1, 'Checking', 'checking', balance_history=[(date(2026, 1, 1), 500000)]),
             Account(2, 'Home', 'real_estate', balance_history=[(date(2026, 1, 1), 40000000)]),
             Account(3, 'Mortgage', 'mortgage', balance_history=[(date(2026, 1, 1), 30000000)]),
             Account(4, 'Card', 'credit_card', balance_history=[(date(2026, 1, 1), 120000)])]
    snap = snapshot(accts, date(2026, 6, 1))
    assert snap.total_assets == 40500000
    assert snap.total_liabilities == 30120000
    assert snap.net_worth == 10380000


def test_amortization_and_savings_math():
    plan = amortize(10000, 12.0, 500, date(2026, 1, 1))
    assert plan.months == 23 and plan.total_interest_cents > 0
    assert required_monthly(0, 12000, 12, 0.0) == pytest.approx(1000)
    assert future_value(1000, 0, 12.0, 12) == pytest.approx(1126.83, rel=1e-3)


# --------------------------------------------------------------------------- tax
def test_tax_brackets_and_rmds():
    tax_cfg = merged(None)['tax']
    single = compute_tax(tax_cfg, 'single', 100000)
    assert 10000 < single.federal_ordinary < 15000
    assert single.marginal_rate_pct == 22
    assert compute_tax(tax_cfg, 'married_joint', 100000).federal_ordinary < single.federal_ordinary
    assert rmd_start_age(1955) == 73 and rmd_start_age(1965) == 75
    assert rmd_amount(80, 1_000_000, 1950) == pytest.approx(1_000_000 / 20.2, rel=1e-3)
    assert social_security_benefit(2000, 70) == pytest.approx(2480)
    assert social_security_benefit(2000, 62) == pytest.approx(1400)


# --------------------------------------------------------------------------- retirement
def plan(**changes) -> PlanInputs:
    base = dict(year=2026, people=[Person('Alex', 40, 1986, 62, 92, 150000, 3.0, 3000, 67, contrib_pct=10,
                                          employer_match_pct=50, employer_match_limit_pct=6),
                                   Person('Sam', 38, 1988, 62, 94, 90000, 3.0, 2200, 67, contrib_pct=6)],
                filing_status='married_joint', state='CO', retirement_state='CO',
                balances={'taxable': 120000, 'traditional': 350000, 'roth': 60000, 'hsa': 15000},
                taxable_savings_annual=12000, current_expenses_annual=110000, housing_expenses_annual=36000,
                healthcare_expenses_annual=8000, mortgage_payment_annual=30000, mortgage_payoff_year=2045,
                assumptions=merged(None))
    base.update(changes)
    return PlanInputs(**base)


def test_retirement_deterministic_uses_inflation():
    det = deterministic(plan())
    assert det.corpus_required > 0 and det.corpus_at_retirement > 0
    assert det.retirement_price_index > 1.5  # 22 years of inflation
    assert det.corpus_required_today < det.corpus_required
    cheaper = deterministic(plan(current_expenses_annual=80000))
    assert cheaper.corpus_required < det.corpus_required  # spending drives the plan


def test_monte_carlo_is_reproducible_and_survival_monotonic():
    a = monte_carlo(plan(), runs=800, seed=11)
    b = monte_carlo(plan(), runs=800, seed=11)
    assert a.success_rate == b.success_rate
    s = a.survival_by_age
    assert s[85] >= s[90] >= s[95] >= s[100]
    assert 0 <= a.success_rate <= 100


def test_stress_tests_and_corrective_actions():
    results = stress_test(plan(current_expenses_annual=150000), ['market_drop_40', 'retire_5_early'], runs=400)
    assert {r.key for r in results} == {'market_drop_40', 'retire_5_early'}
    worse = next(r for r in results if r.key == 'retire_5_early')
    assert worse.success_rate <= worse.baseline_success
    if worse.success_rate < 80:
        assert worse.corrective_actions


def test_withdrawal_sequencing_and_social_security():
    seq = withdrawal_sequencing(plan())
    assert {s.strategy for s in seq} == {'conventional', 'bracket_fill', 'proportional'}
    options = social_security_options(plan().people[0])
    assert [o['claim_age'] for o in options] == [62, 65, 67, 70]
    assert sum(o['best'] for o in options) == 1


def test_what_if_vehicle_reduces_cash_flow():
    result = what_if(plan(), 'buy_car', {'price': 50000}, runs=300)
    assert result.monthly_cashflow_change < 0
    assert result.retirement_success_after <= result.retirement_success_before + 1
    assert result.verdict


# --------------------------------------------------------------------------- goals, risk, health
def test_goal_probability_bounds():
    assert goal_probability(0, 1000, 12000, 12, 0.0, 0.0) == pytest.approx(100.0)
    assert goal_probability(0, 100, 12000, 12, 0.0, 0.0) == pytest.approx(0.0)


def test_emergency_months_rules():
    months, why = recommended_emergency_months(earners=1, dependents=2, income_variability='variable', homeowner=True)
    assert months > 6 and why
    assert recommended_emergency_months(earners=2, dependents=0, override=4)[0] == 4


def test_health_score_renormalizes_missing_inputs():
    score, parts = health_score({'savings_rate': 20, 'emergency_months_ratio': 1.0})
    assert score == 100 and set(parts) == {'savings_rate', 'emergency_fund'}
    assert health_score({})[0] == 0


def test_month_label():
    from finance_app.engine.budget import month_label
    assert month_label('2026-12') == 'Dec 2026'
    assert month_label('2025-01') == 'Jan 2025'
    assert month_label('*') == '*'


def test_breakdowns_add_up_to_the_figures(demo):
    from finance_app.services.provenance import breakdown
    for s in demo.complete_summaries[-6:]:
        assert breakdown(demo, 'income', month=s.month).total_cents == s.income_cents
        assert breakdown(demo, 'expenses', month=s.month).total_cents == s.expense_cents
        assert breakdown(demo, 'savings', month=s.month).total_cents == s.savings_contrib_cents
        assert breakdown(demo, 'net', month=s.month).total_cents == s.net_cents
        for row in demo.budget_report(s.month).rows:
            if row.actual_cents:
                assert breakdown(demo, 'category', month=s.month, category=row.category).total_cents == row.actual_cents
