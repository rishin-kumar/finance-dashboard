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

"""Optional bank connection through Plaid (spec: "where possible").

Off by default. Needs the user's own Plaid developer keys (client id + secret,
entered in Settings and stored encrypted) and explicit consent per connection.
Access tokens are stored only inside the encrypted database, and the user can
disconnect at any time (the item is removed at Plaid too).

Transactions arrive through ``/transactions/sync`` and go through the same
pipeline as statements (dedupe, categorize, transfer matching).

Untested against live Plaid credentials in this repository; sandbox calls are
exercised with Plaid's sandbox environment when keys are provided.
"""
from __future__ import annotations

from datetime import date, datetime

import httpx2

from .. import netguard
from ..storage.db import Store
from .common import ParsedStatement, ParsedTxn
from .scanner import reconcile_transfers, store_statement

ENVIRONMENTS = {'sandbox': 'https://sandbox.plaid.com', 'production': 'https://production.plaid.com'}
TYPE_MAP = {('depository', 'checking'): 'checking', ('depository', 'savings'): 'savings',
            ('depository', 'money market'): 'money_market', ('depository', 'cd'): 'cd', ('depository', 'hsa'): 'hsa',
            ('credit', 'credit card'): 'credit_card', ('loan', 'mortgage'): 'mortgage', ('loan', 'auto'): 'auto_loan',
            ('loan', 'student'): 'student_loan', ('loan', 'home equity'): 'heloc', ('investment', '401k'): '401k',
            ('investment', 'ira'): 'traditional_ira', ('investment', 'roth'): 'roth_ira', ('investment', '529'): '529',
            ('investment', 'brokerage'): 'brokerage', ('investment', 'hsa'): 'hsa'}


class PlaidError(Exception):
    pass


class PlaidClient:
    def __init__(self, client_id: str, secret: str, environment: str = 'sandbox'):
        if not client_id or not secret:
            raise PlaidError('Add your Plaid client id and secret in Settings > Bank connections.')
        self.base = ENVIRONMENTS.get(environment, ENVIRONMENTS['sandbox'])
        self.auth = {'client_id': client_id, 'secret': secret}

    def _post(self, path: str, body: dict) -> dict:
        try:
            netguard.require_online('Bank connections')
            response = httpx2.post(self.base + path, json={**self.auth, **body}, timeout=30)  # TLS (encryption in transit)
        except netguard.OfflineModeError as exc:
            raise PlaidError(str(exc)) from exc
        except httpx2.HTTPError as exc:
            raise PlaidError(f'Could not reach Plaid: {exc}') from exc
        data = response.json() if response.content else {}
        if response.status_code >= 400:
            raise PlaidError(data.get('error_message') or f'Plaid error {response.status_code}')
        return data

    def link_token(self, user_id: str) -> str:
        return self._post('/link/token/create', {'user': {'client_user_id': user_id}, 'client_name': 'Finance Command Center',
                                                 'products': ['transactions'], 'country_codes': ['US'],
                                                 'language': 'en'})['link_token']

    def sandbox_public_token(self) -> str:
        return self._post('/sandbox/public_token/create', {'institution_id': 'ins_109508',
                                                           'initial_products': ['transactions']})['public_token']

    def exchange(self, public_token: str) -> tuple[str, str]:
        data = self._post('/item/public_token/exchange', {'public_token': public_token})
        return data['access_token'], data['item_id']

    def institution_name(self, access_token: str) -> str | None:
        item = self._post('/item/get', {'access_token': access_token}).get('item', {})
        inst = item.get('institution_id')
        if not inst:
            return None
        found = self._post('/institutions/get_by_id', {'institution_id': inst, 'country_codes': ['US']})
        return found.get('institution', {}).get('name')

    def accounts(self, access_token: str) -> list[dict]:
        return self._post('/accounts/balance/get', {'access_token': access_token})['accounts']

    def sync(self, access_token: str, cursor: str | None) -> tuple[list[dict], list[str], str]:
        added, removed = [], []
        while True:
            body = {'access_token': access_token, 'count': 500}
            if cursor:
                body['cursor'] = cursor
            data = self._post('/transactions/sync', body)
            added += data.get('added', []) + data.get('modified', [])
            removed += [r['transaction_id'] for r in data.get('removed', [])]
            cursor = data['next_cursor']
            if not data.get('has_more'):
                return added, removed, cursor

    def remove(self, access_token: str) -> None:
        self._post('/item/remove', {'access_token': access_token})


def client_from_settings(store: Store) -> PlaidClient:
    return PlaidClient(store.get_setting('plaid_client_id') or '', store.get_setting('plaid_secret') or '',
                       store.get_setting('plaid_env') or 'sandbox')


def connect(store: Store, public_token: str) -> int:
    """Exchange a Link public token and record the connection (with consent)."""
    store.require('owner')
    client = client_from_settings(store)
    access_token, item_id = client.exchange(public_token)
    institution = client.institution_name(access_token)
    return store.save_row('connections', {'provider': 'plaid', 'institution': institution, 'item_id': item_id,
                                          'access_token': access_token, 'status': 'active',
                                          'consent_at': datetime.now().isoformat(timespec='seconds'),
                                          'consent_by': store.username})


def sync_connection(store: Store, connection: dict) -> str:
    client = client_from_settings(store)
    token = connection['access_token']
    accounts = client.accounts(token)
    added, removed, cursor = client.sync(token, connection.get('cursor'))
    by_account: dict[str, list[dict]] = {}
    for t in added:
        by_account.setdefault(t['account_id'], []).append(t)
    total = 0
    for acct in accounts:
        acct_type = TYPE_MAP.get((acct.get('type'), (acct.get('subtype') or '').lower()), acct.get('type') or 'checking')
        if acct_type == 'depository':
            acct_type = 'checking'
        is_card_or_loan = acct.get('type') in ('credit', 'loan')
        parsed = ParsedStatement(file_type='plaid', institution=connection.get('institution'), account_type=acct_type,
                                 last4=acct.get('mask'), account_name=acct.get('official_name') or acct.get('name'),
                                 as_of=date.today())
        balance = (acct.get('balances') or {}).get('current')
        if balance is not None:
            parsed.closing_cents = round(float(balance) * 100)
            parsed.closing_ref = 'Current balance reported by the bank connection'
        for t in by_account.get(acct['account_id'], []):
            # Plaid: positive amount = money leaving the account.
            parsed.txns.append(ParsedTxn(date=date.fromisoformat(t['date']), description=t.get('merchant_name') or t['name'],
                                         cents=-round(float(t['amount']) * 100),
                                         statement_category=' > '.join((t.get('personal_finance_category') or {}).values())
                                         if isinstance(t.get('personal_finance_category'), dict) else None,
                                         status='pending' if t.get('pending') else 'posted',
                                         external_id=t['transaction_id'],
                                         location=f'Bank connection transaction {t["transaction_id"]}'))
        if not is_card_or_loan and parsed.closing_cents is not None and parsed.closing_cents < 0:
            parsed.closing_cents = -parsed.closing_cents
        digest = f'plaid:{connection["item_id"]}:{acct["account_id"]}:{datetime.now().isoformat()}'
        result = store_statement(store, parsed, f'Bank connection: {parsed.account_name}', 'Plaid', b'', digest, source='plaid')
        total += result.new_txns
    with store.tx() as conn:
        for txn_id in removed:
            conn.execute('DELETE FROM transactions WHERE external_id = ? AND source = ?', (txn_id, 'plaid'))
        conn.execute('UPDATE connections SET cursor = ?, last_sync = ?, status = ? WHERE id = ?',
                     (cursor, datetime.now().isoformat(timespec='seconds'), 'active', connection['id']))
        store.audit(conn, 'sync', 'connection', connection['id'], {'new': total, 'removed': len(removed)})
    reconcile_transfers(store)
    return f'{total} new transactions from {connection.get("institution") or "the bank"}'


def disconnect(store: Store, connection: dict) -> None:
    """Revoke access at Plaid and delete the stored token. Imported history stays."""
    store.require('owner')
    try:
        client_from_settings(store).remove(connection['access_token'])
    except PlaidError:
        pass  # still delete our copy of the token
    store.delete_row('connections', connection['id'])
