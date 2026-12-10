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

"""Example files written to ``FinanceData/Templates``. Copy one into
``Inbox/Manual Data``, edit it, and scan."""
from __future__ import annotations

from ..config import DataPaths

HOUSEHOLD_TEMPLATE = """\
# Household profile and manual data for Finance Command Center.
# Copy this file into Inbox/Manual Data, edit it, then press "Scan inbox".
# Every section is optional; re-importing updates existing items (matched by name).
# Amounts are in dollars. Dates are YYYY-MM-DD.

profile:
  household_name: My Household
  marital_status: married          # single | married | partnered | divorced | widowed
  filing_status: married_joint     # single | married_joint | married_separate | head_of_household
  state: CA                        # two-letter state for tax estimates
  risk_tolerance: moderate         # conservative | moderate | aggressive
  income_variability: stable       # stable | variable (variable raises the emergency-fund target)
  retirement_expense_pct: 80       # retirement spending as % of today's spending
  retirement_state: CA             # where you plan to retire (state tax)
  extra_retirement_travel: 5000    # extra yearly travel budget in retirement, today's dollars
  savings_target_pct: 20
  objectives:
    short_term: Build a 6-month emergency fund
    medium_term: Buy a home
    long_term: Retire at 62
  members:
    - name: Alex
      relationship: self           # self | spouse | partner | child | dependent | parent
      date_of_birth: 1985-04-12
      employer: Example Corp       # used to recognize paychecks
      gross_salary: 120000
      annual_bonus: 8000
      salary_growth_pct: 3
      retirement_age: 62
      life_expectancy: 92
      ss_monthly_at_fra: 2900      # from your Social Security statement (ssa.gov), today's dollars
      ss_claim_age: 67
      contrib_pct: 10              # % of salary into your 401(k)/403(b)
      roth_share_pct: 0            # share of that going to Roth 401(k)
      employer_match_pct: 50       # employer matches 50% ...
      employer_match_limit_pct: 6  # ... of the first 6% of salary
      ira_annual: 0
      hsa_annual: 0
      has_hdhp: false
    - name: Jordan
      relationship: spouse
      date_of_birth: 1987-09-30
      gross_salary: 85000
      retirement_age: 62
      ss_monthly_at_fra: 2300
    - name: Sam
      relationship: child
      date_of_birth: 2018-05-01

# Accounts that have no statements (home, car, loans, accounts you only know the balance of).
# Statement-based accounts are created automatically when you import their files.
accounts:
  - name: Primary home
    type: real_estate              # see the list of account types in README.md
    value: 650000
    as_of: 2026-01-01
  - name: Mortgage
    type: mortgage
    balance: 410000                # amount owed
    interest_rate: 6.25
    monthly_payment: 2700
  - name: Car
    type: vehicle
    value: 22000
  - name: Work 401(k)
    type: 401k
    owner: Alex
    balance: 185000
    employer_match_pct: 50
    employer_match_limit_pct: 6
    history:                       # optional past values, for the net-worth chart
      - {date: 2025-01-01, balance: 150000}

budgets:
  default:                         # applies to every month
    Food and Dining > Groceries: 800
    Food and Dining > Restaurants: 300
    Transportation > Fuel: 200
    Family and Lifestyle > Shopping: 300
    Family and Lifestyle > Subscriptions: 60
    Housing > Utilities: 350
  2026-12:                         # override for a specific month
    Family and Lifestyle > Shopping: 900

goals:
  - name: Emergency fund
    type: emergency_fund           # emergency_fund | property | mortgage_payoff | education | travel | retirement | net_worth | financial_independence | inheritance | other
    target: 30000
    current: 12000
    target_date: 2027-12-31
    monthly_contribution: 600
    priority: 1                    # 1 = highest

insurance:
  - type: life                     # health | life | disability | homeowners | renters | auto | umbrella | long_term_care
    provider: Example Life
    insured: Alex
    coverage: 1000000
    premium: 650                   # per premium_frequency
    premium_frequency: annual
    beneficiaries: [Jordan]
    renewal_date: 2027-03-01

estate:
  - item: Will                     # see the Estate checklist page for all items
    status: complete               # complete | in_progress | missing
    last_reviewed: 2024-06-01
    location: Home safe

# Optional: override planning assumptions (saved as a new assumptions version).
# assumptions:
#   inflation: {general: 3.0, healthcare: 5.5}
#   returns: {selected_scenario: conservative}
#   retirement: {plan_to_age: 97}
"""

BUDGETS_CSV = """\
Category,Amount,Month
Food and Dining > Groceries,800,
Food and Dining > Restaurants,300,
Housing > Utilities,350,
Family and Lifestyle > Shopping,900,2026-12
"""

BALANCES_CSV = """\
Account,Type,Balance,Date
Primary home,real_estate,650000,2026-01-01
Car,vehicle,22000,2026-01-01
Mortgage,mortgage,410000,2026-01-01
"""

TEMPLATE_README = """\
TEMPLATES

household-template.yaml  Profile, manual accounts (home, car, loans), budgets, goals, insurance, estate.
budgets-template.csv     Budgets only: Category, Amount, optional Month (YYYY-MM; blank = every month).
balances-template.csv    Balances only: Account, Type, Balance, optional Date.

Copy a file into ../Inbox/Manual Data, edit it, and press "Scan inbox" in the app.
Files here are examples and are never imported from this folder.
"""


def write_templates(paths: DataPaths) -> None:
    paths.templates.mkdir(parents=True, exist_ok=True)
    for name, text in (('household-template.yaml', HOUSEHOLD_TEMPLATE), ('budgets-template.csv', BUDGETS_CSV),
                       ('balances-template.csv', BALANCES_CSV), ('README.txt', TEMPLATE_README)):
        target = paths.templates / name
        if not target.exists():
            target.write_text(text)
