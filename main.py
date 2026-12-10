"""Finance Command Center: personal finance dashboard in a native desktop window.

    .venv/bin/python main.py                 # your data in ./FinanceData
    .venv/bin/python main.py --demo          # fictional sample household in ./DemoData
    .venv/bin/python main.py --data-dir PATH # use another data folder
"""
from __future__ import annotations

import argparse
import logging
import secrets
import shutil
import sys
from datetime import date

from nicegui import app, ui
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import PlainTextResponse

from finance_app import __version__
from finance_app.config import PROJECT_ROOT, DataPaths, resolve_data_dir
from finance_app.storage.vault import Vault
from finance_app.ui import register_pages
from finance_app.ui.state import state

DEMO_DIR = PROJECT_ROOT / 'DemoData'
ALLOWED_HOSTS = {'127.0.0.1', 'localhost'}


async def local_only(request, call_next):
    """The UI server listens on 127.0.0.1 only; also reject foreign Host headers
    (DNS-rebinding protection) so no web page can talk to it."""
    host = (request.headers.get('host') or '').rsplit(':', 1)[0].strip('[]')
    if host not in ALLOWED_HOSTS:
        return PlainTextResponse('Forbidden', status_code=403)
    return await call_next(request)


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
    parser.add_argument('--data-dir', help='Folder for your inbox and encrypted vault (default: ./FinanceData)')
    parser.add_argument('--demo', action='store_true', help='Run with a fictional demo household (./DemoData)')
    parser.add_argument('--reset-demo', action='store_true', help='Recreate the demo data from scratch')
    parser.add_argument('--browser', action='store_true',
                        help='Troubleshooting only: open in a browser tab instead of a desktop window')
    parser.add_argument('--port', type=int, default=None)
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format='%(levelname)s %(name)s: %(message)s')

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
    app.on_shutdown(state.lock)
    register_pages()

    print(f'Finance Command Center {__version__}: data folder {paths.root}')
    run_args = dict(
        title='Finance Command Center', host='127.0.0.1', port=args.port, reload=False, show_welcome_message=False,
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
    if sys.version_info < (3, 12):
        sys.exit('Python 3.12+ is required (the project uses 3.14).')
    main()
