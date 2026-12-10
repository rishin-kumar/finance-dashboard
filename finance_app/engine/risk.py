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

"""Emergency fund, job-loss preparedness, insurance gaps and estate checklist."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date


@dataclass
class EmergencyFundStatus:
    essential_monthly_cents: int
    recommended_months: int
    target_cents: int
    current_cents: int
    months_covered: float
    gap_cents: int
    rationale: list[str] = field(default_factory=list)

    @property
    def adequate(self) -> bool:
        return self.current_cents >= self.target_cents


def recommended_emergency_months(*, earners: int, dependents: int, income_variability: str = 'stable',
                                 homeowner: bool = False, override: int = 0, base: int = 6) -> tuple[int, list[str]]:
    if override:
        return override, [f'You set a target of {override} months.']
    months = base
    why = [f'Baseline of {base} months of essential expenses.']
    if earners >= 2:
        months -= 1
        why.append('Two incomes reduce the chance of losing all income at once (-1 month).')
    if earners <= 1 and dependents:
        months += 3
        why.append('Single income supporting dependents (+3 months).')
    elif dependents:
        months += 1
        why.append('Dependents (+1 month).')
    if income_variability != 'stable':
        months += 3
        why.append('Variable or self-employment income (+3 months).')
    if homeowner:
        months += 1
        why.append('Homeowners face lumpy repair costs (+1 month).')
    months = max(3, min(12, months))
    return months, why


def emergency_fund(essential_monthly_cents: int, liquid_cents: int, months: int, rationale: list[str]) -> EmergencyFundStatus:
    target = essential_monthly_cents * months
    covered = liquid_cents / essential_monthly_cents if essential_monthly_cents else 0.0
    return EmergencyFundStatus(essential_monthly_cents, months, target, liquid_cents, round(covered, 1),
                               max(0, target - liquid_cents), rationale)


@dataclass
class InsuranceGap:
    policy_type: str
    severity: str        # critical | warning | info
    message: str
    recommended_coverage: float | None = None


INSURANCE_TYPES = ['health', 'life', 'disability', 'homeowners', 'renters', 'auto', 'umbrella', 'long_term_care']


def insurance_gaps(policies: list[dict], *, members: list[dict], annual_income: float, total_debt: float,
                   net_worth: float, owns_home: bool, owns_vehicle: bool, dependents: int, years_to_support: int,
                   education_need: float, liquid_assets: float, today: date) -> list[InsuranceGap]:
    gaps: list[InsuranceGap] = []
    by_type: dict[str, list[dict]] = {}
    for policy in policies:
        by_type.setdefault(policy['policy_type'], []).append(policy)
    coverage = {k: sum((p.get('coverage_cents') or 0) / 100 for p in v) for k, v in by_type.items()}
    if 'health' not in by_type:
        gaps.append(InsuranceGap('health', 'critical', 'No health insurance recorded. Medical bills are a leading '
                                 'cause of financial hardship.'))
    earners = [m for m in members if (m.get('gross_salary') or 0) > 0]
    if dependents or len(members) > 1:
        # DIME-style estimate: debts + income replacement until dependents are independent + education - liquid assets.
        need = total_debt + annual_income * max(years_to_support, 10 if dependents else 5) + education_need - liquid_assets
        need = max(0.0, need)
        have = coverage.get('life', 0.0)
        if have < need * 0.8:
            gaps.append(InsuranceGap('life', 'critical' if dependents else 'warning',
                                     f'Estimated life insurance need about ${need:,.0f} (debts + income replacement + '
                                     f'education - liquid assets); you have ${have:,.0f}.', need))
    if earners:
        have = coverage.get('disability', 0.0)
        target = annual_income * 0.6
        if have < target * 0.8:
            gaps.append(InsuranceGap('disability', 'warning',
                                     f'Long-term disability coverage should replace ~60% of income (${target:,.0f}/yr); '
                                     f'recorded coverage ${have:,.0f}/yr. Check your employer plan.', target))
    if owns_home and 'homeowners' not in by_type:
        gaps.append(InsuranceGap('homeowners', 'critical', 'You own a home but no homeowners policy is recorded.'))
    if not owns_home and 'renters' not in by_type and 'homeowners' not in by_type:
        gaps.append(InsuranceGap('renters', 'info', 'Renters insurance is inexpensive and covers belongings and liability.'))
    if owns_vehicle and 'auto' not in by_type:
        gaps.append(InsuranceGap('auto', 'critical', 'You own a vehicle but no auto policy is recorded.'))
    if net_worth > 500000 and 'umbrella' not in by_type:
        gaps.append(InsuranceGap('umbrella', 'warning', f'With net worth around ${net_worth:,.0f}, an umbrella liability '
                                 'policy (often $1M+ for a few hundred dollars a year) protects against lawsuits.',
                                 max(1000000.0, round(net_worth, -5))))
    oldest = max((m.get('age') or 0 for m in members), default=0)
    if oldest >= 50 and 'long_term_care' not in by_type:
        gaps.append(InsuranceGap('long_term_care', 'info', 'Consider long-term care coverage or a plan to self-fund; '
                                 'care can cost $100,000+ per year.'))
    for policy in policies:
        renewal = policy.get('renewal_date')
        if renewal:
            when = date.fromisoformat(renewal)
            days = (when - today).days
            if 0 <= days <= 45:
                gaps.append(InsuranceGap(policy['policy_type'], 'info',
                                         f'{policy["policy_type"].replace("_", " ").title()} policy with '
                                         f'{policy.get("provider") or "your insurer"} renews on {when:%b %d, %Y}.'))
    return gaps


ESTATE_ITEMS = [
    ('Will', 'Directs how your assets pass and names guardians for minor children.'),
    ('Revocable living trust', 'Avoids probate and keeps affairs private; optional for many households.'),
    ('Irrevocable trust', 'For estate-tax, asset-protection or special-needs planning (if applicable).'),
    ('Financial power of attorney', 'Lets someone manage your finances if you cannot.'),
    ('Healthcare power of attorney', 'Names who makes medical decisions if you cannot.'),
    ('Living will / advance directive', 'Records your end-of-life care wishes.'),
    ('Beneficiary designations: retirement accounts', 'Override your will; review after life events.'),
    ('Beneficiary designations: life insurance', 'Confirm primary and contingent beneficiaries.'),
    ('Account ownership & titling (joint/TOD/POD)', 'Determines what passes outside probate.'),
    ('Guardianship for minor children', 'Usually named in the will.'),
    ('Letter of instruction & account inventory', 'Where accounts and documents are, passwords via a password manager.'),
    ('Digital assets plan', 'Access to email, photos and online accounts.'),
    ('Inheritance plan', 'How and when heirs receive assets; consider trusts for young heirs.'),
]
REVIEW_EVERY_YEARS = 3


@dataclass
class EstateReminder:
    item: str
    message: str
    severity: str


def estate_reminders(items: list[dict], today: date, *, net_worth: float, state: str | None, exemption: float,
                     estate_tax_states: list[str], has_children: bool) -> list[EstateReminder]:
    by_name = {i['item']: i for i in items}
    reminders: list[EstateReminder] = []
    for name, _ in ESTATE_ITEMS:
        record = by_name.get(name, {'status': 'missing'})
        status = record.get('status') or 'missing'
        if status == 'not_applicable':
            continue
        essential = name in ('Will', 'Financial power of attorney', 'Healthcare power of attorney',
                             'Beneficiary designations: retirement accounts') or (has_children and 'Guardianship' in name)
        if status in ('missing', 'in_progress'):
            if essential:
                reminders.append(EstateReminder(name, f'{name}: {"not started" if status == "missing" else "in progress"}.',
                                                'warning'))
            continue
        reviewed = record.get('last_reviewed')
        if reviewed:
            age_years = (today - date.fromisoformat(reviewed)).days / 365.25
            if age_years >= REVIEW_EVERY_YEARS:
                reminders.append(EstateReminder(name, f'{name} last reviewed {age_years:.0f} years ago; review it '
                                                '(and after marriage, divorce, births, deaths or moves).', 'info'))
        elif 'Beneficiary' in name:
            reminders.append(EstateReminder(name, f'{name}: record when you last reviewed it.', 'info'))
    if net_worth > exemption * 0.8:
        reminders.append(EstateReminder('Estate tax', f'Net worth (${net_worth:,.0f}) is approaching the federal estate-tax '
                                        f'exemption (${exemption:,.0f} per person). Consult an estate attorney.', 'warning'))
    if state and state.upper() in estate_tax_states and net_worth > 1000000:
        reminders.append(EstateReminder('State estate tax', f'{state.upper()} has its own estate or inheritance tax with a '
                                        'much lower threshold than the federal one.', 'info'))
    return reminders
