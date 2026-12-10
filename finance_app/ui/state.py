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

"""Process-wide application state.

This is a single-user desktop app (one native window), so the unlocked store
lives here. A random session token ties the window's storage to the unlock, so a
stale window (or anything else connecting to the local port) sees a locked app.
"""
from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field
from datetime import date

from nicegui import app

from .. import netguard
from ..config import DataPaths
from ..services.analytics import Analytics, get_analytics
from ..storage.db import Store
from ..storage.vault import Vault


@dataclass
class AppState:
    paths: DataPaths | None = None
    vault: Vault | None = None
    store: Store | None = None
    session: str | None = None
    last_activity: float = field(default_factory=time.monotonic)
    demo: bool = False
    claude: object | None = None        # ClaudeAdvisor for the current conversation
    local_chat: list = field(default_factory=list)
    scan_running: bool = False
    pending_recovery_key: str | None = None
    today_override: date | None = None

    # ---- session -----------------------------------------------------
    def logged_in(self) -> bool:
        return bool(self.store and self.session and app.storage.user.get('session') == self.session)

    def login(self, store: Store) -> None:
        self.store = store
        self.session = secrets.token_urlsafe(32)
        app.storage.user['session'] = self.session
        self.last_activity = time.monotonic()
        self.apply_offline_setting()

    def apply_offline_setting(self) -> None:
        """Offline unless the signed-in owner has turned offline mode off."""
        netguard.set_offline(self.store is None or self.store.get_setting('offline_mode') is not False)

    def lock(self) -> None:
        if self.store is not None:
            try:
                self.store.audit(self.store.conn, 'lock', 'session')
                self.store.conn.commit()
                self.store.close()
            except Exception:
                pass
        self.store = None
        self.session = None
        netguard.set_offline(True)          # locked = nothing may connect
        self.claude = None
        self.local_chat = []
        try:
            app.storage.user.pop('session', None)
        except RuntimeError:
            pass  # no page context (shutdown, idle timer): clearing self.session already locks every window

    def touch(self) -> None:
        self.last_activity = time.monotonic()

    def idle_minutes(self) -> float:
        return (time.monotonic() - self.last_activity) / 60

    # ---- data --------------------------------------------------------
    def analytics(self) -> Analytics:
        assert self.store is not None
        return get_analytics(self.store, self.today_override)

    @property
    def role(self) -> str:
        return self.store.role if self.store else 'viewer'

    def can(self, needed: str) -> bool:
        from ..storage.vault import role_allows
        return bool(self.store) and role_allows(self.store.role, needed)


state = AppState()
