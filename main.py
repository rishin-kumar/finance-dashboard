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

"""Finance Command Center: personal finance dashboard in a native desktop window.

    .venv/bin/python main.py                 # your data in ./FinanceData
    .venv/bin/python main.py --demo          # fictional sample household in ./DemoData
    .venv/bin/python main.py --data-dir PATH # use another data folder
"""
from __future__ import annotations

import multiprocessing
import os
import sys

from finance_app.config import APP_NAME, DEMO_DATA_DIR, FROZEN, app_support_dir

if FROZEN:
    # Packaged app: NiceGUI reads its storage path at import time, and the working
    # directory of a double-clicked app is not writable, so set it first.
    os.environ.setdefault('NICEGUI_STORAGE_PATH', str(app_support_dir() / 'session'))
    # A windowed app has no console: send output to a log file instead of nowhere
    # (some libraries crash writing to a missing stdout/stderr).
    if sys.stdout is None or sys.stderr is None or not sys.stdout.isatty():
        _log = open(app_support_dir() / 'app.log', 'a', buffering=1, encoding='utf-8')
        sys.stdout = sys.stdout if sys.stdout is not None and sys.stdout.isatty() else _log
        sys.stderr = sys.stderr if sys.stderr is not None and sys.stderr.isatty() else _log

# Offline mode, first thing: from here on the process can only talk to this computer until the
# owner turns offline mode off after signing in (finance_app/netguard.py). The window process the
# app starts re-runs this file, so it is guarded too.
from finance_app import netguard  # noqa: E402

netguard.install()

import argparse  # noqa: E402
import logging  # noqa: E402
import secrets  # noqa: E402
import shutil  # noqa: E402
from datetime import date  # noqa: E402

from nicegui import app, ui  # noqa: E402
from starlette.middleware.base import BaseHTTPMiddleware  # noqa: E402
from starlette.requests import Request  # noqa: E402
from starlette.responses import PlainTextResponse, Response  # noqa: E402

from finance_app import __version__  # noqa: E402
from finance_app.config import DataPaths, resolve_data_dir  # noqa: E402
from finance_app.storage.vault import Vault  # noqa: E402
from finance_app.ui import register_pages  # noqa: E402
from finance_app.ui.state import state  # noqa: E402

DEMO_DIR = DEMO_DATA_DIR
ALLOWED_HOSTS = {'127.0.0.1', 'localhost'}


async def local_only(request, call_next):
    """The UI server listens on 127.0.0.1 only; also reject foreign Host headers
    (DNS-rebinding protection) so no web page can talk to it."""
    host = (request.headers.get('host') or '').rsplit(':', 1)[0].strip('[]')
    if host not in ALLOWED_HOSTS:
        return PlainTextResponse('Forbidden', status_code=403)
    response = await call_next(request)
    # The window may load only from this computer (bank linking is allowed only with offline mode off).
    response.headers['Content-Security-Policy'] = netguard.content_security_policy(online=not netguard.is_offline())
    return response


async def csp_report(request: Request) -> Response:
    """Receives the window's report of a load its policy refused, so it shows up as a blocked attempt."""
    try:
        body = await request.json()
        report = body.get('csp-report', body) if isinstance(body, dict) else {}
        netguard.record_window_block(str(report.get('blocked-uri') or 'unknown'), str(report.get('violated-directive') or ''))
    except Exception:
        pass
    return Response(status_code=204)


def prepare_demo(reset: bool) -> DataPaths:
    from finance_app.demo import DEMO_PASSWORD, DEMO_USER, generate
    from finance_app.ingest.scanner import scan_inbox
    from finance_app.storage.db import Store
    paths = DataPaths(DEMO_DIR)
    if reset and DEMO_DIR.exists():
        shutil.rmtree(DEMO_DIR)
    if not Vault(paths.vault_header).exists:
        paths.ensure()
        print('Creating the demo household (fictional data)…')
        generate(paths, date.today())
        vault = Vault(paths.vault_header)
        data_key, _ = vault.create(DEMO_USER, DEMO_PASSWORD)
        store = Store(paths, data_key, DEMO_USER, 'owner')
        result = scan_inbox(store, paths)
        print(f'Imported {len(result.imported)} demo files.')
        store.close()
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description='Finance Command Center')
    parser.add_argument('--data-dir', help=f'Folder for your inbox and encrypted vault (default: {resolve_data_dir().root})')
    parser.add_argument('--demo', action='store_true', help=f'Run with a fictional demo household ({DEMO_DIR})')
    parser.add_argument('--reset-demo', action='store_true', help='Recreate the demo data from scratch')
    parser.add_argument('--offline', action='store_true',
                        help='Force offline mode: the app can never connect to anything, and the setting cannot be '
                             'changed in the app (same as FINANCE_APP_OFFLINE=1)')
    parser.add_argument('--browser', action='store_true',
                        help='Troubleshooting only: open in a browser tab instead of a desktop window')
    parser.add_argument('--port', type=int, default=None)
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format='%(levelname)s %(name)s: %(message)s')
    if args.offline or os.environ.get('FINANCE_APP_OFFLINE', '').lower() in ('1', 'true', 'yes'):
        netguard.set_forced(True)

    if args.demo or args.reset_demo:
        paths = prepare_demo(args.reset_demo)
        state.demo = True
    else:
        paths = resolve_data_dir(args.data_dir)
    paths.ensure()
    from finance_app.ingest.templates import write_templates
    write_templates(paths)
    state.paths = paths
    state.vault = Vault(paths.vault_header)

    app.add_middleware(BaseHTTPMiddleware, dispatch=local_only)
    app.post('/csp-report')(csp_report)
    app.on_shutdown(state.lock)
    register_pages()

    print(f'Finance Command Center {__version__}: data folder {paths.root}')
    run_args = dict(
        title=APP_NAME, host='127.0.0.1', port=args.port, reload=False, show_welcome_message=False,
        storage_secret=secrets.token_urlsafe(32),   # new each launch: earlier sessions are void after a restart
        favicon='💹', dark=False,
    )
    if args.browser:
        ui.run(show=True, **run_args)
    else:
        app.native.window_args['min_size'] = (1000, 680)
        app.native.window_args['text_select'] = True
        app.native.settings['ALLOW_DOWNLOADS'] = True
        ui.run(native=True, window_size=(1440, 920), **run_args)


if __name__ == '__main__':
    multiprocessing.freeze_support()  # the packaged app starts its window in a child process
    if sys.version_info < (3, 12):
        sys.exit('Python 3.12+ is required (the project uses 3.14).')
    main()
