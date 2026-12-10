"""Paths and folder layout for the user's data folder.

The data folder is the only place the app reads from or writes to.
Users drop files into ``Inbox/<subfolder>``; the app scans, imports, and
archives them (encrypted) inside ``.vault``.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / 'FinanceData'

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
