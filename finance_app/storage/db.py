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

"""Encrypted SQLite store.

The database lives only in memory while the app is unlocked. On every
commit it is serialized, encrypted with the vault data key (AES-256-GCM)
and atomically written to ``.vault/finance.db.enc``. Plain-text database
bytes never touch the disk.

Every mutation goes through :class:`Store` methods that write an audit-log
row (who, what, when, before/after).
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

from ..config import DataPaths
from .vault import atomic_write, decrypt, encrypt, role_allows

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS profile (id INTEGER PRIMARY KEY CHECK (id = 1), data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assumptions (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, created_by TEXT, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, institution TEXT, type TEXT NOT NULL,
    last4 TEXT, owner TEXT DEFAULT 'Joint', tax_treatment TEXT DEFAULT 'none', interest_rate REAL,
    monthly_payment REAL, credit_limit REAL, employer_match_pct REAL, employer_match_limit_pct REAL,
    closed INTEGER DEFAULT 0, source TEXT, external_id TEXT, notes TEXT, created_at TEXT,
    UNIQUE (institution, type, last4)
);
CREATE TABLE IF NOT EXISTS balances (
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    date TEXT NOT NULL, cents INTEGER NOT NULL, source TEXT NOT NULL, UNIQUE (account_id, date, source)
);
CREATE TABLE IF NOT EXISTS statements (
    id INTEGER PRIMARY KEY AUTOINCREMENT, file_hash TEXT UNIQUE, file_name TEXT, file_type TEXT, institution TEXT,
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL, period_start TEXT, period_end TEXT,
    opening_cents INTEGER, closing_cents INTEGER, txn_count INTEGER, new_txn_count INTEGER,
    duplicate_count INTEGER, reconciled INTEGER, reconcile_diff_cents INTEGER, reconcile_note TEXT,
    imported_at TEXT, archive_name TEXT, status TEXT, message TEXT
);
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    statement_id INTEGER REFERENCES statements(id) ON DELETE SET NULL, date TEXT NOT NULL,
    description TEXT NOT NULL, merchant TEXT, cents INTEGER NOT NULL, category TEXT NOT NULL,
    kind TEXT NOT NULL, status TEXT DEFAULT 'posted', external_id TEXT, dedupe_key TEXT UNIQUE,
    source TEXT, category_source TEXT, transfer_group TEXT, member TEXT, notes TEXT,
    review_flag TEXT, created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_txn_date ON transactions(date);
CREATE INDEX IF NOT EXISTS ix_txn_account ON transactions(account_id, date);
CREATE INDEX IF NOT EXISTS ix_txn_merchant ON transactions(merchant);
CREATE TABLE IF NOT EXISTS merchant_rules (merchant TEXT PRIMARY KEY, category TEXT NOT NULL, created_at TEXT, created_by TEXT);
CREATE TABLE IF NOT EXISTS custom_categories (name TEXT PRIMARY KEY, essential INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS budgets (
    id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT NOT NULL, month TEXT NOT NULL, cents INTEGER NOT NULL,
    UNIQUE (category, month)
);
CREATE TABLE IF NOT EXISTS holdings (
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    symbol TEXT, name TEXT, asset_class TEXT, quantity REAL, price REAL, value_cents INTEGER, cost_basis_cents INTEGER,
    expense_ratio REAL, sector TEXT, region TEXT, as_of TEXT, source TEXT, UNIQUE (account_id, symbol)
);
CREATE TABLE IF NOT EXISTS investment_txns (
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    date TEXT, symbol TEXT, action TEXT, quantity REAL, cents INTEGER, realized_gain_cents INTEGER,
    dedupe_key TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, goal_type TEXT, target_cents INTEGER, current_cents INTEGER,
    target_date TEXT, monthly_contribution_cents INTEGER, priority INTEGER DEFAULT 3, expected_return REAL,
    linked_accounts TEXT, notes TEXT
);
CREATE TABLE IF NOT EXISTS insurance (
    id INTEGER PRIMARY KEY AUTOINCREMENT, policy_type TEXT NOT NULL, provider TEXT, insured TEXT,
    coverage_cents INTEGER, premium_cents INTEGER, premium_frequency TEXT, beneficiaries TEXT,
    renewal_date TEXT, notes TEXT
);
CREATE TABLE IF NOT EXISTS estate_items (
    item TEXT PRIMARY KEY, status TEXT DEFAULT 'missing', last_reviewed TEXT, location TEXT, notes TEXT
);
CREATE TABLE IF NOT EXISTS alerts (
    key TEXT PRIMARY KEY, alert_type TEXT, severity TEXT, message TEXT, first_seen TEXT, last_seen TEXT,
    last_notified TEXT, dismissed INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, username TEXT, action TEXT, entity TEXT, entity_id TEXT, details TEXT
);
CREATE TABLE IF NOT EXISTS forecast_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, model TEXT, model_version TEXT, seed INTEGER, inputs_hash TEXT,
    summary TEXT
);
CREATE TABLE IF NOT EXISTS plan_snapshots (year INTEGER PRIMARY KEY, created_at TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS health_scores (month TEXT PRIMARY KEY, score REAL, components TEXT);
CREATE TABLE IF NOT EXISTS annual_reviews (year INTEGER PRIMARY KEY, created_at TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS connections (
    id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT, institution TEXT, item_id TEXT, access_token TEXT,
    consent_at TEXT, consent_by TEXT, status TEXT, cursor TEXT, last_sync TEXT
);
CREATE TABLE IF NOT EXISTS imported_files (
    file_hash TEXT PRIMARY KEY, file_name TEXT, folder TEXT, imported_at TEXT, status TEXT, message TEXT, kind TEXT
);
"""

# Columns added after the first release. ``_migrate`` adds any that an older
# database is missing (CREATE TABLE IF NOT EXISTS never alters a table).
# They record provenance: which imported file (``statement_id``) and where in it
# (``source_ref``: "Row 14", "Page 2, line 31", ...) each record came from.
MIGRATIONS: list[tuple[str, str, str]] = [
    ('transactions', 'source_ref', 'TEXT'),
    ('balances', 'statement_id', 'INTEGER'),
    ('balances', 'source_ref', 'TEXT'),
    ('holdings', 'statement_id', 'INTEGER'),
    ('holdings', 'source_ref', 'TEXT'),
    ('investment_txns', 'statement_id', 'INTEGER'),
    ('statements', 'folder', 'TEXT'),
]


def _migrate(conn: sqlite3.Connection) -> None:
    for table, column, decl in MIGRATIONS:
        existing = {r[1] for r in conn.execute(f'PRAGMA table_info({table})').fetchall()}
        if column not in existing:
            conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} {decl}')
    conn.execute('CREATE INDEX IF NOT EXISTS ix_txn_statement ON transactions(statement_id)')
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))

DEFAULT_SETTINGS: dict[str, Any] = {
    'auto_lock_minutes': 10,
    'backup_keep': 14,
    'statement_retention_years': 0,       # 0 = keep forever
    'transaction_retention_years': 0,     # 0 = keep forever
    'remove_originals_after_import': False,
    'scan_on_startup': True,
    'alert_min_severity': 'info',          # info | warning | critical
    'alert_repeat_days': 7,                # how often the same alert may notify again
    'alert_disabled_types': [],
    'emergency_fund_months': 0,            # 0 = recommended automatically
    'monte_carlo_runs': 5000,
    'ai_enabled': False,                   # Claude advisor: off until the user consents
    'ai_consent_at': None,
    'plaid_env': 'sandbox',
    'plaid_client_id': '',
    'cash_withdrawals_are_spending': True,
    'offline_mode': True,                  # no network at all (finance_app/netguard.py); the owner can turn it off
}


_ACCOUNT_KEY_SQL = ("SELECT * FROM accounts WHERE IFNULL(institution, '') = IFNULL(?, '') AND type = ? "
                    "AND IFNULL(last4, '') = IFNULL(?, '')")


class PermissionDenied(Exception):
    pass


class Store:
    """In-memory SQLite database persisted encrypted. Thread-safe via a lock."""

    def __init__(self, paths: DataPaths, data_key: bytes, username: str, role: str):
        self.paths = paths
        self._key = data_key
        self.username = username
        self.role = role
        self._lock = threading.RLock()
        self.version = 0  # bumped on every commit; analytics caches key on it
        self.conn = sqlite3.connect(':memory:', check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        if paths.database.exists():
            plaintext = decrypt(data_key, paths.database.read_bytes(), 'database')
            self.conn.deserialize(plaintext)
        self.conn.execute('PRAGMA foreign_keys = ON')
        self.conn.executescript(SCHEMA)
        _migrate(self.conn)
        self.conn.commit()
        self._persist()

    # ---- core --------------------------------------------------------
    @property
    def data_key(self) -> bytes:
        return self._key

    def require(self, needed: str) -> None:
        if not role_allows(self.role, needed):
            raise PermissionDenied(f'Your role ({self.role}) cannot do this; {needed} access is required.')

    @contextmanager
    def tx(self, needed: str = 'editor', bump: bool = True) -> Iterator[sqlite3.Connection]:
        """A write transaction: checks the role, commits, encrypts to disk.

        ``bump=False`` is for bookkeeping writes (alert state, forecast logs, derived
        snapshots) that do not change the financial data, so cached analytics stay valid."""
        self.require(needed)
        with self._lock:
            try:
                yield self.conn
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
            if bump:
                self.version += 1
            self._persist()

    def _persist(self) -> None:
        with self._lock:
            blob = encrypt(self._key, self.conn.serialize(), 'database')
            atomic_write(self.paths.database, blob)

    def query(self, sql: str, params: tuple | list = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, params).fetchall()

    def one(self, sql: str, params: tuple | list = ()) -> sqlite3.Row | None:
        with self._lock:
            return self.conn.execute(sql, params).fetchone()

    def audit(self, conn: sqlite3.Connection, action: str, entity: str, entity_id: Any = None, details: Any = None) -> None:
        conn.execute('INSERT INTO audit_log(ts, username, action, entity, entity_id, details) VALUES (?,?,?,?,?,?)',
                     (datetime.now().isoformat(timespec='seconds'), self.username, action, entity,
                      None if entity_id is None else str(entity_id), json.dumps(details, default=str) if details else None))

    def close(self) -> None:
        with self._lock:
            self._persist()
            self.conn.close()
            self._key = b''

    # ---- backups / disaster recovery ---------------------------------
    def backup(self, label: str = 'auto') -> Path:
        with self._lock:
            stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
            target = self.paths.backups / f'finance-{stamp}-{label}.db.enc'
            atomic_write(target, encrypt(self._key, self.conn.serialize(), 'database'))
        keep = int(self.get_setting('backup_keep'))
        backups = sorted(self.paths.backups.glob('finance-*.db.enc'))
        for old in backups[:-keep] if keep > 0 else []:
            old.unlink(missing_ok=True)
        return target

    def list_backups(self) -> list[Path]:
        return sorted(self.paths.backups.glob('finance-*.db.enc'), reverse=True)

    def restore_backup(self, backup: Path) -> None:
        self.require('owner')
        plaintext = decrypt(self._key, backup.read_bytes(), 'database')
        self.backup('pre-restore')
        with self._lock:
            self.conn.deserialize(plaintext)
            self.conn.execute('PRAGMA foreign_keys = ON')
            self.conn.executescript(SCHEMA)
            _migrate(self.conn)
            self.audit(self.conn, 'restore', 'database', details={'backup': backup.name})
            self.conn.commit()
            self.version += 1
            self._persist()

    # ---- settings ----------------------------------------------------
    def get_setting(self, key: str) -> Any:
        row = self.one('SELECT value FROM settings WHERE key = ?', (key,))
        return json.loads(row['value']) if row else DEFAULT_SETTINGS.get(key)

    def all_settings(self) -> dict[str, Any]:
        merged = dict(DEFAULT_SETTINGS)
        merged.update({r['key']: json.loads(r['value']) for r in self.query('SELECT key, value FROM settings')})
        return merged

    def set_setting(self, key: str, value: Any) -> None:
        with self.tx('owner') as conn:
            conn.execute('INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)', (key, json.dumps(value)))
            secret = any(word in key for word in ('api_key', 'secret', 'token', 'password'))
            self.audit(conn, 'update', 'setting', key, {'value': '[redacted]' if secret else value})

    # ---- profile & assumptions --------------------------------------
    def get_profile(self) -> dict:
        row = self.one('SELECT data FROM profile WHERE id = 1')
        return json.loads(row['data']) if row else {}

    def save_profile(self, data: dict) -> None:
        with self.tx() as conn:
            conn.execute('INSERT OR REPLACE INTO profile(id, data) VALUES (1, ?)', (json.dumps(data, default=str),))
            self.audit(conn, 'update', 'profile')

    def get_assumptions(self) -> dict:
        row = self.one('SELECT data FROM assumptions ORDER BY id DESC LIMIT 1')
        return json.loads(row['data']) if row else {}

    def assumption_history(self) -> list[sqlite3.Row]:
        return self.query('SELECT id, created_at, created_by FROM assumptions ORDER BY id DESC')

    def save_assumptions(self, data: dict) -> None:
        """Assumptions are versioned: every save is a new row; old ones are kept."""
        with self.tx() as conn:
            conn.execute('INSERT INTO assumptions(created_at, created_by, data) VALUES (?,?,?)',
                         (datetime.now().isoformat(timespec='seconds'), self.username, json.dumps(data)))
            self.audit(conn, 'update', 'assumptions')

    # ---- accounts & balances -----------------------------------------
    def accounts(self, include_closed: bool = True) -> list[dict]:
        sql = 'SELECT * FROM accounts' + ('' if include_closed else ' WHERE closed = 0') + ' ORDER BY type, name'
        return [dict(r) for r in self.query(sql)]

    def find_account(self, institution: str | None, acct_type: str, last4: str | None) -> dict | None:
        row = self.one(_ACCOUNT_KEY_SQL, (institution, acct_type, last4))
        return dict(row) if row else None

    def upsert_account(self, fields: dict, conn: sqlite3.Connection | None = None) -> int:
        def _do(c: sqlite3.Connection) -> int:
            existing = None
            if fields.get('id'):
                existing = c.execute('SELECT * FROM accounts WHERE id = ?', (fields['id'],)).fetchone()
            elif fields.get('name') and not fields.get('last4'):
                existing = c.execute('SELECT * FROM accounts WHERE name = ? AND type = ?',
                                     (fields['name'], fields['type'])).fetchone()
            if existing is None:
                existing = c.execute(_ACCOUNT_KEY_SQL,
                                     (fields.get('institution'), fields['type'], fields.get('last4'))).fetchone()
            cols = [k for k in fields if k != 'id']
            if existing:
                if cols:
                    c.execute(f'UPDATE accounts SET {", ".join(f"{k} = ?" for k in cols)} WHERE id = ?',
                              [fields[k] for k in cols] + [existing['id']])
                self.audit(c, 'update', 'account', existing['id'], {k: fields[k] for k in cols})
                return existing['id']
            fields.setdefault('created_at', datetime.now().isoformat(timespec='seconds'))
            cols = [k for k in fields if k != 'id']
            cur = c.execute(f'INSERT INTO accounts({", ".join(cols)}) VALUES ({", ".join("?" for _ in cols)})',
                            [fields[k] for k in cols])
            self.audit(c, 'create', 'account', cur.lastrowid, fields)
            return cur.lastrowid
        if conn is not None:
            return _do(conn)
        with self.tx() as c:
            return _do(c)

    def delete_account(self, account_id: int) -> None:
        with self.tx('owner') as conn:
            conn.execute('DELETE FROM accounts WHERE id = ?', (account_id,))
            self.audit(conn, 'delete', 'account', account_id)

    def merge_accounts(self, keep_id: int, remove_id: int) -> None:
        with self.tx() as conn:
            for table in ('transactions', 'balances', 'holdings', 'investment_txns'):
                conn.execute(f'UPDATE OR IGNORE {table} SET account_id = ? WHERE account_id = ?', (keep_id, remove_id))
            conn.execute('UPDATE statements SET account_id = ? WHERE account_id = ?', (keep_id, remove_id))
            conn.execute('DELETE FROM accounts WHERE id = ?', (remove_id,))
            self.audit(conn, 'merge', 'account', keep_id, {'merged': remove_id})

    def set_balance(self, account_id: int, on: date | str, cents: int, source: str = 'manual',
                    conn: sqlite3.Connection | None = None, statement_id: int | None = None,
                    source_ref: str | None = None) -> None:
        """``statement_id``/``source_ref`` record the file and place a balance came from
        (None for a balance typed into the app)."""
        def _do(c: sqlite3.Connection) -> None:
            c.execute('INSERT OR REPLACE INTO balances(account_id, date, cents, source, statement_id, source_ref) '
                      'VALUES (?,?,?,?,?,?)', (account_id, str(on), int(cents), source, statement_id, source_ref))
            self.audit(c, 'set', 'balance', account_id, {'date': str(on), 'cents': cents, 'source': source})
        if conn is not None:
            _do(conn)
        else:
            with self.tx() as c:
                _do(c)

    def balances(self, account_id: int | None = None) -> list[dict]:
        if account_id is None:
            return [dict(r) for r in self.query('SELECT * FROM balances ORDER BY date')]
        return [dict(r) for r in self.query('SELECT * FROM balances WHERE account_id = ? ORDER BY date', (account_id,))]

    # ---- transactions ------------------------------------------------
    def transactions(self, where: str = '', params: tuple = ()) -> list[dict]:
        sql = ('SELECT t.*, a.type AS account_type, a.name AS account_name, a.owner AS account_owner '
               'FROM transactions t JOIN accounts a ON a.id = t.account_id')
        if where:
            sql += f' WHERE {where}'
        return [dict(r) for r in self.query(sql + ' ORDER BY t.date, t.id', params)]

    def update_transaction(self, txn_id: int, **fields: Any) -> None:
        with self.tx() as conn:
            before = conn.execute('SELECT * FROM transactions WHERE id = ?', (txn_id,)).fetchone()
            if before is None:
                return
            conn.execute(f'UPDATE transactions SET {", ".join(f"{k} = ?" for k in fields)} WHERE id = ?',
                         [*fields.values(), txn_id])
            self.audit(conn, 'update', 'transaction', txn_id,
                       {'before': {k: before[k] for k in fields}, 'after': fields})

    def delete_transactions(self, ids: list[int]) -> None:
        with self.tx() as conn:
            conn.executemany('DELETE FROM transactions WHERE id = ?', [(i,) for i in ids])
            self.audit(conn, 'delete', 'transaction', None, {'ids': ids})

    def merchant_rules(self) -> dict[str, str]:
        return {r['merchant']: r['category'] for r in self.query('SELECT merchant, category FROM merchant_rules')}

    def learn_merchant_rule(self, merchant: str, category: str, conn: sqlite3.Connection) -> None:
        conn.execute('INSERT OR REPLACE INTO merchant_rules(merchant, category, created_at, created_by) VALUES (?,?,?,?)',
                     (merchant, category, datetime.now().isoformat(timespec='seconds'), self.username))
        self.audit(conn, 'learn', 'merchant_rule', merchant, {'category': category})

    def custom_categories(self) -> list[dict]:
        return [dict(r) for r in self.query('SELECT * FROM custom_categories ORDER BY name')]

    def add_custom_category(self, name: str, essential: bool = False) -> None:
        with self.tx() as conn:
            conn.execute('INSERT OR REPLACE INTO custom_categories(name, essential) VALUES (?, ?)', (name, int(essential)))
            self.audit(conn, 'create', 'category', name)

    # ---- budgets -----------------------------------------------------
    def budgets(self) -> list[dict]:
        return [dict(r) for r in self.query('SELECT * FROM budgets ORDER BY category, month')]

    def set_budget(self, category: str, month: str, cents: int | None, conn: sqlite3.Connection | None = None) -> None:
        """``month`` is ``YYYY-MM`` for a specific month or ``*`` for the default."""
        def _do(c: sqlite3.Connection) -> None:
            if cents is None:
                c.execute('DELETE FROM budgets WHERE category = ? AND month = ?', (category, month))
            else:
                c.execute('INSERT OR REPLACE INTO budgets(category, month, cents) VALUES (?,?,?)', (category, month, int(cents)))
            self.audit(c, 'set', 'budget', f'{category}@{month}', {'cents': cents})
        if conn is not None:
            _do(conn)
        else:
            with self.tx() as c:
                _do(c)

    # ---- simple CRUD tables -----------------------------------------
    def rows(self, table: str, order: str = 'id') -> list[dict]:
        assert table in {'goals', 'insurance', 'estate_items', 'holdings', 'investment_txns', 'statements',
                         'connections', 'imported_files', 'alerts', 'audit_log', 'forecast_runs', 'health_scores',
                         'annual_reviews', 'plan_snapshots'}
        return [dict(r) for r in self.query(f'SELECT * FROM {table} ORDER BY {order}')]

    def save_row(self, table: str, fields: dict, key: str = 'id', conn: sqlite3.Connection | None = None) -> Any:
        assert table in {'goals', 'insurance', 'estate_items', 'holdings', 'connections'}

        def _do(c: sqlite3.Connection) -> Any:
            cols = list(fields)
            if fields.get(key) is not None and c.execute(f'SELECT 1 FROM {table} WHERE {key} = ?', (fields[key],)).fetchone():
                sets = [k for k in cols if k != key]
                c.execute(f'UPDATE {table} SET {", ".join(f"{k} = ?" for k in sets)} WHERE {key} = ?',
                          [fields[k] for k in sets] + [fields[key]])
                self.audit(c, 'update', table, fields[key], {k: fields[k] for k in sets if k != 'access_token'})
                return fields[key]
            if key == 'id':
                cols = [k for k in cols if k != 'id']
            cur = c.execute(f'INSERT INTO {table}({", ".join(cols)}) VALUES ({", ".join("?" for _ in cols)})',
                            [fields[k] for k in cols])
            ident = cur.lastrowid if key == 'id' else fields[key]
            self.audit(c, 'create', table, ident, {k: fields[k] for k in cols if k != 'access_token'})
            return ident
        if conn is not None:
            return _do(conn)
        with self.tx() as c:
            return _do(c)

    def delete_row(self, table: str, key_value: Any, key: str = 'id') -> None:
        assert table in {'goals', 'insurance', 'estate_items', 'holdings', 'connections', 'statements'}
        with self.tx() as conn:
            conn.execute(f'DELETE FROM {table} WHERE {key} = ?', (key_value,))
            self.audit(conn, 'delete', table, key_value)

    # ---- JSON blobs keyed by year/month -------------------------------
    def put_json(self, table: str, key_col: str, key: Any, data: Any, extra: dict | None = None) -> None:
        assert table in {'plan_snapshots', 'annual_reviews', 'health_scores'}
        with self.tx('viewer', bump=False) as conn:  # derived data: any role may refresh it
            if table == 'health_scores':
                conn.execute('INSERT OR REPLACE INTO health_scores(month, score, components) VALUES (?,?,?)',
                             (key, extra['score'], json.dumps(data, default=str)))
            else:
                conn.execute(f'INSERT OR REPLACE INTO {table}({key_col}, created_at, data) VALUES (?,?,?)',
                             (key, datetime.now().isoformat(timespec='seconds'), json.dumps(data, default=str)))

    def get_json(self, table: str, key_col: str, key: Any) -> Any:
        assert table in {'plan_snapshots', 'annual_reviews'}
        row = self.one(f'SELECT data FROM {table} WHERE {key_col} = ?', (key,))
        return json.loads(row['data']) if row else None

    def log_forecast(self, model: str, version: str, seed: int, inputs_hash: str, summary: dict) -> None:
        with self.tx('viewer', bump=False) as conn:
            conn.execute('INSERT INTO forecast_runs(ts, model, model_version, seed, inputs_hash, summary) VALUES (?,?,?,?,?,?)',
                         (datetime.now().isoformat(timespec='seconds'), model, version, seed, inputs_hash,
                          json.dumps(summary, default=str)))

    # ---- deletion & retention ---------------------------------------
    def apply_retention(self) -> dict[str, int]:
        """Delete data older than the configured retention windows."""
        removed = {'transactions': 0, 'statements': 0}
        txn_years = int(self.get_setting('transaction_retention_years') or 0)
        stmt_years = int(self.get_setting('statement_retention_years') or 0)
        today = date.today()
        with self.tx('viewer') as conn:
            if txn_years:
                cutoff = (today - timedelta(days=round(365.25 * txn_years))).isoformat()
                removed['transactions'] = conn.execute('DELETE FROM transactions WHERE date < ?', (cutoff,)).rowcount
            if stmt_years:
                cutoff = (today - timedelta(days=round(365.25 * stmt_years))).isoformat()
                for row in conn.execute('SELECT id, archive_name FROM statements WHERE imported_at < ?', (cutoff,)).fetchall():
                    if row['archive_name']:
                        (self.paths.archive / row['archive_name']).unlink(missing_ok=True)
                    conn.execute('UPDATE statements SET archive_name = NULL WHERE id = ?', (row['id'],))
                    removed['statements'] += 1
            if any(removed.values()):
                self.audit(conn, 'retention', 'database', details=removed)
        return removed

    def wipe_all_data(self) -> None:
        """Permanently delete all financial data (owner only). Vault users stay."""
        self.require('owner')
        with self._lock:
            tables = [r['name'] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                                           "AND name NOT LIKE 'sqlite_%'").fetchall()]
            for table in tables:
                if table not in {'meta', 'settings', 'audit_log'}:
                    self.conn.execute(f'DELETE FROM {table}')
            self.audit(self.conn, 'wipe', 'database')
            self.conn.commit()
            self.version += 1
            self._persist()
        for archived in self.paths.archive.glob('*'):
            archived.unlink(missing_ok=True)

    # ---- encrypted document archive ---------------------------------
    def archive_file(self, file_hash: str, data: bytes) -> str:
        name = f'{file_hash}.bin'
        atomic_write(self.paths.archive / name, encrypt(self._key, data, 'archive'))
        return name

    def read_archived(self, name: str) -> bytes:
        return decrypt(self._key, (self.paths.archive / name).read_bytes(), 'archive')
