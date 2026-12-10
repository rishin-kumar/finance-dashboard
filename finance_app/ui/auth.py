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

"""Unlock, first-time vault creation and recovery screens."""
from __future__ import annotations

from nicegui import run, ui

from ..ingest.scanner import scan_inbox
from ..storage.db import Store
from ..storage.vault import MIN_PASSWORD_LENGTH, AuthError, Vault, VaultError, validate_password
from .state import state


def _centered_card():
    ui.query('body').classes('bg-gray-100')
    with ui.column().classes('w-full min-h-screen items-center justify-center p-6'):
        card = ui.card().classes('w-full max-w-md p-6 gap-3')
    return card


def _brand(subtitle: str) -> None:
    with ui.row().classes('items-center gap-2'):
        ui.icon('insights', color='primary').classes('text-4xl')
        ui.label('Finance Command Center').classes('text-2xl font-bold')
    ui.label(subtitle).classes('text-gray-500 text-sm')


def _open_store(username: str, password: str, code: str | None):
    """Runs in a worker thread: scrypt is deliberately slow."""
    data_key, record = state.vault.unlock(username, password, code or None)
    store = Store(state.paths, data_key, username, record.role)
    with store.tx('viewer', bump=False) as conn:
        store.audit(conn, 'login', 'session', details={'mfa': bool(record.totp_secret_enc)})
    return store


@ui.page('/login')
async def login_page(locked: str | None = None):
    if state.vault is None or not state.vault.exists:
        ui.navigate.to('/setup')
        return
    if state.logged_in():
        ui.navigate.to('/')
        return
    with _centered_card():
        _brand('Your data stays on this computer, encrypted with your password.')
        if locked:
            ui.label('Locked after inactivity. Sign in again to continue.').classes('text-orange-700 text-sm')
        users = list(state.vault.users)
        username = ui.select(users, value=users[0], label='User').classes('w-full') if len(users) > 1 else \
            ui.input('User', value=users[0]).classes('w-full')
        password = ui.input('Password', password=True, password_toggle_button=True).classes('w-full').props('autofocus')
        code = ui.input('Authenticator code (if 2FA is on)').classes('w-full').props('inputmode=numeric maxlength=6')
        error = ui.label().classes('text-red-600 text-sm')
        button = ui.button('Unlock', icon='lock_open').classes('w-full')

        async def submit():
            error.set_text('')
            if state.vault.requires_totp(username.value) and not (code.value or '').strip():
                error.set_text('Enter the 6-digit code from your authenticator app.')
                return
            button.props('loading')
            try:
                store = await run.io_bound(_open_store, username.value, password.value, (code.value or '').strip())
            except (AuthError, VaultError) as exc:
                error.set_text(str(exc))
                return
            finally:
                button.props(remove='loading')
            state.login(store)
            if store.get_setting('scan_on_startup') and state.can('editor'):
                button.props('loading')
                error.classes(replace='text-gray-500 text-sm').set_text('Checking the inbox for new files…')
                try:
                    result = await run.io_bound(scan_inbox, store, state.paths)
                    if result.imported:
                        ui.notify(f'Imported {len(result.imported)} new file(s) from the inbox.', type='positive')
                    if result.errors:
                        ui.notify(f'{len(result.errors)} file(s) could not be read: see Import & inbox.', type='warning')
                except Exception as exc:  # never block sign-in on an import problem
                    ui.notify(f'Inbox scan failed: {exc}', type='warning')
            ui.navigate.to('/')

        button.on_click(submit)
        password.on('keydown.enter', submit)
        code.on('keydown.enter', submit)
        ui.link('Forgot your password? Use your recovery key', '/recover').classes('text-sm')
        if state.demo:
            ui.label('Demo mode: user "demo", password "Demo-Password-2026!"').classes('text-xs text-orange-700')


@ui.page('/setup')
async def setup_page():
    if state.vault is not None and state.vault.exists:
        ui.navigate.to('/login')
        return
    with _centered_card():
        _brand('Create your private, encrypted vault.')
        ui.markdown(
            'Everything you import is stored **encrypted on this computer** (AES-256). Your password unlocks it; '
            'there is no cloud account and no password reset service, so you will get a **recovery key** to keep '
            'somewhere safe.').classes('text-sm text-gray-700')
        username = ui.input('Your name or username', value='owner').classes('w-full')
        password = ui.input('Password', password=True, password_toggle_button=True).classes('w-full')
        confirm = ui.input('Confirm password', password=True).classes('w-full')
        ui.label(f'At least {MIN_PASSWORD_LENGTH} characters, using 3 of: lowercase, uppercase, digits, symbols.'
                 ).classes('text-xs text-gray-500')
        error = ui.label().classes('text-red-600 text-sm')
        button = ui.button('Create vault', icon='shield').classes('w-full')

    async def create():
        error.set_text('')
        if password.value != confirm.value:
            error.set_text('The passwords do not match.')
            return
        try:
            validate_password(password.value)
        except VaultError as exc:
            error.set_text(str(exc))
            return
        name = (username.value or '').strip() or 'owner'
        button.props('loading')
        vault = Vault(state.paths.vault_header)
        data_key, recovery = await run.io_bound(vault.create, name, password.value)
        state.vault = vault
        store = Store(state.paths, data_key, name, 'owner')
        with store.tx('owner') as conn:
            store.audit(conn, 'create', 'vault', details={'user': name})
        state.login(store)
        show_recovery_key(recovery, then='/?tour=1')

    button.on_click(create)


def show_recovery_key(recovery: str, then: str = '/') -> None:
    with ui.dialog().props('persistent') as dialog, ui.card().classes('max-w-lg p-6 gap-3'):
        ui.label('Save your recovery key').classes('text-xl font-bold')
        ui.label('If you forget your password, this key is the only way to get back into your data. '
                 'Write it down or store it in a password manager. It will not be shown again.').classes('text-sm')
        ui.label(recovery).classes('font-mono text-lg bg-gray-100 rounded p-3 select-all text-center w-full')
        saved = ui.checkbox('I have saved my recovery key somewhere safe')
        go = ui.button('Continue', on_click=lambda: (dialog.close(), ui.navigate.to(then))).classes('w-full')
        go.bind_enabled_from(saved, 'value')
    dialog.open()


@ui.page('/recover')
async def recover_page():
    if state.vault is None or not state.vault.exists:
        ui.navigate.to('/setup')
        return
    with _centered_card():
        _brand('Reset your password with your recovery key.')
        users = list(state.vault.users)
        username = ui.select(users, value=users[0], label='User').classes('w-full')
        key = ui.input('Recovery key (XXXXXX-XXXXXX-…)').classes('w-full font-mono')
        password = ui.input('New password', password=True, password_toggle_button=True).classes('w-full')
        error = ui.label().classes('text-red-600 text-sm')
        button = ui.button('Reset password', icon='key').classes('w-full')
        ui.link('Back to sign in', '/login').classes('text-sm')

    async def submit():
        error.set_text('')
        try:
            validate_password(password.value)
            await run.io_bound(state.vault.recover, (key.value or '').strip(), username.value, password.value)
        except (AuthError, VaultError) as exc:
            error.set_text(str(exc))
            return
        ui.notify('Password reset. Sign in with your new password. Two-factor authentication was turned off; '
                  'turn it back on in Settings.', type='positive', timeout=8000)
        ui.navigate.to('/login')

    button.on_click(submit)
