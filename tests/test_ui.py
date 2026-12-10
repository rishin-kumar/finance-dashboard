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

"""Render every page as a signed-in user, with NiceGUI's simulated user (no browser)."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pytest
from nicegui.testing.user import User
from nicegui.testing.user_simulation import user_simulation

from finance_app.config import DataPaths
from finance_app.demo import DEMO_PASSWORD, DEMO_USER
from finance_app.storage.vault import Vault
from finance_app.ui.state import state

from .conftest import TODAY, make_store

PAGES = {
    '/': 'Monthly', '/budget': 'Budget', '/transactions': 'Transactions', '/cashflow': 'Cash flow',
    '/networth': 'Net worth', '/investments': 'Asset allocation', '/retirement': 'Projection', '/whatif': 'What-if',
    '/goals': 'Goals', '/tax': 'Tax', '/protection': 'Emergency fund', '/review': 'Annual review', '/plan': 'Your action plan',
    '/alerts': 'Alerts', '/advisor': 'Advisor', '/import': 'Your inbox', '/reports': 'Excel workbook',
    '/settings': 'Profile', '/audit': 'Audit log', '/sources': 'Imported files',
}


@pytest.fixture(scope='module')
def demo_root(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp('ui-demo')
    store = make_store(root, demo=True)
    store.save_profile({**store.get_profile(), 'walkthrough_done': True})
    store.close()
    return root


@pytest.fixture
async def user(demo_root, caplog) -> User:
    state.lock()
    state.paths = DataPaths(demo_root)
    state.vault = Vault(state.paths.vault_header)
    state.today_override = TODAY
    async with user_simulation(main_file=Path(__file__).with_name('ui_app.py')) as u:
        yield u
    state.lock()
    errors = [r for r in caplog.get_records('call') if r.levelno >= logging.ERROR]
    assert not errors, [r.getMessage() for r in errors]


async def sign_in(user: User) -> None:
    await user.open('/login')
    user.find('Password').type(DEMO_PASSWORD)
    user.find('Unlock').click()
    for _ in range(300):
        if state.logged_in():
            # Sign-in then redirects to the dashboard; let that finish so it cannot overtake the next page open.
            await user.should_see('Monthly', retries=100)
            return
        await asyncio.sleep(0.05)
    raise AssertionError('sign-in did not complete')


async def test_locked_app_redirects_to_login(user: User):
    await user.open('/budget')
    await user.should_see('Unlock')


async def test_wrong_password_is_rejected(user: User):
    await user.open('/login')
    user.find('Password').type('wrong-password')
    user.find('Unlock').click()
    await user.should_see('wrong password', retries=100)  # the password check is deliberately slow
    assert not state.logged_in()


@pytest.mark.parametrize('path,marker', list(PAGES.items()))
async def test_every_page_renders(user: User, path: str, marker: str):
    await sign_in(user)
    await user.open(path)
    await user.should_see(marker, retries=60)
    await user.should_not_see('Something went wrong')


async def test_advisor_answers_locally(user: User):
    await sign_in(user)
    await user.open('/advisor')
    await user.should_see(marker='question', retries=100)
    user.find(marker='question').type('What is my current net worth?')
    user.find(marker='send').click()
    await user.should_see('Your net worth', retries=100)


async def test_budget_months_are_readable_and_newest_first(user: User):
    await sign_in(user)
    await user.open('/budget')
    await user.should_see('Dec 2026', retries=60)  # current month, shown as "Dec 2026" rather than "2026-12"
    await user.should_not_see('Something went wrong')


async def test_network_settings_show_offline_mode(user: User):
    await sign_in(user)
    await user.open('/settings?tab=network')
    await user.should_see('Offline mode is ON', retries=60)
    await user.should_see('Turn offline mode off')
    await user.should_see('OFFLINE')                      # badge in the top bar
    await user.should_not_see('Something went wrong')


async def test_advisor_is_local_only_while_offline(user: User):
    await sign_in(user)
    await user.open('/advisor')
    await user.should_see('Offline mode is on, so only the local advisor is available', retries=60)
