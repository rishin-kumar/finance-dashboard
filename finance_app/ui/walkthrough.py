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

"""First-launch walkthrough: privacy, the inbox folder, a quick profile, the
first scan, a tour of the pages and the optional AI advisor."""
from __future__ import annotations

import platform
import subprocess
from pathlib import Path

from nicegui import run, ui

from ..ingest.scanner import scan_inbox
from ..services.analytics import Analytics
from ..services.profile import MEMBER_DEFAULTS, normalized
from .state import state

FOLDER_HELP = [
    ('Bank Accounts', 'Checking and savings statements or exports: PDF, CSV, Excel, OFX/QFX, QIF.'),
    ('Credit Cards', 'Card statements or activity exports. Card payments are matched to your bank so they are '
                     'never counted twice.'),
    ('Investments', 'Brokerage / 401(k) / IRA holdings exports (CSV or Excel) and OFX investment files.'),
    ('Loans', 'Mortgage, auto and student-loan statements.'),
    ('Manual Data', 'Your household profile, home/car values, budgets, goals, insurance and estate items as YAML '
                    '(copy a file from Templates).'),
]

PAGES = [
    ('dashboard', 'Dashboard', 'Monthly, annual, net worth and retirement views.'),
    ('savings', 'Budget', 'Budget vs. actual by category with explanations of every increase.'),
    ('receipt_long', 'Transactions', 'Search, fix categories (the app learns), spot duplicates.'),
    ('beach_access', 'Retirement', 'Required corpus, Monte Carlo, stress tests, Social Security, withdrawals.'),
    ('science', 'What-if', 'Test decisions (a car, retiring early, paying the mortgage) against your whole plan.'),
    ('checklist', 'Action plan', 'Prioritized next steps with their estimated impact, and your health score.'),
    ('psychology', 'Advisor', 'Ask questions in plain English; answers show assumptions, risks and alternatives.'),
]


def open_folder(path: Path) -> None:
    """Reveal a folder in Finder / Explorer / the file manager."""
    path.mkdir(parents=True, exist_ok=True)
    system = platform.system()
    try:
        if system == 'Darwin':
            subprocess.Popen(['open', str(path)])
        elif system == 'Windows':
            subprocess.Popen(['explorer', str(path)])
        else:
            subprocess.Popen(['xdg-open', str(path)])
    except OSError:
        ui.notify(f'Open this folder yourself: {path}', type='info', timeout=10000)


def maybe_show_walkthrough(a: Analytics, force: bool = False) -> None:
    profile = a.profile
    if profile.get('walkthrough_done') and not force:
        return
    show_walkthrough(profile)


def _finish(dialog) -> None:
    if state.can('editor'):
        profile = state.store.get_profile()
        profile['walkthrough_done'] = True
        state.store.save_profile(profile)
    dialog.close()
    ui.navigate.to('/')


def show_walkthrough(profile: dict) -> None:
    paths = state.paths
    with ui.dialog().props('persistent maximized=false') as dialog, ui.card().classes('w-[760px] max-w-full p-0'):
        with ui.stepper().props('vertical=false header-nav animated').classes('w-full') as stepper:
            with ui.step('Welcome', icon='waving_hand'):
                ui.label('Welcome to your Finance Command Center').classes('text-xl font-bold')
                ui.markdown(
                    'This app answers three questions, all the time:\n\n'
                    '1. **Where does my money go?** Spending, budgets, savings and habits.\n'
                    '2. **Where do I stand today?** Net worth, debts, investments, financial health.\n'
                    '3. **Am I prepared for the future?** Retirement, goals, emergencies and big decisions.\n\n'
                    '**Your privacy:** everything stays on this computer, encrypted with your password. Nothing is '
                    'uploaded anywhere. The optional AI advisor is off unless you turn it on.')
                with ui.stepper_navigation():
                    ui.button('Start', on_click=stepper.next)
                    ui.button('Skip the tour', on_click=lambda: _finish(dialog)).props('flat')
            with ui.step('Your inbox folder', icon='folder_open'):
                ui.label('Drop files into these folders. The app reads them for you.').classes('font-semibold')
                ui.label(str(paths.inbox)).classes('font-mono text-sm bg-gray-100 rounded px-2 py-1 select-all')
                for name, text in FOLDER_HELP:
                    with ui.row().classes('items-start gap-2 no-wrap'):
                        ui.icon('folder', color='amber-8')
                        with ui.column().classes('gap-0'):
                            ui.label(name).classes('font-medium text-sm')
                            ui.label(text).classes('text-xs text-gray-600')
                ui.markdown('Tips: download **CSV/OFX exports** when your bank offers them (most accurate); PDFs '
                            'work too, and scanned PDFs are read with OCR. Re-adding a file is harmless: duplicates '
                            'are detected. Originals are archived **encrypted** inside the vault.').classes('text-sm')
                with ui.stepper_navigation():
                    ui.button('Open the inbox folder', icon='folder_open', on_click=lambda: open_folder(paths.inbox)).props('outline')
                    ui.button('Open Templates', icon='description', on_click=lambda: open_folder(paths.templates)).props('flat')
                    ui.button('Next', on_click=stepper.next)
                    ui.button('Back', on_click=stepper.previous).props('flat')
            with ui.step('About you', icon='person'):
                ui.label('A few details power retirement, tax and insurance planning. You can change everything later '
                         'in Settings > Profile (or import Manual Data).').classes('text-sm')
                form = _quick_profile(profile)
                with ui.stepper_navigation():
                    ui.button('Save and continue', on_click=lambda: (_save_quick_profile(form), stepper.next()))
                    ui.button('Skip', on_click=stepper.next).props('flat')
            with ui.step('Import your files', icon='move_to_inbox'):
                ui.label('Once your files are in the inbox, scan it. You can rescan any time from Import & inbox, and '
                         'new files are picked up automatically when the app starts.').classes('text-sm')
                result_box = ui.column().classes('w-full gap-1')

                async def scan() -> None:
                    if not state.can('editor'):
                        ui.notify('Viewers cannot import files.', type='warning')
                        return
                    result_box.clear()
                    with result_box:
                        spinner = ui.spinner()
                    result = await run.io_bound(scan_inbox, state.store, state.paths)
                    spinner.delete()
                    with result_box:
                        if not result.files:
                            ui.label('The inbox is empty. Add files and scan again.').classes('text-sm text-gray-500')
                        for f in result.files:
                            icon = {'imported': ('check_circle', 'green'), 'skipped': ('skip_next', 'grey')}.get(
                                f.status, ('error', 'red'))
                            with ui.row().classes('items-center gap-2 no-wrap'):
                                ui.icon(icon[0], color=icon[1])
                                ui.label(f'{f.name}: {f.message}').classes('text-xs')
                with ui.stepper_navigation():
                    ui.button('Scan inbox now', icon='sync', on_click=scan)
                    ui.button('Next', on_click=stepper.next).props('flat')
                    ui.button('Back', on_click=stepper.previous).props('flat')
            with ui.step('Find your way', icon='explore'):
                for icon, name, text in PAGES:
                    with ui.row().classes('items-start gap-3 no-wrap'):
                        ui.icon(icon, color='primary').classes('text-xl')
                        with ui.column().classes('gap-0'):
                            ui.label(name).classes('font-medium text-sm')
                            ui.label(text).classes('text-xs text-gray-600')
                ui.markdown('Numbers carry a label: **Actual** (what happened), **Current balance**, **Assumption** '
                            '(a value you can change) and **Estimate** (a projection, never a guarantee).').classes('text-sm')
                with ui.stepper_navigation():
                    ui.button('Next', on_click=stepper.next)
                    ui.button('Back', on_click=stepper.previous).props('flat')
            with ui.step('AI advisor (optional)', icon='psychology'):
                ui.markdown(
                    'The **local advisor** works offline and answers common questions using the app\'s own '
                    'calculations.\n\nYou can also turn on the **Claude advisor** in Settings > AI advisor. It explains '
                    'results in plain language, but every number still comes from the local calculation engines. If you '
                    'enable it, your question and summarized results (never account numbers) are sent to Anthropic\'s '
                    'API. It stays off unless you consent.').classes('text-sm')
                with ui.stepper_navigation():
                    ui.button('Finish', icon='done', on_click=lambda: _finish(dialog))
                    ui.button('Back', on_click=stepper.previous).props('flat')
    dialog.open()


def _quick_profile(profile: dict) -> dict:
    members = profile.get('members') or []
    me = next((m for m in members if m.get('relationship') == 'self'), members[0] if members else {})
    spouse = next((m for m in members if m.get('relationship') in ('spouse', 'partner')), {})
    form: dict = {}
    with ui.grid(columns=2).classes('w-full gap-2'):
        form['household_name'] = ui.input('Household name', value=profile.get('household_name') or '')
        form['state'] = ui.input('State (e.g. CA)', value=profile.get('state') or '').props('maxlength=2')
        form['filing_status'] = ui.select({'single': 'Single', 'married_joint': 'Married filing jointly',
                                           'married_separate': 'Married filing separately',
                                           'head_of_household': 'Head of household'},
                                          value=profile.get('filing_status') or 'single', label='Tax filing status')
        form['risk_tolerance'] = ui.select({'conservative': 'Conservative', 'moderate': 'Moderate',
                                            'aggressive': 'Aggressive'},
                                           value=profile.get('risk_tolerance') or 'moderate', label='Risk tolerance')
    for key, person, title in (('me', me, 'You'), ('spouse', spouse, 'Spouse / partner (optional)')):
        ui.label(title).classes('font-medium text-sm mt-2')
        with ui.grid(columns=4).classes('w-full gap-2'):
            form[f'{key}_name'] = ui.input('Name', value=person.get('name') or '')
            form[f'{key}_dob'] = ui.input('Date of birth (YYYY-MM-DD)', value=str(person.get('date_of_birth') or ''))
            form[f'{key}_salary'] = ui.number('Gross salary ($/yr)', value=person.get('gross_salary') or None, min=0)
            form[f'{key}_ret'] = ui.number('Retirement age', value=person.get('retirement_age') or (65 if key == 'me' else None),
                                           min=40, max=80)
    return form


def _save_quick_profile(form: dict) -> None:
    if not state.can('editor'):
        return
    profile = state.store.get_profile()
    for key in ('household_name', 'state', 'filing_status', 'risk_tolerance'):
        value = form[key].value
        if value:
            profile[key] = value.upper() if key == 'state' else value
    existing = profile.get('members') or []
    others = [m for m in existing if m.get('relationship') not in ('self', 'spouse', 'partner')]
    members = {('spouse' if m.get('relationship') == 'partner' else m.get('relationship')): m for m in existing
               if m.get('relationship') in ('self', 'spouse', 'partner')}
    for key, rel in (('me', 'self'), ('spouse', 'spouse')):
        name = (form[f'{key}_name'].value or '').strip()
        if not name:
            continue
        person = dict(members.get(rel) or MEMBER_DEFAULTS)
        person.update({'name': name, 'relationship': person.get('relationship') if rel == 'spouse' and
                       person.get('relationship') == 'partner' else rel})
        if form[f'{key}_dob'].value:
            person['date_of_birth'] = form[f'{key}_dob'].value.strip()
        if form[f'{key}_salary'].value is not None:
            person['gross_salary'] = float(form[f'{key}_salary'].value)
        if form[f'{key}_ret'].value:
            person['retirement_age'] = int(form[f'{key}_ret'].value)
        members[rel] = person
    profile['members'] = [members[r] for r in ('self', 'spouse') if r in members] + others
    if profile.get('filing_status') in ('married_joint', 'married_separate'):
        profile['marital_status'] = 'married'
    state.store.save_profile(normalized(profile))
    ui.notify('Profile saved.', type='positive')
