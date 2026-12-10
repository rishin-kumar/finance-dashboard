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

"""Default planning assumptions. Every value is user-editable in the app
(Settings > Assumptions) or via ``Inbox/Manual Data/assumptions.yaml``, and
each saved change creates a new version, so past projections stay reproducible.

These are illustrative planning assumptions, NOT guaranteed forecasts.
Tax figures are for tax year 2026 as published by the IRS (Rev. Proc. 2025-32
and Notice 2025-67) and must be reviewed every year: tax law changes.
"""
from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

ASSUMPTIONS_VERSION = '2026.1'

DEFAULT_ASSUMPTIONS: dict[str, Any] = {
    'version': ASSUMPTIONS_VERSION,
    'tax_year': 2026,
    'inflation': {                      # annual, percent
        'general': 2.75,
        'healthcare': 5.0,
        'housing': 3.0,                 # housing and property tax
        'education': 4.5,
        'lifestyle': 3.0,               # travel and discretionary
        'volatility': 1.2,              # std-dev of general inflation, Monte Carlo
    },
    'returns': {                        # nominal annual, percent; std-dev drives Monte Carlo
        'scenarios': {
            'conservative': {'stocks': 5.5, 'bonds': 3.5, 'cash': 2.5},
            'moderate': {'stocks': 7.0, 'bonds': 4.25, 'cash': 3.0},
            'optimistic': {'stocks': 8.5, 'bonds': 5.0, 'cash': 3.5},
        },
        'selected_scenario': 'moderate',
        'volatility': {'stocks': 17.0, 'bonds': 6.0, 'cash': 1.0},
        'correlation_stocks_bonds': 0.1,
        'fat_tails_dof': 5,             # Student-t degrees of freedom for stock returns
        'portfolio_fee_pct': 0.25,      # advisory + fund fees, annual
    },
    'retirement': {
        'safe_withdrawal_rate_pct': 4.0,
        'withdrawal_strategy': 'inflation_adjusted',   # fixed | inflation_adjusted | percentage | guardrails
        'percentage_withdrawal_pct': 4.0,
        'guardrail_band_pct': 20.0,
        'guardrail_adjust_pct': 10.0,
        'plan_to_age': 95,
        'medicare_age': 65,
        'healthcare_pre_medicare_per_person': 9000,    # today's dollars per year
        'healthcare_medicare_per_person': 6500,        # premiums + out-of-pocket, today's dollars
        'unexpected_expense_probability_pct': 8.0,     # chance per year of a shock
        'unexpected_expense_amount': 15000,            # today's dollars
        'success_threshold_pct': 80.0,                 # "on track" if Monte Carlo success >= this
        'social_security_fra': 67,
        'social_security_cola_follows_inflation': True,
        'use_stochastic_longevity': True,
    },
    'tax': {
        'federal_brackets': {
            'single': [[12400, 10], [50400, 12], [105700, 22], [201775, 24], [256225, 32], [640600, 35], [None, 37]],
            'married_joint': [[24800, 10], [100800, 12], [211400, 22], [403550, 24], [512450, 32], [768700, 35], [None, 37]],
            'head_of_household': [[17700, 10], [67450, 12], [105700, 22], [201750, 24], [256200, 32], [640600, 35], [None, 37]],
        },
        'standard_deduction': {'single': 16100, 'married_joint': 32200, 'head_of_household': 24150},
        'ltcg_brackets': {
            'single': [[49450, 0], [545500, 15], [None, 20]],
            'married_joint': [[98900, 0], [613700, 15], [None, 20]],
            'head_of_household': [[66200, 0], [579600, 15], [None, 20]],
        },
        'niit_rate': 3.8,
        'niit_threshold': {'single': 200000, 'married_joint': 250000, 'head_of_household': 200000},
        'state_rate_pct': None,                    # None = use the state table below
        'state_effective_rates': {                 # rough effective rates; override with your own
            'AK': 0, 'FL': 0, 'NV': 0, 'NH': 0, 'SD': 0, 'TN': 0, 'TX': 0, 'WA': 0, 'WY': 0,
            'CA': 6.0, 'NY': 5.5, 'NJ': 5.0, 'OR': 7.5, 'MN': 6.0, 'MA': 5.0, 'IL': 4.95, 'PA': 3.07,
            'NC': 4.25, 'GA': 5.19, 'AZ': 2.5, 'CO': 4.4, 'UT': 4.5, 'IN': 3.0, 'MI': 4.25, 'OH': 2.75,
            'VA': 5.0, 'MD': 5.0, 'WI': 5.0, 'CT': 5.0, 'DEFAULT': 4.5,
        },
        'fica_ss_rate': 6.2, 'fica_ss_wage_base': 184500, 'fica_medicare_rate': 1.45,
        'limits': {
            '401k_employee': 24500, '401k_catchup_50': 8000, '401k_catchup_60_63': 11250,
            'ira': 7500, 'ira_catchup_50': 1100, 'hsa_self': 4400, 'hsa_family': 8750, 'hsa_catchup_55': 1000,
            'total_401k_annual_additions': 72000,
        },
        'roth_ira_phaseout': {'single': [153000, 168000], 'married_joint': [242000, 252000]},
        'rmd_start_age': {'born_1951_1959': 73, 'born_1960_or_later': 75},
        'retirement_effective_tax_override_pct': None,
        'estate_exemption_per_person': 15000000,
        'states_with_estate_tax': ['CT', 'DC', 'HI', 'IL', 'ME', 'MD', 'MA', 'MN', 'NY', 'OR', 'RI', 'VT', 'WA'],
    },
    'income': {'salary_growth_pct': 3.0},
    'emergency_fund': {'base_months': 6},
    'monte_carlo': {'runs': 5000, 'seed': 20260101},
    'benchmarks': {
        # Population benchmarks: clearly NOT personalized recommendations.
        'source_net_worth': 'Federal Reserve Survey of Consumer Finances 2022, median net worth by age of head of household',
        'median_net_worth_by_age': [[35, 39000], [45, 135600], [55, 247200], [65, 364500], [75, 409900], [200, 335600]],
        'source_savings_multiple': 'Common industry rule of thumb (retirement savings as a multiple of salary)',
        'savings_multiple_by_age': [[30, 1], [35, 2], [40, 3], [45, 4], [50, 6], [55, 7], [60, 8], [67, 10]],
        'source_savings_rate': 'U.S. Bureau of Economic Analysis personal saving rate, recent typical range',
        'us_personal_saving_rate_pct': 4.5,
        'portfolio_benchmark': {'stocks': 'Total US + international stock market', 'bonds': 'US aggregate bond market'},
    },
}


def merged(user: dict | None) -> dict:
    """Deep-merge user overrides onto the defaults."""
    result = copy.deepcopy(DEFAULT_ASSUMPTIONS)

    def _merge(base: dict, override: dict) -> None:
        for key, value in override.items():
            if isinstance(value, dict) and isinstance(base.get(key), dict):
                _merge(base[key], value)
            else:
                base[key] = value
    if user:
        _merge(result, user)
    return result


def fingerprint(obj: Any) -> str:
    """Stable hash of inputs: recorded with every forecast for reproducibility."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


def scenario_returns(assumptions: dict, scenario: str | None = None) -> dict[str, float]:
    returns = assumptions['returns']
    return returns['scenarios'][scenario or returns['selected_scenario']]


def state_tax_rate(assumptions: dict, state: str | None) -> float:
    tax = assumptions['tax']
    if tax.get('state_rate_pct') is not None:
        return float(tax['state_rate_pct'])
    rates = tax['state_effective_rates']
    return float(rates.get((state or '').upper(), rates['DEFAULT']))
