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

"""Shared fixtures. All data is the fictional demo household; nothing real."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from finance_app.config import DataPaths
from finance_app.demo import DEMO_PASSWORD, DEMO_USER, generate
from finance_app.ingest.scanner import scan_inbox
from finance_app.services.analytics import get_analytics
from finance_app.storage.db import Store
from finance_app.storage.vault import Vault

pytest_plugins = ['nicegui.testing.user_plugin']

TODAY = date(2026, 12, 10)
PASSWORD = 'Test-Password-123'


def make_store(root: Path, demo: bool = False) -> Store:
    paths = DataPaths(root)
    paths.ensure()
    if demo:
        generate(paths, TODAY)
    vault = Vault(paths.vault_header)
    key, _ = vault.create(DEMO_USER if demo else 'tester', DEMO_PASSWORD if demo else PASSWORD)
    store = Store(paths, key, DEMO_USER if demo else 'tester', 'owner')
    if demo:
        scan_inbox(store, paths)
    return store


@pytest.fixture(scope='session')
def demo_store(tmp_path_factory) -> Store:
    """The demo household, imported once per test session. Treat as read-only."""
    return make_store(tmp_path_factory.mktemp('demo'), demo=True)


@pytest.fixture(scope='session')
def demo(demo_store):
    return get_analytics(demo_store, TODAY)


@pytest.fixture
def fresh_store(tmp_path) -> Store:
    return make_store(tmp_path)


@pytest.fixture
def fresh_demo_store(tmp_path) -> Store:
    """A demo household the test may modify."""
    return make_store(tmp_path, demo=True)
