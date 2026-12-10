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

"""Household profile schema (Module 1) and helpers."""
from __future__ import annotations

import copy
import uuid
from datetime import date

MEMBER_DEFAULTS = {
    'name': '', 'relationship': 'self', 'date_of_birth': None, 'employer': '', 'occupation': '',
    'gross_salary': 0.0, 'net_salary': 0.0, 'salary_growth_pct': 3.0, 'annual_bonus': 0.0,
    'retirement_age': 65, 'life_expectancy': 92,
    'ss_monthly_at_fra': 0.0, 'ss_claim_age': 67,
    'pension_annual': 0.0, 'pension_start_age': None, 'pension_cola': False,
    'contrib_pct': 0.0, 'roth_share_pct': 0.0, 'employer_match_pct': 0.0, 'employer_match_limit_pct': 0.0,
    'ira_annual': 0.0, 'hsa_annual': 0.0, 'has_hdhp': False, 'dependent': False,
}

DEFAULT_PROFILE = {
    'household_name': 'My Household',
    'marital_status': 'single',             # single | married | partnered | divorced | widowed
    'filing_status': 'single',              # single | married_joint | married_separate | head_of_household
    'country': 'US', 'state': '', 'city': '',
    'risk_tolerance': 'moderate',           # conservative | moderate | aggressive
    'income_variability': 'stable',         # stable | variable
    'lifestyle_current': 'comfortable',     # frugal | comfortable | affluent
    'retirement_lifestyle': 'similar',      # leaner | similar | richer
    'retirement_expense_pct': 80,
    'retirement_state': '',
    'retirement_location': '',
    'extra_retirement_travel': 0,
    'other_retirement_income': 0,
    'retirement_expenses_override': None,   # annual, today's dollars
    'annual_taxable_savings_override': None,
    'savings_target_pct': 20,
    'glide_path': True,
    'objectives': {'short_term': '', 'medium_term': '', 'long_term': ''},
    'members': [],
    'walkthrough_done': False,
}


def normalized(profile: dict | None) -> dict:
    result = copy.deepcopy(DEFAULT_PROFILE)
    for key, value in (profile or {}).items():
        if key == 'objectives' and isinstance(value, dict):
            result['objectives'].update(value)
        elif key != 'members':
            result[key] = value
    members = []
    for member in (profile or {}).get('members', []):
        merged = dict(MEMBER_DEFAULTS)
        merged.update({k: v for k, v in member.items() if v is not None or k in ('pension_start_age', 'date_of_birth')})
        merged.setdefault('id', member.get('id') or uuid.uuid4().hex[:8])
        if not merged.get('id'):
            merged['id'] = uuid.uuid4().hex[:8]
        members.append(merged)
    result['members'] = members
    return result


def age_of(member: dict, today: date | None = None) -> int | None:
    dob = member.get('date_of_birth')
    if not dob:
        return member.get('age')
    born = date.fromisoformat(str(dob)[:10])
    today = today or date.today()
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def adults(profile: dict) -> list[dict]:
    members = profile.get('members', [])
    chosen = [m for m in members if m.get('relationship') in ('self', 'spouse', 'partner')]
    chosen.sort(key=lambda m: 0 if m.get('relationship') == 'self' else 1)
    return chosen


def dependents(profile: dict) -> list[dict]:
    return [m for m in profile.get('members', []) if m.get('relationship') in ('child', 'dependent', 'parent')
            or m.get('dependent')]


def is_complete(profile: dict) -> bool:
    primary = next((m for m in profile.get('members', []) if m.get('relationship') == 'self'), None)
    return bool(primary and primary.get('date_of_birth') and primary.get('retirement_age'))
