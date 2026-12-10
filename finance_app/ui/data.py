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

"""Import & inbox, Reports & export, Settings and Audit log pages."""
from __future__ import annotations

import copy
import io
import json
from datetime import datetime
from pathlib import Path

from nicegui import run, ui

from .. import netguard
from ..engine.assumptions import DEFAULT_ASSUMPTIONS, merged
from ..ingest import plaid
from ..ingest.scanner import inbox_files, rescan_all, scan_inbox
from ..services import insights, reports
from ..services.analytics import Analytics
from ..services.profile import MEMBER_DEFAULTS, normalized
from ..storage.vault import ROLES, AuthError, Vault, VaultError
from .common import app_page, compute, guard, section, table
from .state import state
from .walkthrough import open_folder


# --------------------------------------------------------------------------- import
@app_page('/import', 'Import & inbox')
def import_page(a: Analytics) -> None:
    paths = state.paths
    with ui.card().classes('w-full p-4').props('flat bordered'):
        ui.label('Your inbox').classes('font-semibold')
        ui.label(str(paths.inbox)).classes('font-mono text-sm select-all')
        ui.label('Drop statements and exports into the matching subfolder (Bank Accounts, Credit Cards, Investments, '
                 'Loans, Manual Data), then scan. Supported: PDF (scanned PDFs via OCR), CSV, Excel (.xlsx), OFX, QFX, '
                 'QIF, and YAML/JSON/CSV in Manual Data.').classes('text-sm text-gray-600')
        pending = inbox_files(paths)
        ui.label(f'{len(pending)} file(s) in the inbox. Files already imported are skipped; a file you edited (same '
                 'name and folder, new content) replaces its earlier version, so removed or changed rows are updated '
                 'too.').classes('text-sm')
        with ui.row().classes('gap-2'):
            scan_button = ui.button('Scan inbox', icon='sync')
            rescan_button = ui.button('Rescan all files…', icon='restart_alt').props('outline')
            ui.button('Open inbox folder', icon='folder_open', on_click=lambda: open_folder(paths.inbox)).props('outline')
            ui.button('Open Templates', icon='description', on_click=lambda: open_folder(paths.templates)).props('flat')
        results = ui.column().classes('w-full gap-1')

    async def run_scan(fn, button) -> None:
        button.props('loading')
        progress = ui.label().classes('text-xs text-gray-500')

        def report(i, n, name):
            progress.set_text(f'Reading {i + 1}/{n}: {name}')
        try:
            result = await run.io_bound(fn, state.store, paths, report)
        except Exception as exc:
            ui.notify(f'Scan failed: {exc}', type='negative')
            return
        finally:
            button.props(remove='loading')
            progress.delete()
        results.clear()
        with results:
            for f in result.files:
                icon = {'imported': ('check_circle', 'green'), 'skipped': ('skip_next', 'grey')}.get(f.status, ('error', 'red'))
                with ui.row().classes('items-start gap-2 no-wrap'):
                    ui.icon(icon[0], color=icon[1])
                    ui.label(f'{f.folder}/{f.name}: {f.message}').classes('text-sm')
            summary = (f'Imported {len(result.imported)} file(s); {result.transfers_matched} transfer pairs matched; '
                       f'{len(result.errors)} error(s).')
            if fn is rescan_all:
                summary += (f' {result.edits_restored} manual change(s) re-applied; '
                            f'{result.accounts_removed} account(s) with no remaining source removed.')
            ui.label(summary).classes('text-sm font-medium')
        if result.imported or fn is rescan_all:
            ui.notify('Import finished. Dashboards are updated.', type='positive')

    async def scan() -> None:
        if guard('editor'):
            await run_scan(scan_inbox, scan_button)

    def confirm_rescan() -> None:
        if not guard('editor'):
            return
        with ui.dialog() as dialog, ui.card().classes('w-[560px]'):
            ui.label('Rescan all files?').classes('text-lg font-semibold')
            ui.markdown(
                'This rebuilds everything that came from files: every transaction, balance and holding is removed '
                'and read again from the files in your inbox'
                + (' (and the encrypted copies of originals that were removed after import)'
                   if state.store.get_setting('remove_originals_after_import') else '') + '.\n\n'
                '- Use it after editing or deleting files, so the dashboards match the files exactly.\n'
                '- **Kept:** accounts and their settings, transactions and balances you typed into the app, bank-'
                'connection data, budgets, goals, category rules, profile and settings. Category changes and notes '
                'you made are re-applied.\n'
                '- Transactions you deleted in the app come back if they are still in a file.\n'
                '- A backup is made first (Settings > Data & backups can restore it).').classes('text-sm')

            async def go() -> None:
                dialog.close()
                await run_scan(rescan_all, rescan_button)
            with ui.row().classes('justify-end w-full'):
                ui.button('Cancel', on_click=dialog.close).props('flat')
                ui.button('Rescan all files', icon='restart_alt', on_click=go)
        dialog.open()
    scan_button.on_click(scan)
    rescan_button.on_click(confirm_rescan)

    with ui.card().classes('w-full p-4').props('flat bordered'):
        ui.label('Add files from elsewhere').classes('font-semibold')
        folder = ui.select(['Bank Accounts', 'Credit Cards', 'Investments', 'Loans', 'Manual Data'], value='Bank Accounts',
                           label='Put uploaded files in').classes('w-64')

        async def handle_upload(e) -> None:
            if not guard('editor'):
                return
            name = Path(e.file.name).name
            data = await e.file.read()
            target = paths.inbox / folder.value / name
            target.write_bytes(data)
            ui.notify(f'Saved {name} to {folder.value}. Press "Scan inbox".')
        ui.upload(on_upload=handle_upload, multiple=True, auto_upload=True,
                  max_file_size=200_000_000).props('accept=".pdf,.csv,.tsv,.xlsx,.xlsm,.ofx,.qfx,.qif,.yaml,.yml,.json"'
                                                   ).classes('w-full')
    section('Statement reconciliation', 'Opening balance + transactions should equal the closing balance.')
    rows = []
    for s in [s for s in state.store.rows('statements', 'id DESC') if not (s['file_type'] or '').startswith('manual')][:200]:
        rows.append({'id': s['id'], 'file': s['file_name'], 'institution': s['institution'] or '',
                     'period': f'{s["period_start"] or ""} → {s["period_end"] or ""}', 'txns': s['txn_count'],
                     'new': s['new_txn_count'], 'dups': s['duplicate_count'],
                     'reconciled': {1: 'yes', 0: 'NO'}.get(s['reconciled'], 'n/a'),
                     'note': s['reconcile_note'] or s['message'] or ''})
    t = table([('file', 'File'), ('institution', 'Institution'), ('period', 'Period'), ('txns', 'Txns', 'right'),
               ('new', 'New', 'right'), ('dups', 'Duplicates skipped', 'right'), ('reconciled', 'Reconciled'),
               ('note', 'Notes')], rows, pagination=15)
    t.add_slot('body-cell-reconciled', '''
        <q-td :props="props"><q-badge :color="props.value === 'yes' ? 'green' : props.value === 'NO' ? 'red' : 'grey'"
          :label="props.value" /></q-td>''')
    ui.link('Every file and what it provided: Data sources →', '/sources').classes('text-sm')
    section('Import history')
    history = state.store.rows('imported_files', 'imported_at DESC')[:300]
    table([('imported_at', 'When'), ('folder', 'Folder'), ('file_name', 'File'), ('status', 'Status'), ('message', 'Result')],
          [{**h, 'id': h['file_hash']} for h in history], row_key='id', pagination=15)
    ui.label('Originals are archived encrypted in the vault. Turn on "Remove originals after import" in Settings > Data '
             'to delete the unencrypted copies from the inbox.').classes('text-xs text-gray-500')
    _connections_summary()


def _connections_summary() -> None:
    connections = state.store.rows('connections')
    if not connections:
        return
    section('Bank connections')
    for c in connections:
        with ui.row().classes('items-center gap-3'):
            ui.label(f'{c["institution"] or "Bank"} (last sync {c["last_sync"] or "never"})').classes('text-sm')

            async def sync(_=None, c=c) -> None:
                try:
                    message = await run.io_bound(plaid.sync_connection, state.store, c)
                    ui.notify(message, type='positive')
                except plaid.PlaidError as exc:
                    ui.notify(str(exc), type='negative')
            ui.button('Sync now', icon='sync', on_click=sync).props('flat dense')


# --------------------------------------------------------------------------- reports
@app_page('/reports', 'Reports & export')
def reports_page(a: Analytics) -> None:
    folder = state.paths.exports
    ui.label(f'Reports are saved to {folder}. Exported files are NOT encrypted: store them carefully and delete them '
             'when no longer needed.').classes('text-sm text-orange-800')
    year_options = sorted({t.date.year for t in a.posted}, reverse=True) or [a.today.year]
    year = ui.select(year_options, value=year_options[0], label='Report year').classes('w-32')

    async def make(kind: str) -> None:
        try:
            if kind == 'excel':
                path = await compute(reports.excel_report, a, folder)
            elif kind == 'pdf':
                path = await compute(reports.pdf_report, a, folder, year.value)
            else:
                path = await compute(reports.full_export, a, folder)
        except Exception as exc:
            ui.notify(f'Export failed: {exc}', type='negative')
            return
        ui.notify(f'Saved {path.name}', type='positive')
        ui.download.file(path)
        open_folder(folder)

    with ui.row().classes('gap-3'):
        ui.button('Excel workbook (all reports)', icon='table_view', on_click=lambda: make('excel'))
        ui.button('PDF annual report', icon='picture_as_pdf', on_click=lambda: make('pdf'))
        ui.button('Export all my data (CSV + JSON)', icon='download', on_click=lambda: make('export')).props('outline')
        ui.button('Open exports folder', icon='folder_open', on_click=lambda: open_folder(folder)).props('flat')
    section('Delete data')
    ui.label('Delete individual transactions on the Transactions page and accounts on Accounts & net worth. To erase '
             'everything (accounts, transactions, statements, goals, archives), use the button below. Users, settings and '
             'the audit log are kept. A backup is made first.').classes('text-sm')

    def wipe() -> None:
        if not guard('owner'):
            return
        with ui.dialog() as dialog, ui.card():
            ui.label('Erase ALL financial data?').classes('text-lg font-semibold text-red-700')
            confirm = ui.input('Type ERASE to confirm')

            def go() -> None:
                if confirm.value != 'ERASE':
                    ui.notify('Type ERASE to confirm.', type='warning')
                    return
                state.store.backup('pre-wipe')
                state.store.wipe_all_data()
                dialog.close()
                ui.notify('All financial data erased.', type='positive')
                ui.navigate.to('/')
            with ui.row():
                ui.button('Cancel', on_click=dialog.close).props('flat')
                ui.button('Erase everything', on_click=go).props('color=red')
        dialog.open()
    ui.button('Erase all financial data…', icon='delete_forever', on_click=wipe).props('outline color=red')


# --------------------------------------------------------------------------- settings
@app_page('/settings', 'Settings')
def settings_page(a: Analytics) -> None:
    query_tab = ui.context.client.request.query_params.get('tab') if ui.context.client.request else None
    with ui.tabs().classes('w-full') as tabs:
        for key, label in (('profile', 'Profile'), ('assumptions', 'Assumptions'), ('alerts', 'Alerts'),
                           ('security', 'Security & users'), ('network', 'Network'), ('data', 'Data & backups'),
                           ('ai', 'AI advisor'), ('banks', 'Bank connections')):
            ui.tab(key, label=label)
    with ui.tab_panels(tabs, value=query_tab or 'profile').classes('w-full bg-transparent'):
        with ui.tab_panel('profile'):
            _profile_tab()
        with ui.tab_panel('assumptions'):
            _assumptions_tab()
        with ui.tab_panel('alerts'):
            _alerts_tab()
        with ui.tab_panel('security'):
            _security_tab()
        with ui.tab_panel('network'):
            _network_tab()
        with ui.tab_panel('data'):
            _data_tab()
        with ui.tab_panel('ai'):
            _ai_tab()
        with ui.tab_panel('banks'):
            _banks_tab()


PROFILE_CHOICES = {
    'marital_status': ['single', 'married', 'partnered', 'divorced', 'widowed'],
    'filing_status': ['single', 'married_joint', 'married_separate', 'head_of_household'],
    'risk_tolerance': ['conservative', 'moderate', 'aggressive'], 'income_variability': ['stable', 'variable'],
    'lifestyle_current': ['frugal', 'comfortable', 'affluent'], 'retirement_lifestyle': ['leaner', 'similar', 'richer'],
    'relationship': ['self', 'spouse', 'partner', 'child', 'dependent', 'parent'],
}
FIELD_LABELS = {
    'ss_monthly_at_fra': 'Social Security at 67 ($/mo, from ssa.gov)', 'ss_claim_age': 'Claim Social Security at',
    'contrib_pct': '401(k) contribution (% of salary)', 'roth_share_pct': 'Share of it to Roth (%)',
    'employer_match_pct': 'Employer match (%)', 'employer_match_limit_pct': 'Match limit (% of salary)',
    'ira_annual': 'IRA contributions ($/yr)', 'hsa_annual': 'HSA contributions ($/yr)', 'has_hdhp': 'High-deductible health plan',
    'pension_annual': "Pension ($/yr, today's $)", 'pension_cola': 'Pension has cost-of-living increases',
    'date_of_birth': 'Date of birth (YYYY-MM-DD)', 'retirement_expense_pct': 'Retirement spending (% of today)',
    'extra_retirement_travel': 'Extra travel in retirement ($/yr)', 'other_retirement_income': 'Other retirement income ($/yr)',
    'retirement_expenses_override': "Retirement spending override ($/yr, today's $)",
    'annual_taxable_savings_override': 'Taxable savings override ($/yr)', 'savings_target_pct': 'Savings-rate target (%)',
    'glide_path': 'Reduce stock share as retirement nears',
}


def _field(container: dict, key: str, value) -> None:
    label = FIELD_LABELS.get(key, key.replace('_', ' ').capitalize())
    if key in PROFILE_CHOICES:
        container[key] = ui.select(PROFILE_CHOICES[key], value=value, label=label)
    elif isinstance(value, bool):
        container[key] = ui.checkbox(label, value=value)
    elif isinstance(value, (int, float)) or key in ('pension_start_age', 'retirement_expenses_override',
                                                     'annual_taxable_savings_override'):
        container[key] = ui.number(label, value=value)
    else:
        container[key] = ui.input(label, value='' if value is None else str(value))


def _profile_tab() -> None:
    profile = normalized(state.store.get_profile())
    household: dict = {}
    with ui.grid(columns=3).classes('w-full gap-3'):
        for key, value in profile.items():
            if key in ('members', 'objectives', 'walkthrough_done', 'country'):
                continue
            _field(household, key, value)
    ui.label('Objectives').classes('font-semibold mt-2')
    objectives = {k: ui.input(k.replace('_', ' ').capitalize(), value=v).classes('w-full')
                  for k, v in profile['objectives'].items()}
    ui.label('Household members').classes('font-semibold mt-2')
    member_forms: list[dict] = []
    members_box = ui.column().classes('w-full gap-2')

    def add_member(member: dict) -> None:
        form: dict = {'_id': member.get('id')}
        with members_box:
            with ui.expansion(f'{member.get("name") or "New member"} ({member.get("relationship")})', value=not member.get('name')
                              ).classes('w-full border rounded') as exp:
                with ui.grid(columns=3).classes('w-full gap-3 p-2'):
                    for key in MEMBER_DEFAULTS:
                        _field(form, key, member.get(key, MEMBER_DEFAULTS[key]))
                ui.button('Remove member', on_click=lambda: (member_forms.remove(form), exp.delete())).props('flat color=red dense')
        member_forms.append(form)

    for m in profile['members']:
        add_member(m)
    ui.button('Add member', icon='person_add', on_click=lambda: add_member(dict(MEMBER_DEFAULTS, relationship='child'))
              ).props('outline')

    def save() -> None:
        if not guard('editor'):
            return
        data = dict(profile)
        for key, el in household.items():
            data[key] = el.value if el.value != '' else None
        data['objectives'] = {k: el.value for k, el in objectives.items()}
        data['members'] = []
        for form in member_forms:
            member = {k: (el.value if el.value != '' else None) for k, el in form.items() if not k.startswith('_')}
            if form.get('_id'):
                member['id'] = form['_id']
            if member.get('name'):
                data['members'].append(member)
        state.store.save_profile(normalized(data))
        ui.notify('Profile saved. Plans and forecasts are updated.', type='positive')
    ui.button('Save profile', icon='save', on_click=save).classes('mt-2')


ASSUMPTION_FORM = [
    ('Inflation (% per year)', [('inflation', 'general', 'General'), ('inflation', 'healthcare', 'Healthcare'),
                                ('inflation', 'housing', 'Housing'), ('inflation', 'education', 'Education'),
                                ('inflation', 'lifestyle', 'Lifestyle')]),
    ('Returns', [('returns', 'portfolio_fee_pct', 'Portfolio fees (%)')]),
    ('Retirement', [('retirement', 'plan_to_age', 'Plan to age'), ('retirement', 'safe_withdrawal_rate_pct', 'Withdrawal rate (%)'),
                    ('retirement', 'healthcare_pre_medicare_per_person', 'Healthcare before 65 ($/person/yr)'),
                    ('retirement', 'healthcare_medicare_per_person', 'Healthcare on Medicare ($/person/yr)'),
                    ('retirement', 'success_threshold_pct', 'Success threshold (%)'),
                    ('retirement', 'guardrail_band_pct', 'Guardrail band (%)')]),
    ('Income', [('income', 'salary_growth_pct', 'Salary growth (%)')]),
]


def _assumptions_tab() -> None:
    stored = state.store.get_assumptions()
    current = merged(stored)
    ui.label('Every save creates a new version; forecasts record which version, model and random seed produced them.'
             ).classes('text-sm text-gray-600')
    edits: dict = {}
    scenario = ui.select(list(current['returns']['scenarios']), value=current['returns']['selected_scenario'],
                         label='Return scenario used for plans').classes('w-64')
    strategy = ui.select(['fixed', 'inflation_adjusted', 'percentage', 'guardrails'],
                         value=current['retirement']['withdrawal_strategy'], label='Withdrawal strategy').classes('w-64')
    for title, fields in ASSUMPTION_FORM:
        ui.label(title).classes('font-semibold mt-2')
        with ui.row().classes('gap-3'):
            for section_key, key, label in fields:
                edits[(section_key, key)] = ui.number(label, value=current[section_key][key]).classes('w-56')
    ui.label('Scenario returns (% per year)').classes('font-semibold mt-2')
    scenario_inputs = {}
    for name, values in current['returns']['scenarios'].items():
        with ui.row().classes('items-center gap-3'):
            ui.label(name.title()).classes('w-28 text-sm')
            for asset in ('stocks', 'bonds', 'cash'):
                scenario_inputs[(name, asset)] = ui.number(asset.title(), value=values[asset]).classes('w-28')
    with ui.expansion('Advanced: all assumptions as JSON (tax brackets, limits, benchmarks…)').classes('w-full'):
        editor = ui.json_editor({'content': {'json': current}}).classes('w-full')

    async def save() -> None:
        if not guard('editor'):
            return
        data = copy.deepcopy(current)
        try:
            raw = await editor.run_editor_method('get')
            if raw and 'json' in raw:
                data = raw['json']
            elif raw and 'text' in raw:
                data = json.loads(raw['text'])
        except Exception:
            pass
        for (section_key, key), el in edits.items():
            if el.value is not None:
                data[section_key][key] = el.value
        for (name, asset), el in scenario_inputs.items():
            if el.value is not None:
                data['returns']['scenarios'][name][asset] = el.value
        data['returns']['selected_scenario'] = scenario.value
        data['retirement']['withdrawal_strategy'] = strategy.value
        state.store.save_assumptions(_diff(DEFAULT_ASSUMPTIONS, data))
        ui.notify('Assumptions saved as a new version.', type='positive')
        ui.navigate.reload()

    with ui.row().classes('gap-2 mt-2'):
        ui.button('Save as new version', icon='save', on_click=save)

        def reset() -> None:
            if guard('editor'):
                state.store.save_assumptions({})
                ui.navigate.reload()
        ui.button('Reset to defaults', on_click=reset).props('flat')
    history = state.store.assumption_history()
    if history:
        ui.label('Versions').classes('font-semibold mt-2')
        table([('id', 'Version'), ('created_at', 'Saved'), ('created_by', 'By')], [dict(r) for r in history], pagination=10)


def _diff(base: dict, data: dict) -> dict:
    """Store only what differs from the defaults (keeps versions small and readable)."""
    out = {}
    for key, value in data.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            sub = _diff(base[key], value)
            if sub:
                out[key] = sub
        elif base.get(key) != value:
            out[key] = value
    return out


def _alerts_tab() -> None:
    settings = state.store.all_settings()
    severity = ui.select({'info': 'Everything (info and up)', 'warning': 'Warnings and critical', 'critical': 'Critical only'},
                         value=settings['alert_min_severity'], label='Show alerts from severity').classes('w-72')
    repeat = ui.number('Remind me again about the same alert after (days)', value=settings['alert_repeat_days'], min=1
                       ).classes('w-96')
    ui.label('Alert types').classes('font-semibold mt-2')
    disabled = set(settings.get('alert_disabled_types') or [])
    boxes = {}
    with ui.grid(columns=2).classes('gap-1'):
        for key, label in insights.ALERT_TYPES.items():
            boxes[key] = ui.checkbox(label, value=key not in disabled)

    def save() -> None:
        if not guard('owner'):
            return
        state.store.set_setting('alert_min_severity', severity.value)
        state.store.set_setting('alert_repeat_days', int(repeat.value or 7))
        state.store.set_setting('alert_disabled_types', [k for k, box in boxes.items() if not box.value])
        ui.notify('Alert preferences saved.', type='positive')
    ui.button('Save', icon='save', on_click=save).classes('mt-2')


def _security_tab() -> None:
    vault: Vault = state.vault
    me = state.store.username
    ui.label('Your account').classes('font-semibold')
    with ui.row().classes('items-end gap-2'):
        old = ui.input('Current password', password=True)
        new = ui.input('New password', password=True)

        async def change() -> None:
            try:
                await run.io_bound(vault.change_password, me, old.value, new.value)
                with state.store.tx('viewer', bump=False) as conn:
                    state.store.audit(conn, 'change_password', 'user', me)
                ui.notify('Password changed.', type='positive')
            except (AuthError, VaultError) as exc:
                ui.notify(str(exc), type='negative')
        ui.button('Change password', on_click=change)
    ui.label('Two-factor authentication (authenticator app)').classes('font-semibold mt-4')
    if vault.requires_totp(me):
        ui.label('2FA is ON for your account.').classes('text-sm text-green-700')
        pw = ui.input('Password to turn it off', password=True)

        async def disable() -> None:
            try:
                await run.io_bound(vault.disable_totp, me, pw.value)
                ui.notify('2FA turned off.', type='warning')
                ui.navigate.reload()
            except (AuthError, VaultError) as exc:
                ui.notify(str(exc), type='negative')
        ui.button('Turn off 2FA', on_click=disable).props('flat color=red')
    else:
        secret = Vault.new_totp_secret()
        uri = Vault.totp_uri(secret, me)
        import base64

        import qrcode
        buffer = io.BytesIO()
        qrcode.make(uri).save(buffer, format='PNG')
        with ui.row().classes('items-center gap-4'):
            ui.image('data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode()).classes('w-40 h-40')
            with ui.column():
                ui.label('1. Scan this QR code with an authenticator app (or enter the key below).').classes('text-sm')
                ui.label(secret).classes('font-mono text-sm select-all')
                code = ui.input('2. Enter the 6-digit code')
                pw = ui.input('3. Your password', password=True)

                async def enable() -> None:
                    try:
                        await run.io_bound(vault.enable_totp, me, pw.value, secret, code.value or '')
                        with state.store.tx('viewer', bump=False) as conn:
                            state.store.audit(conn, 'enable_mfa', 'user', me)
                        ui.notify('2FA is on. You will need a code at every sign-in.', type='positive')
                        ui.navigate.reload()
                    except (AuthError, VaultError) as exc:
                        ui.notify(str(exc), type='negative')
                ui.button('Turn on 2FA', on_click=enable)
    ui.label('Automatic lock').classes('font-semibold mt-4')
    lock = ui.number('Lock after this many idle minutes (0 = never)', value=state.store.get_setting('auto_lock_minutes'),
                     min=0).classes('w-96')
    lock.on('blur', lambda: guard('owner') and state.store.set_setting('auto_lock_minutes', int(lock.value or 0)))
    if not state.can('owner'):
        return
    ui.label('Users and roles').classes('font-semibold mt-4')
    ui.label('Owner: everything. Editor: import, edit, plan. Viewer: read-only (e.g. a spouse or advisor who only views). '
             'Each user has their own password and optional 2FA; all share the same encrypted data.').classes('text-sm text-gray-600')
    for name, record in vault.users.items():
        with ui.row().classes('items-center gap-3'):
            ui.label(name).classes('w-40')
            role = ui.select(list(ROLES), value=record.role).classes('w-32').props('dense')

            def set_role(e, name=name) -> None:
                try:
                    vault.set_role(name, e.value)
                    with state.store.tx('owner', bump=False) as conn:
                        state.store.audit(conn, 'set_role', 'user', name, {'role': e.value})
                    ui.notify('Role updated.')
                except VaultError as exc:
                    ui.notify(str(exc), type='negative')
            role.on_value_change(set_role)

            def remove(_=None, name=name) -> None:
                try:
                    vault.remove_user(name)
                    with state.store.tx('owner', bump=False) as conn:
                        state.store.audit(conn, 'remove_user', 'user', name)
                    ui.navigate.reload()
                except VaultError as exc:
                    ui.notify(str(exc), type='negative')
            if name != me:
                ui.button(icon='delete', on_click=remove).props('flat dense color=red')
    with ui.row().classes('items-end gap-2'):
        new_user = ui.input('New user name')
        new_pw = ui.input('Initial password', password=True)
        new_role = ui.select(list(ROLES), value='viewer', label='Role').classes('w-32')

        async def add() -> None:
            try:
                await run.io_bound(vault.add_user, state.store.data_key, new_user.value or '', new_pw.value or '', new_role.value)
                with state.store.tx('owner', bump=False) as conn:
                    state.store.audit(conn, 'add_user', 'user', new_user.value, {'role': new_role.value})
                ui.navigate.reload()
            except VaultError as exc:
                ui.notify(str(exc), type='negative')
        ui.button('Add user', on_click=add)


def _data_tab() -> None:
    s = state.store.all_settings()
    ui.label('Retention').classes('font-semibold')
    txn_years = ui.number('Delete transactions older than (years, 0 = keep forever)', value=s['transaction_retention_years'],
                          min=0).classes('w-96')
    stmt_years = ui.number('Delete archived statement files older than (years, 0 = keep forever)',
                           value=s['statement_retention_years'], min=0).classes('w-96')
    remove = ui.checkbox('Remove original files from the inbox after a successful import (an encrypted copy is kept)',
                         value=s['remove_originals_after_import'])
    scan = ui.checkbox('Scan the inbox automatically when the app starts', value=s['scan_on_startup'])
    cash = ui.checkbox('Count ATM cash withdrawals as spending', value=s['cash_withdrawals_are_spending'])
    keep = ui.number('Backups to keep', value=s['backup_keep'], min=1).classes('w-48')
    runs = ui.number('Monte Carlo simulations', value=s['monte_carlo_runs'], min=500, max=50000, step=500).classes('w-48')

    def save() -> None:
        if not guard('owner'):
            return
        for key, el in (('transaction_retention_years', txn_years), ('statement_retention_years', stmt_years),
                        ('backup_keep', keep), ('monte_carlo_runs', runs)):
            state.store.set_setting(key, int(el.value or 0))
        for key, el in (('remove_originals_after_import', remove), ('scan_on_startup', scan),
                        ('cash_withdrawals_are_spending', cash)):
            state.store.set_setting(key, bool(el.value))
        removed = state.store.apply_retention()
        ui.notify(f'Saved. Retention removed {removed["transactions"]} transactions, {removed["statements"]} archived files.',
                  type='positive')
    ui.button('Save', icon='save', on_click=save)
    ui.label('Backups').classes('font-semibold mt-4')
    ui.label(f'Encrypted backups are made after every import and kept in {state.paths.backups}. Copy that folder (and '
             f'vault.json) to an external drive for disaster recovery; your password or recovery key opens them.'
             ).classes('text-sm text-gray-600')

    def backup_now() -> None:
        path = state.store.backup('manual')
        ui.notify(f'Backup saved: {path.name}', type='positive')
        ui.navigate.reload()
    ui.button('Back up now', icon='backup', on_click=backup_now).props('outline')
    for b in state.store.list_backups()[:15]:
        with ui.row().classes('items-center gap-3'):
            ui.label(b.name).classes('text-sm font-mono')
            ui.label(f'{b.stat().st_size / 1024:,.0f} KB').classes('text-xs text-gray-500')

            def restore(_=None, b=b) -> None:
                if not guard('owner'):
                    return
                state.store.restore_backup(b)
                ui.notify('Restored. A safety backup of the previous state was made.', type='positive')
                ui.navigate.to('/')
            ui.button('Restore', on_click=restore).props('flat dense')


def _offline_notice(feature: str) -> None:
    if netguard.is_offline():
        with ui.card().classes('w-full p-3 bg-green-50').props('flat bordered'):
            ui.label(f'Offline mode is on, so {feature} cannot connect. This is the safe default. To use it, turn offline '
                     'mode off in Settings > Network.').classes('text-sm')
            ui.button('Open Network settings', on_click=lambda: ui.navigate.to('/settings?tab=network')
                      ).props('flat dense')


def _ai_tab() -> None:
    _offline_notice('the Claude advisor')
    enabled = bool(state.store.get_setting('ai_enabled'))
    ui.markdown(
        '**Claude advisor (optional).** It explains your finances in plain language. All numbers are still computed by '
        'this app\'s own engines; Claude only interprets them.\n\n'
        '**What is sent to Anthropic when you ask a question:** your question and the summarized results of the '
        'calculations it requests (totals, category and merchant names, balances, plan figures). **Never** account '
        'numbers, passwords, or your original statement files. Data is sent over an encrypted (TLS) connection and '
        'handled under Anthropic\'s API terms.\n\n'
        '**Sign-in:** run `ant auth login` in a terminal (recommended), or set the `ANTHROPIC_API_KEY` environment '
        'variable, or paste a key below (stored encrypted in your vault).').classes('text-sm')
    key = ui.input('Anthropic API key (optional)', password=True, password_toggle_button=True,
                   value=state.store.get_setting('anthropic_api_key') or '').classes('w-96')
    consent = ui.checkbox('I understand what is sent and consent to using the Claude advisor.', value=enabled)

    def save() -> None:
        if not guard('owner'):
            return
        state.store.set_setting('ai_enabled', bool(consent.value))
        state.store.set_setting('ai_consent_at', datetime.now().isoformat(timespec='seconds') if consent.value else None)
        state.store.set_setting('anthropic_api_key', key.value or '')
        state.claude = None
        ui.notify('Claude advisor ' + ('enabled.' if consent.value else 'disabled.'), type='positive')
    ui.button('Save', icon='save', on_click=save)


def _banks_tab() -> None:
    _offline_notice('bank connections')
    s = state.store.all_settings()
    ui.markdown(
        '**Direct bank connections (optional, via Plaid).** Instead of downloading statements, you can connect accounts '
        'through Plaid using **your own Plaid developer keys** (free sandbox at plaid.com). Access tokens are stored '
        'only in your encrypted vault and you can disconnect at any time. Statement files remain the default and work '
        'without any account.').classes('text-sm')
    with ui.row().classes('items-end gap-2'):
        client_id = ui.input('Plaid client id', value=s.get('plaid_client_id') or '').classes('w-64')
        secret = ui.input('Plaid secret', password=True, value=state.store.get_setting('plaid_secret') or '').classes('w-64')
        env = ui.select(list(plaid.ENVIRONMENTS), value=s.get('plaid_env') or 'sandbox', label='Environment').classes('w-40')

        def save_keys() -> None:
            if not guard('owner'):
                return
            state.store.set_setting('plaid_client_id', client_id.value or '')
            state.store.set_setting('plaid_secret', secret.value or '')
            state.store.set_setting('plaid_env', env.value)
            ui.notify('Saved.', type='positive')
        ui.button('Save keys', on_click=save_keys)
    consent = ui.checkbox('I consent to share my bank login with Plaid to read balances and transactions for the accounts I choose.')

    async def connect_sandbox() -> None:
        if netguard.is_offline():
            ui.notify('Offline mode is on. Turn it off in Settings > Network first.', type='warning')
            return
        if not guard('owner') or not consent.value:
            ui.notify('Please give consent first.', type='warning')
            return
        try:
            client = plaid.client_from_settings(state.store)
            token = await run.io_bound(client.sandbox_public_token)
            await run.io_bound(plaid.connect, state.store, token)
            ui.notify('Sandbox bank connected. Press "Sync" to import.', type='positive')
            ui.navigate.reload()
        except plaid.PlaidError as exc:
            ui.notify(str(exc), type='negative')

    async def connect_live() -> None:
        if netguard.is_offline():
            ui.notify('Offline mode is on. Turn it off in Settings > Network first.', type='warning')
            return
        if not guard('owner') or not consent.value:
            ui.notify('Please give consent first.', type='warning')
            return
        try:
            client = plaid.client_from_settings(state.store)
            link_token = await run.io_bound(client.link_token, state.store.username)
        except plaid.PlaidError as exc:
            ui.notify(str(exc), type='negative')
            return
        ui.add_head_html('<script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script>')
        ui.run_javascript(f'''
            const start = () => {{
              if (!window.Plaid) {{ setTimeout(start, 300); return; }}
              Plaid.create({{ token: {json.dumps(link_token)},
                onSuccess: (public_token) => emitEvent('plaid_success', public_token) }}).open();
            }};
            start();''')

    def on_success(e) -> None:
        token = e.args if isinstance(e.args, str) else (e.args or [None])[0]
        try:
            plaid.connect(state.store, token)
            ui.notify('Bank connected. Press "Sync" to import.', type='positive')
            ui.navigate.reload()
        except plaid.PlaidError as exc:
            ui.notify(str(exc), type='negative')
    ui.on('plaid_success', on_success)
    with ui.row().classes('gap-2'):
        ui.button('Connect a bank (Plaid Link)', icon='link', on_click=connect_live)
        ui.button('Connect Plaid sandbox test bank', icon='science', on_click=connect_sandbox).props('outline')
    for c in state.store.rows('connections'):
        with ui.row().classes('items-center gap-3 mt-2'):
            ui.label(f'{c["institution"] or "Bank"} · connected {c["consent_at"]} by {c["consent_by"]} · last sync '
                     f'{c["last_sync"] or "never"}').classes('text-sm')

            async def sync(_=None, c=c) -> None:
                try:
                    ui.notify(await run.io_bound(plaid.sync_connection, state.store, c), type='positive')
                except plaid.PlaidError as exc:
                    ui.notify(str(exc), type='negative')

            async def disconnect(_=None, c=c) -> None:
                await run.io_bound(plaid.disconnect, state.store, c)
                ui.notify('Disconnected. Imported history is kept; delete it from Transactions if you wish.')
                ui.navigate.reload()
            ui.button('Sync', on_click=sync).props('flat dense')
            ui.button('Disconnect', on_click=disconnect).props('flat dense color=red')


def _network_tab() -> None:
    offline = netguard.is_offline()
    with ui.card().classes(f'w-full p-4 {"bg-green-50" if offline else "bg-orange-50"}').props('flat bordered'):
        with ui.row().classes('items-center gap-3 no-wrap'):
            ui.icon('wifi_off' if offline else 'wifi', color='green-8' if offline else 'orange-9').classes('text-3xl')
            with ui.column().classes('gap-0'):
                ui.label('Offline mode is ON' if offline else 'Offline mode is OFF').classes('text-lg font-semibold')
                ui.label('This app cannot connect to anything outside this computer.' if offline else
                         'Online features (if you enabled them) can use the internet.').classes('text-sm')
    if netguard.is_forced():
        ui.label('Offline mode is forced on for this run (the --offline option or FINANCE_APP_OFFLINE), so it cannot be '
                 'changed here.').classes('text-sm text-gray-700')
    elif offline:
        ui.button('Turn offline mode off…', icon='wifi', on_click=lambda: _confirm_online()).props('outline color=orange-9')
    else:
        ui.button('Turn offline mode on', icon='wifi_off', on_click=lambda: _set_offline(True)).props('color=green-7')
    if not netguard.is_installed():
        ui.label('Note: the network guard is not active in this session (development run), so this setting is not '
                 'being enforced.').classes('text-sm text-red-700')
    ui.markdown(
        '**What offline mode stops.** Every connection the app could make outside this computer, over wifi, ethernet, '
        'cellular or any other route, is refused inside the app before anything is sent. That includes DNS lookups '
        '(not even the name of a server leaves), Bluetooth and raw network sockets. The only thing it allows is the '
        'app talking to its own window on this computer.\n\n'
        '**What that disables.** Only two optional features ever use the internet: the Claude advisor and bank '
        'connections. The rest of the app (importing files, budgets, reports, forecasts, the local advisor) works '
        'fully offline. The app has no update checks, analytics or other background connections.\n\n'
        '**It fails safe.** The app starts offline, is always offline on the sign-in screen and while locked, and '
        'only an owner, after signing in, can turn it off. Your choice is remembered for your next sign-in. The window '
        'itself is also restricted to loading content from this computer.\n\n'
        '**Limits.** This is a guard built into the app, not an operating-system firewall. For a guarantee that does '
        'not depend on the app, also block it in your system firewall (Little Snitch or LuLu on Mac, Windows Defender '
        'Firewall on Windows).').classes('text-sm mt-2')
    if offline and netguard.is_installed():
        ui.label('Check that it works').classes('font-semibold mt-3')
        ui.label('Tries four ways of reaching the internet. Each should be stopped before anything is sent.'
                 ).classes('text-sm text-gray-600')
        results = ui.column().classes('gap-1')

        def run_test() -> None:
            results.clear()
            outcome = netguard.self_test()
            with results:
                for label, blocked in outcome:
                    with ui.row().classes('items-center gap-2 no-wrap'):
                        ui.icon('check_circle' if blocked else 'error', color='green' if blocked else 'red')
                        ui.label(f'{label}: ' + ('blocked' if blocked else 'NOT BLOCKED')).classes('text-sm')
        ui.button('Run the check', icon='verified', on_click=run_test).props('outline')
    ui.label('Blocked attempts since the app started').classes('font-semibold mt-3')
    recent = netguard.recent_blocked()
    if recent:
        ui.label(f'{netguard.blocked_total()} attempt(s) were blocked (most recent shown). Something tried to reach the '
                 'internet; none of it got out.').classes('text-sm')
        table([('when', 'When'), ('target', 'Tried to reach')],
              [{'id': i, 'when': datetime.fromtimestamp(t).strftime('%b %d, %H:%M:%S'), 'target': target}
               for i, (t, target) in enumerate(reversed(recent))], row_key='id', pagination=10)
    else:
        ui.label('None. Nothing has tried to connect.').classes('text-sm text-gray-600')


def _set_offline(flag: bool) -> None:
    if not guard('owner'):
        return
    state.store.set_setting('offline_mode', flag)
    state.apply_offline_setting()
    ui.notify('Offline mode ' + ('is on.' if flag else 'is off.'), type='positive' if flag else 'warning')
    ui.navigate.reload()


def _confirm_online() -> None:
    if not guard('owner'):
        return
    with ui.dialog() as dialog, ui.card().classes('w-[560px]'):
        ui.label('Allow this app to use the internet?').classes('text-lg font-semibold')
        ui.markdown(
            'Turning offline mode off lets two optional features connect while you are signed in:\n\n'
            '- **Claude advisor** (Settings > AI advisor), only if you enabled it and gave consent. It sends your '
            'question and summarized figures to Anthropic, never account numbers or your files.\n'
            '- **Bank connections** (Settings > Bank connections), only with your own Plaid keys and consent.\n\n'
            'Nothing else in the app connects. The app stays offline on the sign-in screen and whenever it is locked, '
            'and you can turn offline mode back on here at any time.'
            ).classes('text-sm')
        with ui.row().classes('justify-end w-full'):
            ui.button('Keep offline', on_click=dialog.close).props('color=green-7')
            ui.button('Turn offline mode off', on_click=lambda: (dialog.close(), _set_offline(False))).props('flat color=orange-9')
    dialog.open()


# --------------------------------------------------------------------------- audit
@app_page('/audit', 'Audit log')
def audit_page(a: Analytics) -> None:
    ui.label('Every change, import, sign-in and export is recorded here (newest first).').classes('text-sm text-gray-600')
    rows = [dict(r) for r in state.store.query('SELECT * FROM audit_log ORDER BY id DESC LIMIT 2000')]
    for r in rows:
        details = r.get('details') or ''
        r['details'] = details[:200] + ('…' if len(details) > 200 else '')
    table([('ts', 'When'), ('username', 'User'), ('action', 'Action'), ('entity', 'What'), ('entity_id', 'Id'),
           ('details', 'Details')], rows, pagination=25)
    runs = [dict(r) for r in state.store.query('SELECT * FROM forecast_runs ORDER BY id DESC LIMIT 200')]
    if runs:
        section('Forecast runs', 'Model version, random seed and input fingerprint for every forecast, so results are reproducible.')
        table([('ts', 'When'), ('model', 'Model'), ('model_version', 'Version'), ('seed', 'Seed'),
               ('inputs_hash', 'Input fingerprint'), ('summary', 'Summary')], runs, pagination=10)
