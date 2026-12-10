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

"""Action plan & health, Alerts, and Advisor pages."""
from __future__ import annotations

from nicegui import ui

from ..advisor.claude_advisor import ClaudeAdvisor
from ..advisor.local_advisor import LocalAdvisor
from .. import netguard
from ..engine.budget import month_label
from ..services import insights
from ..services.analytics import Analytics
from .common import (app_page, compute, disclaimer, dollars, echart, money, pct, provenance, section, severity_icon,
                     stat, table)
from .state import state

COMPONENT_LABELS = {'savings_rate': 'Savings rate', 'emergency_fund': 'Emergency fund', 'debt_to_income': 'Debt-to-income',
                    'net_worth_growth': 'Net worth growth', 'diversification': 'Diversification',
                    'retirement_readiness': 'Retirement readiness', 'expense_management': 'Expense management',
                    'insurance': 'Insurance coverage'}


@app_page('/plan', 'Action plan & health')
async def plan_page(a: Analytics) -> None:
    score, components = await compute(a.health)
    try:
        insights.record_health_score(a, score, components)
    except Exception:
        pass
    history = state.store.rows('health_scores', 'month')
    with ui.row().classes('w-full gap-3 items-stretch'):
        with ui.card().classes('min-w-[260px] p-4 items-center').props('flat bordered'):
            ui.label('Financial health score').classes('text-xs uppercase text-gray-500')
            color = 'green' if score >= 75 else 'orange' if score >= 50 else 'red'
            ui.circular_progress(value=round(score), min=0, max=100, size='120px', color=color, show_value=True
                                 ).classes('text-2xl')
            provenance('Estimate')
        with ui.card().classes('flex-1 min-w-[420px]').props('flat bordered'):
            ui.label('What drives your score').classes('font-semibold')
            for key, comp in components.items():
                with ui.row().classes('w-full items-center gap-2 no-wrap'):
                    ui.label(COMPONENT_LABELS.get(key, key)).classes('w-48 text-sm')
                    ui.linear_progress(value=comp['score'] / 100, show_value=False).props(
                        f'rounded size=10px color={"green" if comp["score"] >= 75 else "orange" if comp["score"] >= 50 else "red"}'
                    ).classes('flex-1')
                    ui.label(f'{comp["score"]:.0f}').classes('w-8 text-sm text-right')
                ui.label(f'{comp["detail"]} (weight {comp["weight"]}%)').classes('text-xs text-gray-500 ml-48 -mt-1')
        if len(history) > 1:
            with ui.card().classes('min-w-[320px] flex-1').props('flat bordered'):
                ui.label('Score over time').classes('font-semibold')
                echart({'xAxis': {'type': 'category', 'data': [month_label(h['month']) for h in history]},
                        'yAxis': {'type': 'value', 'min': 0, 'max': 100},
                        'series': [{'type': 'line', 'data': [round(h['score']) for h in history]}]}, '220px')
    section('Your action plan', 'Ordered by priority. Impact figures are estimates in today\'s dollars.')
    actions = await compute(insights.action_plan, a)
    for i, x in enumerate(actions, 1):
        with ui.card().classes('w-full p-3').props('flat bordered'):
            with ui.row().classes('w-full items-center gap-3 no-wrap'):
                ui.label(str(i)).classes('text-lg font-bold text-primary w-6')
                with ui.column().classes('gap-0 flex-1'):
                    with ui.row().classes('items-center gap-2'):
                        ui.label(x.title).classes('font-semibold')
                        ui.badge(x.horizon, color='blue-grey-5')
                    ui.label(x.detail).classes('text-sm text-gray-700')
                ui.badge(x.impact, color='green-7').classes('text-sm')
                ui.button(icon='arrow_forward', on_click=lambda _, link=x.link: ui.navigate.to(link)).props('flat round dense')
    if not actions:
        ui.label('Nothing urgent. Keep going!').classes('text-sm')
    fi = a.financial_independence
    section('Financial independence')
    with ui.row().classes('w-full gap-3'):
        stat('FI number', dollars(fi['fi_number']), 'Estimate', 'Invested assets that cover your spending')
        stat('Progress', pct(fi['progress_pct']), 'Estimate')
        stat('Years to FI', f'{fi["years_to_fi"]:.1f}' if fi.get('years_to_fi') is not None else '—', 'Estimate',
             f'Around age {fi["fi_age"]:.0f}' if fi.get('fi_age') else None)
        stat('Coast FI age', str(fi.get('coast_fi_age') or '—'), 'Estimate', 'Age your current investments alone would reach the FI number')
    lifestyle = a.lifestyle
    section('Lifestyle inflation')
    ui.label(lifestyle.get('message', '')).classes('text-sm')
    section('Benchmarks', 'Population figures describe what is typical, not what is right for you. Your personal '
                          'targets (savings rate, retirement plan) are separate.')
    rows = [{'id': i, 'metric': b['metric'], 'you': dollars(b['you']) if abs(b['you']) > 1000 else f'{b["you"]}',
             'benchmark': dollars(b['benchmark']) if abs(b['benchmark']) > 1000 else f'{b["benchmark"]}',
             'kind': b['kind'], 'source': b['source']} for i, b in enumerate(a.benchmarks)]
    table([('metric', 'Measure'), ('you', 'You', 'right'), ('benchmark', 'Benchmark', 'right'), ('kind', 'Type'),
           ('source', 'Source')], rows, pagination=None)
    disclaimer()


@app_page('/alerts', 'Alerts')
async def alerts_page(a: Analytics) -> None:
    alerts = await compute(insights.build_alerts, a, True)
    await compute(insights.sync_alerts, a, alerts)
    visible = insights.visible_alerts(a, alerts)
    ui.label('Alerts are recalculated every time your data changes. Choose which types, the minimum severity and how '
             'often they may repeat in Settings > Alerts.').classes('text-sm text-gray-600')
    if not visible:
        ui.label('No alerts right now.').classes('text-sm')
    for alert in visible:
        with ui.card().classes('w-full p-3').props('flat bordered'):
            with ui.row().classes('w-full items-center gap-3 no-wrap'):
                severity_icon(alert.severity)
                with ui.column().classes('gap-0 flex-1'):
                    ui.label(alert.message).classes('text-sm')
                    ui.label(insights.ALERT_TYPES.get(alert.alert_type, alert.alert_type)).classes('text-xs text-gray-500')
                ui.button('Open', on_click=lambda _, link=alert.link: ui.navigate.to(link)).props('flat dense')

                def dismiss(_=None, key=alert.key) -> None:
                    with state.store.tx('viewer', bump=False) as conn:
                        conn.execute('UPDATE alerts SET dismissed = 1 WHERE key = ?', (key,))
                    ui.navigate.reload()
                ui.button('Dismiss', on_click=dismiss).props('flat dense color=grey')
    dismissed = state.store.query('SELECT key, message FROM alerts WHERE dismissed = 1')
    if dismissed:
        with ui.expansion(f'{len(dismissed)} dismissed alerts').classes('w-full'):
            for row in dismissed:
                with ui.row().classes('items-center gap-2'):
                    ui.label(row['message']).classes('text-xs text-gray-500')

                    def restore(_=None, key=row['key']) -> None:
                        with state.store.tx('viewer', bump=False) as conn:
                            conn.execute('UPDATE alerts SET dismissed = 0 WHERE key = ?', (key,))
                        ui.navigate.reload()
                    ui.button('Restore', on_click=restore).props('flat dense size=sm')


SUGGESTIONS = ['Am I spending more than I should?', 'Which expense category increased the most this month?',
               'How much did I spend on restaurants this year?', 'What is my current savings rate?',
               'Am I on track to retire at 60?', 'What happens if I retire five years earlier?',
               'What happens if the stock market drops 30%?', 'How much should I invest monthly to reach $3 million?',
               'Can I afford a $50,000 vehicle?', 'What is my current net worth?',
               'How much of my portfolio is exposed to stocks?', 'Am I financially prepared for an unexpected job loss?']


@app_page('/advisor', 'Advisor')
def advisor_page(a: Analytics) -> None:
    offline = netguard.is_offline()
    ai_enabled = bool(state.store.get_setting('ai_enabled')) and not offline
    with ui.row().classes('items-center gap-3 w-full'):
        mode = ui.toggle({'local': 'Local advisor (offline)', 'claude': 'Claude advisor'},
                         value='claude' if ai_enabled else 'local')
        if not ai_enabled:
            mode.disable()
            ui.label('Offline mode is on, so only the local advisor is available (Settings > Network).' if offline
                     else 'The Claude advisor is off. Turn it on in Settings > AI advisor (requires your consent).'
                     ).classes('text-xs text-gray-500')
        ui.space()
        ui.button('New conversation', icon='refresh', on_click=lambda: _reset_chat()).props('flat')
    ui.label('Every number is calculated by the app\'s own tested engines from your data; the advisor explains them, '
             'states its assumptions, and lists risks and alternatives.').classes('text-xs text-gray-500')
    chat = ui.column().classes('w-full gap-2 bg-gray-50 rounded p-3 min-h-[300px]')
    with chat:
        for role, text in state.local_chat:
            _bubble(role, text)
    with ui.row().classes('w-full gap-2 flex-wrap'):
        for q in SUGGESTIONS:
            ui.chip(q, on_click=lambda _, q=q: ask(q)).props('clickable outline color=primary').classes('text-xs')
    with ui.row().classes('w-full items-center gap-2 no-wrap'):
        question = ui.input(placeholder='Ask about your finances…').classes('flex-1').props('outlined').mark('question')
        send = ui.button(icon='send').mark('send')

    async def ask(text: str | None = None) -> None:
        text = (text or question.value or '').strip()
        if not text:
            return
        question.value = ''
        with chat:
            _bubble('user', text)
            thinking = ui.row().classes('items-center gap-2')
            with thinking:
                ui.spinner()
                ui.label('Thinking…').classes('text-sm text-gray-500')
        state.local_chat.append(('user', text))
        send.props('loading')
        if mode.value == 'claude':
            if state.claude is None:
                state.claude = ClaudeAdvisor(a, api_key=state.store.get_setting('anthropic_api_key') or None)
            reply = await compute(state.claude.ask, text)
            answer = reply.text if not reply.error or reply.text else f'⚠ {reply.error}'
            if reply.tool_calls:
                answer += '\n\n<sub>Calculations used: ' + ', '.join(sorted({c['tool'] for c in reply.tool_calls})) + '</sub>'
            if reply.used_fallback:
                answer += '\n\n<sub>Answered by a fallback model after a safety decline.</sub>'
        else:
            result = await compute(LocalAdvisor(a).ask, text)
            answer = result.markdown()
        send.props(remove='loading')
        thinking.delete()
        state.local_chat.append(('assistant', answer))
        with chat:
            _bubble('assistant', answer)

    send.on_click(lambda: ask())
    question.on('keydown.enter', lambda: ask())
    disclaimer()


def _bubble(role: str, text: str) -> None:
    if role == 'user':
        with ui.row().classes('w-full justify-end'):
            ui.label(text).classes('bg-primary text-white rounded-lg px-3 py-2 max-w-[70%]')
    else:
        with ui.card().classes('max-w-[85%] p-3').props('flat bordered'):
            ui.markdown(text).classes('text-sm')


def _reset_chat() -> None:
    state.local_chat = []
    if state.claude is not None:
        state.claude.reset()
    ui.navigate.reload()
