"""Encrypted storage, roles, statement import, dedupe, reconciliation, exports."""
from __future__ import annotations

import zipfile
from datetime import date

import pyotp
import pytest

from finance_app.config import DataPaths
from finance_app.ingest import plaid
from finance_app.ingest.scanner import scan_inbox
from finance_app.ingest.templates import write_templates
from finance_app.services import reports
from finance_app.storage.db import PermissionDenied, Store
from finance_app.storage.vault import AuthError, Vault, VaultError

from .conftest import PASSWORD, TODAY


# --------------------------------------------------------------------------- vault & encryption
def test_database_file_is_encrypted(fresh_store):
    fresh_store.save_profile({'household_name': 'Zebra Household'})
    blob = fresh_store.paths.database.read_bytes()
    assert b'Zebra' not in blob and b'SQLite' not in blob
    key, user = Vault(fresh_store.paths.vault_header).unlock('tester', PASSWORD)
    reopened = Store(fresh_store.paths, key, 'tester', user.role)
    assert reopened.get_profile()['household_name'] == 'Zebra Household'


def test_wrong_password_and_weak_password(fresh_store):
    vault = Vault(fresh_store.paths.vault_header)
    with pytest.raises(AuthError):
        vault.unlock('tester', 'not-the-password')
    with pytest.raises(VaultError):
        vault.add_user(fresh_store.data_key, 'kid', 'short', 'viewer')


def test_recovery_key_resets_password(tmp_path):
    paths = DataPaths(tmp_path)
    paths.ensure()
    vault = Vault(paths.vault_header)
    key, recovery = vault.create('owner1', PASSWORD)
    assert vault.recover(recovery, 'owner1', 'Brand-New-Password-9') == key
    assert Vault(paths.vault_header).unlock('owner1', 'Brand-New-Password-9')[0] == key


def test_totp_required_once_enabled(fresh_store):
    vault = Vault(fresh_store.paths.vault_header)
    secret = Vault.new_totp_secret()
    vault.enable_totp('tester', PASSWORD, secret, pyotp.TOTP(secret).now())
    with pytest.raises(AuthError):
        vault.unlock('tester', PASSWORD)
    assert vault.unlock('tester', PASSWORD, pyotp.TOTP(secret).now())[0] == fresh_store.data_key


def test_viewer_cannot_modify(fresh_store):
    viewer = Store(fresh_store.paths, fresh_store.data_key, 'viewer1', 'viewer')
    with pytest.raises(PermissionDenied):
        viewer.save_profile({'household_name': 'nope'})


def test_secrets_are_redacted_in_audit_log(fresh_store):
    fresh_store.set_setting('anthropic_api_key', 'sk-ant-super-secret')
    details = ' '.join(r['details'] or '' for r in fresh_store.query('SELECT details FROM audit_log'))
    assert 'super-secret' not in details


def test_backup_and_restore(fresh_store):
    fresh_store.save_profile({'household_name': 'Before'})
    backup = fresh_store.backup('test')
    fresh_store.save_profile({'household_name': 'After'})
    fresh_store.restore_backup(backup)
    assert fresh_store.get_profile()['household_name'] == 'Before'


def test_assumptions_are_versioned(fresh_store):
    fresh_store.save_assumptions({'inflation': {'general': 3.0}})
    fresh_store.save_assumptions({'inflation': {'general': 2.5}})
    assert len(fresh_store.assumption_history()) == 2
    assert fresh_store.get_assumptions()['inflation']['general'] == 2.5


# --------------------------------------------------------------------------- import
def test_demo_import_reconciles(demo_store):
    files = demo_store.rows('imported_files', 'imported_at')
    assert files and all(f['status'] == 'imported' for f in files)
    statements = demo_store.rows('statements')
    assert not [s for s in statements if s['reconciled'] == 0], 'a statement failed to reconcile'
    assert demo_store.one('SELECT COUNT(*) AS n FROM transactions')['n'] > 500


def test_rescan_imports_nothing_twice(fresh_demo_store):
    before = fresh_demo_store.one('SELECT COUNT(*) AS n FROM transactions')['n']
    result = scan_inbox(fresh_demo_store, fresh_demo_store.paths)
    assert not result.imported
    assert fresh_demo_store.one('SELECT COUNT(*) AS n FROM transactions')['n'] == before


def test_overlapping_statement_files_are_deduplicated(fresh_demo_store):
    """Re-exporting the same account under another file name must not double count."""
    paths = fresh_demo_store.paths
    before = fresh_demo_store.one('SELECT COUNT(*) AS n FROM transactions')['n']
    source = next(p for p in (paths.inbox / 'Credit Cards').glob('*.csv'))
    copy = source.with_name('re-export-' + source.name)
    copy.write_text(source.read_text() + '\n')  # different bytes, same transactions
    scan_inbox(fresh_demo_store, paths)
    assert fresh_demo_store.one('SELECT COUNT(*) AS n FROM transactions')['n'] == before


def test_card_payments_are_transfers_not_spending(demo):
    payments = [t for t in demo.txns if 'Credit card payment' in t.category]
    assert payments and all(t.kind == 'transfer' and t.spend_cents == 0 for t in payments)


def test_templates_import(fresh_store):
    write_templates(fresh_store.paths)
    for template in fresh_store.paths.templates.glob('*-template.*'):
        (fresh_store.paths.inbox / 'Manual Data' / template.name).write_bytes(template.read_bytes())
    result = scan_inbox(fresh_store, fresh_store.paths)
    assert not result.errors, [f.message for f in result.errors]
    assert fresh_store.get_profile().get('members')


# --------------------------------------------------------------------------- Plaid (mocked)
def test_plaid_sync_maps_signs_and_dedupes(fresh_store, monkeypatch):
    fresh_store.set_setting('plaid_client_id', 'cid')
    fresh_store.set_setting('plaid_secret', 'sec')
    calls = []

    def fake_post(self, path, body):
        calls.append(path)
        if path == '/accounts/balance/get':
            return {'accounts': [{'account_id': 'A1', 'mask': '0000', 'name': 'Plaid Checking', 'type': 'depository',
                                  'subtype': 'checking', 'balances': {'current': 1234.56}}]}
        if path == '/transactions/sync':
            return {'added': [{'transaction_id': 't1', 'account_id': 'A1', 'date': '2026-11-02', 'name': 'COFFEE HOUSE',
                               'amount': 4.5, 'pending': False},
                              {'transaction_id': 't2', 'account_id': 'A1', 'date': '2026-11-03', 'name': 'ACME PAYROLL',
                               'amount': -2500.0, 'pending': False}],
                    'modified': [], 'removed': [], 'next_cursor': 'c1', 'has_more': False}
        raise AssertionError(path)
    monkeypatch.setattr(plaid.PlaidClient, '_post', fake_post)
    conn_id = fresh_store.save_row('connections', {'provider': 'plaid', 'institution': 'Test Bank', 'item_id': 'i1',
                                                   'access_token': 'tok', 'status': 'active'})
    connection = dict(fresh_store.one('SELECT * FROM connections WHERE id = ?', (conn_id,)))
    plaid.sync_connection(fresh_store, connection)
    plaid.sync_connection(fresh_store, connection)  # second sync must not duplicate
    rows = fresh_store.query('SELECT cents FROM transactions ORDER BY cents')
    assert [r['cents'] for r in rows] == [-450, 250000]


# --------------------------------------------------------------------------- exports
def test_reports_are_written(demo, tmp_path):
    xlsx = reports.excel_report(demo, tmp_path)
    pdf = reports.pdf_report(demo, tmp_path, TODAY.year - 1)
    export = reports.full_export(demo, tmp_path)
    assert xlsx.stat().st_size > 10_000 and pdf.read_bytes().startswith(b'%PDF')
    with zipfile.ZipFile(export) as zf:
        names = zf.namelist()
        assert 'transactions.csv' in names and 'profile.json' in names
        assert 'api_key' not in zf.read('settings.json').decode()
