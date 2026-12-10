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

"""Paths and folder layout for the user's data folder.

The data folder is the only place the app reads from or writes to.
Users drop files into ``Inbox/<subfolder>``; the app scans, imports, and
archives them (encrypted) inside ``.vault``.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

APP_NAME = 'Finance Command Center'
# True inside the packaged app (PyInstaller). Its code folder is read-only (or a
# temporary folder that is deleted on exit), so data must live elsewhere.
FROZEN = bool(getattr(sys, 'frozen', False))
PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Run from source: data next to the code. Packaged app: a visible folder in
# Documents, so users can find the inbox and drop statements into it.
APP_HOME = Path.home() / 'Documents' / APP_NAME if FROZEN else PROJECT_ROOT
DEFAULT_DATA_DIR = APP_HOME / 'FinanceData'
DEMO_DATA_DIR = Path(os.environ['FINANCE_APP_DEMO_DIR']).expanduser() if os.environ.get('FINANCE_APP_DEMO_DIR') \
    else APP_HOME / 'DemoData'


def app_support_dir() -> Path:
    """Per-user folder for app internals (window session files, logs), not user data."""
    if sys.platform == 'darwin':
        base = Path.home() / 'Library' / 'Application Support'
    elif os.name == 'nt':
        base = Path(os.environ.get('APPDATA') or Path.home() / 'AppData' / 'Roaming')
    else:
        base = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')
    folder = base / APP_NAME
    folder.mkdir(parents=True, exist_ok=True)
    return folder

# Inbox sub-folders. The folder a file sits in is a *hint* for the account
# type; parsers still auto-detect institution and account from the content.
INBOX_FOLDERS: dict[str, str] = {
    'Bank Accounts': 'Checking and savings statements (PDF, CSV, Excel, OFX/QFX, QIF).',
    'Credit Cards': 'Credit card statements (PDF, CSV, Excel, OFX/QFX, QIF).',
    'Investments': 'Brokerage / 401(k) / IRA / HSA holdings exports and statements.',
    'Loans': 'Mortgage, auto, student and personal loan statements.',
    'Manual Data': 'YAML or CSV files: profile, accounts, budgets, goals, insurance, estate, assumptions.',
}

FOLDER_TYPE_HINTS: dict[str, str] = {
    'Bank Accounts': 'checking',
    'Credit Cards': 'credit_card',
    'Investments': 'brokerage',
    'Loans': 'loan',
}

SUPPORTED_EXTENSIONS = {'.csv', '.tsv', '.xlsx', '.xlsm', '.xls', '.ofx', '.qfx', '.qif', '.pdf', '.yaml', '.yml', '.json'}


@dataclass(frozen=True)
class DataPaths:
    root: Path

    @property
    def inbox(self) -> Path:
        return self.root / 'Inbox'

    @property
    def templates(self) -> Path:
        return self.root / 'Templates'

    @property
    def exports(self) -> Path:
        return self.root / 'Exports'

    @property
    def vault(self) -> Path:
        return self.root / '.vault'

    @property
    def vault_header(self) -> Path:
        return self.vault / 'vault.json'

    @property
    def database(self) -> Path:
        return self.vault / 'finance.db.enc'

    @property
    def archive(self) -> Path:
        return self.vault / 'archive'

    @property
    def backups(self) -> Path:
        return self.vault / 'backups'

    def ensure(self) -> None:
        """Create the folder structure (idempotent) and write the inbox guide."""
        for folder in (self.inbox, self.templates, self.exports, self.vault, self.archive, self.backups):
            folder.mkdir(parents=True, exist_ok=True)
        for name, description in INBOX_FOLDERS.items():
            (self.inbox / name).mkdir(exist_ok=True)
            guide = self.inbox / name / 'README.txt'
            if not guide.exists():
                guide.write_text(f'{description}\n\nDrop files here, then press "Scan Inbox" in the app.\n')
        if os.name == 'posix':
            os.chmod(self.vault, 0o700)


def resolve_data_dir(cli_value: str | None = None) -> DataPaths:
    raw = cli_value or os.environ.get('FINANCE_APP_DATA_DIR')
    return DataPaths(Path(raw).expanduser().resolve() if raw else DEFAULT_DATA_DIR)
