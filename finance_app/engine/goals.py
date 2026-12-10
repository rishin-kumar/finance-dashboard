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

"""Financial goals: required contribution, projected completion and the
probability of reaching each goal on time (small Monte Carlo)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np

from .networth import months_to_target, required_monthly

GOAL_TYPES = ['retirement', 'net_worth', 'property', 'mortgage_payoff', 'education', 'emergency_fund', 'travel',
              'financial_independence', 'inheritance', 'other']


def default_return_for_horizon(months: int) -> tuple[float, float]:
    """(expected annual return %, volatility %) suited to the goal horizon:
    short goals belong in cash, long goals can hold more stock."""
    years = months / 12
    if years < 2:
        return 3.0, 1.0
    if years < 5:
        return 4.5, 7.0
    if years < 10:
        return 6.0, 11.0
    return 7.0, 15.0


@dataclass
class GoalStatus:
    id: int
    name: str
    goal_type: str
    priority: int
    target_cents: int
    current_cents: int
    remaining_cents: int
    target_date: date | None
    months_left: int | None
    monthly_contribution_cents: int
    required_monthly_cents: int | None
    projected_completion: date | None
    probability_pct: float | None
    on_track: bool
    expected_return_pct: float
    note: str = ''


def _add_months(start: date, months: int) -> date:
    index = start.year * 12 + start.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def goal_probability(current: float, monthly: float, target: float, months: int, annual_return: float,
                     annual_vol: float, runs: int = 2000, seed: int = 7) -> float:
    if months <= 0:
        return 100.0 if current >= target else 0.0
    rng = np.random.default_rng(seed)
    years = months / 12
    steps = max(1, int(round(years)))
    per_step_months = months / steps
    balance = np.full(runs, current)
    mu, sigma = annual_return / 100, annual_vol / 100
    for _ in range(steps):
        growth = rng.normal(mu * per_step_months / 12, sigma * np.sqrt(per_step_months / 12), runs)
        balance = balance * (1 + growth) + monthly * per_step_months * (1 + growth / 2)
    return round(float(np.mean(balance >= target)) * 100, 1)


def evaluate_goal(goal: dict, today: date) -> GoalStatus:
    target = (goal.get('target_cents') or 0) / 100
    current = (goal.get('current_cents') or 0) / 100
    monthly = (goal.get('monthly_contribution_cents') or 0) / 100
    target_date = date.fromisoformat(goal['target_date']) if goal.get('target_date') else None
    months_left = None
    if target_date:
        months_left = max(0, (target_date.year - today.year) * 12 + target_date.month - today.month)
    default_return, vol = default_return_for_horizon(months_left if months_left is not None else 120)
    annual_return = goal.get('expected_return') if goal.get('expected_return') is not None else default_return
    required = required_monthly(current, target, months_left, annual_return) if months_left else None
    months_needed = months_to_target(current, monthly, annual_return, target)
    projected = _add_months(today, months_needed) if months_needed is not None else None
    probability = goal_probability(current, monthly, target, months_left, annual_return, vol) if months_left else None
    on_track = bool(projected and target_date and projected <= target_date) or current >= target
    if current >= target:
        note = 'Goal reached.'
    elif projected is None:
        note = 'At the current contribution this goal is not reached; increase the monthly amount.'
    elif target_date and projected > target_date:
        note = (f'Projected {projected:%b %Y}, after the target date. Contributing '
                f'${required:,.0f}/month would close the gap.' if required else 'Behind schedule.')
    else:
        note = f'On track for {projected:%b %Y}.'
    return GoalStatus(
        id=goal['id'], name=goal['name'], goal_type=goal.get('goal_type') or 'other', priority=goal.get('priority') or 3,
        target_cents=round(target * 100), current_cents=round(current * 100),
        remaining_cents=max(0, round((target - current) * 100)), target_date=target_date, months_left=months_left,
        monthly_contribution_cents=round(monthly * 100),
        required_monthly_cents=round(required * 100) if required is not None else None,
        projected_completion=projected, probability_pct=probability, on_track=on_track,
        expected_return_pct=annual_return, note=note)
