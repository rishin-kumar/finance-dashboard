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

"""Shared UI pieces: page frame and navigation, auth guard, auto-lock,
formatting, provenance labels, cards and chart helpers."""
from __future__ import annotations

import inspect
from contextlib import contextmanager
from typing import Any, Callable

from nicegui import run, ui

from .. import netguard
from ..engine.budget import month_label
from ..services.analytics import Analytics
from .state import state

NAV = [
    ('Overview', [('/', 'dashboard', 'Dashboard'), ('/plan', 'checklist', 'Action plan & health'),
                  ('/alerts', 'notifications', 'Alerts'), ('/advisor', 'psychology', 'Advisor')]),
    ('Spending', [('/budget', 'savings', 'Budget'), ('/transactions', 'receipt_long', 'Transactions'),
                  ('/cashflow', 'swap_vert', 'Cash flow & recurring')]),
    ('Wealth', [('/networth', 'account_balance', 'Accounts & net worth'), ('/investments', 'show_chart', 'Investments')]),
    ('Planning', [('/retirement', 'beach_access', 'Retirement'), ('/whatif', 'science', 'What-if simulator'),
                  ('/goals', 'flag', 'Goals'), ('/tax', 'request_quote', 'Tax'),
                  ('/protection', 'health_and_safety', 'Emergency, insurance & estate'),
                  ('/review', 'event_note', 'Annual review')]),
    ('Data', [('/import', 'move_to_inbox', 'Import & inbox'), ('/sources', 'source', 'Data sources'),
              ('/reports', 'description', 'Reports & export'),
              ('/settings', 'settings', 'Settings'), ('/audit', 'policy', 'Audit log')]),
]

PROVENANCE_COLORS = {'Actual': 'green-7', 'Current balance': 'blue-7', 'Assumption': 'orange-8', 'Estimate': 'purple-6'}
PROVENANCE_HELP = {
    'Actual': 'From your imported transactions: what really happened. Click to see every source file.',
    'Current balance': 'Latest balance from a statement, holdings file or manual entry. Click to see each account\'s source.',
    'Assumption': 'A value you or the app chose. Click to open Settings > Assumptions.',
    'Estimate': 'A projection from the models. Not guaranteed: real results will differ. Click to see the inputs.',
}
PROVENANCE_LINKS = {'Actual': '/sources', 'Current balance': '/networth', 'Assumption': '/settings?tab=assumptions',
                    'Estimate': '/sources'}
CHART_COLORS = ['#2563eb', '#16a34a', '#f59e0b', '#9333ea', '#dc2626', '#0891b2', '#65a30d', '#db2777', '#64748b', '#ea580c']


# --------------------------------------------------------------------------- formatting
def money(cents_or_dollars: float | int | None, cents: bool = True, decimals: int = 0) -> str:
    if cents_or_dollars is None:
        return '—'
    value = cents_or_dollars / 100 if cents else cents_or_dollars
    text = f'${abs(value):,.{decimals}f}'
    return f'-{text}' if value < 0 else text


def dollars(value: float | None, decimals: int = 0) -> str:
    return money(value, cents=False, decimals=decimals)


def pct(value: float | None, decimals: int = 1, sign: bool = False) -> str:
    if value is None:
        return '—'
    return f'{value:+.{decimals}f}%' if sign else f'{value:.{decimals}f}%'


def short_cat(category: str) -> str:
    return category.split(' > ')[-1]


def month_options(months: list[str]) -> dict[str, str]:
    """Select options {'2026-12': 'Dec 2026', ...}, in the order given."""
    return {m: month_label(m) for m in months}


# --------------------------------------------------------------------------- building blocks
def provenance(kind: str) -> None:
    badge = ui.badge(kind, color=PROVENANCE_COLORS.get(kind, 'grey')).props('outline').classes('text-xs cursor-pointer')
    badge.tooltip(PROVENANCE_HELP.get(kind, ''))
    if kind in PROVENANCE_LINKS:
        badge.on('click.stop', lambda: ui.navigate.to(PROVENANCE_LINKS[kind]))


def stat(label: str, value: str, kind: str | None = None, caption: str | None = None, color: str | None = None,
         link: str | None = None, on_click: Callable[[], Any] | None = None) -> None:
    """A figure card. ``on_click`` (e.g. show the transactions behind it) or ``link``
    makes it clickable."""
    with ui.card().classes('p-4 min-w-[190px] flex-1').props('flat bordered') as card:
        with ui.row().classes('items-center justify-between w-full no-wrap gap-2'):
            ui.label(label).classes('text-xs uppercase tracking-wide text-gray-500')
            if kind:
                provenance(kind)
        ui.label(value).classes(f'text-2xl font-semibold {color or ""}')
        if caption:
            ui.label(caption).classes('text-xs text-gray-500')
        if on_click:
            card.classes('cursor-pointer hover:shadow-md')
            card.on('click', on_click)
            card.tooltip('Click to see where this number comes from')
        elif link:
            card.classes('cursor-pointer hover:shadow-md')
            card.on('click', lambda: ui.navigate.to(link))


def section(title: str, subtitle: str | None = None):
    ui.label(title).classes('text-lg font-semibold mt-4')
    if subtitle:
        ui.label(subtitle).classes('text-sm text-gray-500 -mt-1')


def disclaimer(text: str | None = None) -> None:
    ui.label(text or 'Projections are estimates based on your data and stated assumptions; they are not guarantees. '
                     'This app provides educational information, not personalized investment, tax or legal advice.'
             ).classes('text-xs text-gray-500 italic mt-4')


def empty(message: str, link: str | None = None, link_text: str = 'Go to Import') -> None:
    with ui.card().classes('w-full p-6 items-center').props('flat bordered'):
        ui.icon('inbox', size='2.5rem', color='grey')
        ui.label(message).classes('text-gray-600 text-center')
        if link:
            ui.button(link_text, on_click=lambda: ui.navigate.to(link)).props('flat color=primary')


def severity_icon(severity: str) -> None:
    icon, color = {'critical': ('error', 'red-7'), 'warning': ('warning', 'orange-8')}.get(severity, ('info', 'blue-6'))
    ui.icon(icon, color=color).classes('text-xl')


def table(columns: list[tuple], rows: list[dict], row_key: str = 'id', pagination: int | None = 15,
          dense: bool = True, title: str | None = None):
    """columns: (name, label, align='left', sortable=True)."""
    cols = []
    for col in columns:
        name, label = col[0], col[1]
        align = col[2] if len(col) > 2 else 'left'
        cols.append({'name': name, 'label': label, 'field': name, 'align': align, 'sortable': True})
    for i, r in enumerate(rows):
        r.setdefault(row_key, i)
    t = ui.table(columns=cols, rows=rows, row_key=row_key, pagination=pagination, title=title).classes('w-full')
    t.props('flat bordered' + (' dense' if dense else ''))
    return t


def guard(needed: str) -> bool:
    if not state.can(needed):
        ui.notify(f'Your role ({state.role}) cannot do this.', type='warning')
        return False
    return True


# --------------------------------------------------------------------------- charts
def echart(options: dict, height: str = '320px'):
    options.setdefault('color', CHART_COLORS)
    options.setdefault('tooltip', {'trigger': 'axis'})
    options.setdefault('grid', {'left': 60, 'right': 20, 'top': 30, 'bottom': 40, 'containLabel': True})
    return ui.echart(options).classes('w-full').style(f'height: {height}')


def money_axis() -> dict:
    return {'type': 'value', 'axisLabel': {':formatter': 'v => "$" + (Math.abs(v) >= 1e6 ? (v/1e6).toFixed(1) + "M" : '
                                                           'Math.abs(v) >= 1e3 ? (v/1e3).toFixed(0) + "k" : v)'}}


def bar_line_chart(categories: list[str], series: list[dict], height: str = '320px', stacked: bool = False,
                   on_column: Callable[[int], Any] | None = None):
    """``on_column(index)`` is called when a column (any bar, or the empty space above
    or below it) is double-clicked."""
    for s in series:
        s.setdefault('type', 'bar')
        if stacked and s['type'] == 'bar':
            s['stack'] = 'total'
    options = {'legend': {'top': 0}, 'xAxis': {'type': 'category', 'data': categories}, 'yAxis': money_axis(),
               'series': series}
    if on_column:
        options['tooltip'] = {'trigger': 'axis', 'axisPointer': {'type': 'shadow'}}
    chart = echart(options, height)
    if on_column:
        on_column_dblclick(chart, len(categories), on_column)
    return chart


COLUMN_DBLCLICK_JS = '''
(() => {
  const hook = (tries) => {
    const el = getElement(%d);
    if (!el || !el.chart) { if (tries < 100) setTimeout(() => hook(tries + 1), 100); return; }
    if (el.__columnHooked) return;
    el.__columnHooked = true;
    el.chart.getZr().on('dblclick', (p) => {
      const point = [p.offsetX, p.offsetY];
      if (!el.chart.containPixel({gridIndex: 0}, point)) return;
      const xy = el.chart.convertFromPixel({gridIndex: 0}, point);
      if (xy) el.$emit('column_dblclick', Math.round(xy[0]));
    });
  };
  hook(0);
})();
'''


def on_column_dblclick(chart, count: int, callback: Callable[[int], Any]) -> None:
    """Double-click anywhere in a category column of a bar/line chart."""
    def handle(e) -> None:
        index = e.args if isinstance(e.args, int) else (e.args or [None])[0] if isinstance(e.args, list) else None
        if isinstance(index, int) and 0 <= index < count:
            result = callback(index)
            if inspect.isawaitable(result):
                import asyncio
                asyncio.ensure_future(result)
    chart.on('column_dblclick', handle)
    chart.classes('cursor-pointer')
    ui.run_javascript(COLUMN_DBLCLICK_JS % chart.id)
    ui.label('Double-click a column to see the transactions behind it.').classes('text-xs text-gray-500')


def donut(items: list[tuple[str, float]], height: str = '300px', money_values: bool = True):
    data = [{'name': n, 'value': round(v, 2)} for n, v in items if v]
    fmt = '{b}: ${c} ({d}%)' if money_values else '{b}: {c} ({d}%)'
    return echart({'tooltip': {'trigger': 'item', 'formatter': fmt}, 'legend': {'type': 'scroll', 'bottom': 0},
                   'series': [{'type': 'pie', 'radius': ['45%', '72%'], 'data': data, 'label': {'show': False}}]}, height)


# --------------------------------------------------------------------------- frame & auth
AUTO_LOCK_JS = """
(() => {
  if (window.__activityHooked) return; window.__activityHooked = true;
  let last = 0;
  const ping = () => { const now = Date.now(); if (now - last > 15000) { last = now; emitEvent('user_activity'); } };
  ['mousemove', 'keydown', 'click', 'scroll', 'wheel'].forEach(e => document.addEventListener(e, ping, {passive: true}));
})();
"""


def _check_lock() -> None:
    if not state.store:
        return
    minutes = int(state.store.get_setting('auto_lock_minutes') or 0)
    if minutes and state.idle_minutes() >= minutes:
        state.lock()
        ui.navigate.to('/login?locked=1')


def lock_now() -> None:
    state.lock()
    ui.navigate.to('/login')


@contextmanager
def frame(title: str, current: str):
    ui.page_title(f'{title} · Finance Command Center')
    ui.add_css('.nav-active { background: rgba(37,99,235,0.10); color: #1d4ed8; font-weight: 600; }'
               '.q-table th { font-weight: 600; }')
    with ui.header(elevated=False).classes('bg-white text-gray-800 border-b items-center px-4 py-2'):
        ui.button(icon='menu', on_click=lambda: drawer.toggle()).props('flat round dense')
        ui.icon('insights', color='primary').classes('text-2xl')
        ui.label('Finance Command Center').classes('text-lg font-semibold')
        if state.demo:
            ui.badge('DEMO DATA', color='orange').classes('ml-2')
        if netguard.is_offline():
            ui.badge('OFFLINE', color='green-7').classes('ml-2 cursor-pointer').tooltip(
                'Offline mode is on: this app cannot connect to anything outside this computer.').on(
                'click', lambda: ui.navigate.to('/settings?tab=network'))
        else:
            ui.badge('ONLINE', color='orange-9').classes('ml-2 cursor-pointer').tooltip(
                'Offline mode is off: the Claude advisor and bank connections can use the internet if enabled.').on(
                'click', lambda: ui.navigate.to('/settings?tab=network'))
        ui.space()
        ui.label(f'{state.store.username} · {state.role}').classes('text-sm text-gray-500') if state.store else None
        ui.button(icon='help_outline', on_click=lambda: ui.navigate.to('/?tour=1')).props('flat round dense').tooltip(
            'Show the walkthrough again')
        ui.button(icon='lock', on_click=lock_now).props('flat round dense').tooltip('Lock now')
    with ui.left_drawer(value=True, bordered=True).classes('bg-gray-50 p-2').props('width=250') as drawer:
        for group, items in NAV:
            ui.label(group).classes('text-xs uppercase text-gray-400 px-3 pt-3 pb-1')
            for path, icon, label in items:
                with ui.link(target=path).classes('no-underline text-gray-700 w-full'):
                    with ui.row().classes('items-center gap-3 px-3 py-1.5 rounded w-full hover:bg-gray-200 '
                                          + ('nav-active' if path == current else '')):
                        ui.icon(icon).classes('text-lg')
                        ui.label(label).classes('text-sm')
    ui.on('user_activity', lambda: state.touch())
    ui.run_javascript(AUTO_LOCK_JS)
    ui.timer(30, _check_lock)
    with ui.column().classes('w-full max-w-[1400px] mx-auto p-4 gap-3') as content:
        ui.label(title).classes('text-2xl font-bold')
        yield content


def app_page(path: str, title: str):
    """Register an authenticated page. The builder receives the Analytics
    snapshot (computed off the UI thread) and may be sync or async."""
    def decorator(builder: Callable[[Analytics], Any]):
        @ui.page(path, response_timeout=30)
        async def _page():  # no functools.wraps: FastAPI must not see the builder's signature
            if not state.logged_in():
                ui.navigate.to('/login')
                return
            state.touch()
            with frame(title, path) as content:
                spinner = ui.row().classes('items-center gap-2')
                with spinner:
                    ui.spinner(size='lg')
                    ui.label('Crunching your numbers…').classes('text-gray-500')
            await ui.context.client.connected()
            try:
                a = await run.io_bound(state.analytics)
                spinner.delete()
                with content:
                    result = builder(a)
                    if inspect.isawaitable(result):
                        await result
            except Exception as exc:  # show the problem instead of a blank page
                import logging
                logging.getLogger(__name__).exception('Page %s failed', path)
                spinner.delete()
                with content:
                    ui.label(f'Something went wrong building this page: {exc}').classes('text-red-600')
        return _page
    return decorator


async def compute(fn: Callable, *args) -> Any:
    """Run heavy work (Monte Carlo, stress tests) off the UI event loop."""
    return await run.io_bound(fn, *args)
