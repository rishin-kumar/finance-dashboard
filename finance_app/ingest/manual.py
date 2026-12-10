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

"""Import hand-maintained data from YAML/JSON/CSV files in ``Inbox/Manual Data``.

A single YAML file may contain any of these top-level sections:
``profile``, ``accounts``, ``budgets``, ``goals``, ``insurance``, ``estate``,
``assumptions``. See ``Templates/`` for documented examples.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date
from pathlib import Path

import yaml

from ..engine.categorize import normalize_text
from ..engine.models import TAX_TREATMENT_DEFAULTS
from ..services.profile import MEMBER_DEFAULTS, normalized
from ..storage.db import Store

ACCOUNT_FIELDS = {'name', 'type', 'institution', 'last4', 'owner', 'tax_treatment', 'interest_rate', 'monthly_payment',
                  'credit_limit', 'employer_match_pct', 'employer_match_limit_pct', 'notes', 'closed'}


def _cents(value) -> int | None:
    if value is None or value == '':
        return None
    return round(float(str(value).replace(',', '').replace('$', '')) * 100)


def import_manual_file(store: Store, path: Path, statement_id: int | None = None) -> str:
    """``statement_id`` is the file's row in ``statements``: balances read from the file
    point back to it (and to the entry they came from) so every number is traceable."""
    suffix = path.suffix.lower()
    text = path.read_text()
    if suffix in ('.yaml', '.yml'):
        data = yaml.safe_load(text) or {}
    elif suffix == '.json':
        data = json.loads(text)
    elif suffix in ('.csv', '.tsv'):
        return _import_manual_csv(store, path, text, statement_id)
    else:
        raise ValueError(f'Unsupported manual data file type: {suffix}')
    if not isinstance(data, dict):
        raise ValueError('Expected a mapping with sections like profile:, accounts:, budgets: ...')
    done = []
    known = {'profile', 'accounts', 'budgets', 'goals', 'insurance', 'estate', 'assumptions'}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f'Unknown section(s): {", ".join(sorted(unknown))}. Expected: {", ".join(sorted(known))}.')
    if 'profile' in data:
        current = store.get_profile()
        incoming = data['profile'] or {}
        members_in = incoming.pop('members', None)
        current.update(incoming)
        if members_in is not None:
            existing = {m.get('name'): m for m in current.get('members', [])}
            members = []
            for m in members_in:
                base = dict(existing.get(m.get('name'), MEMBER_DEFAULTS))
                base.update({k: (str(v) if isinstance(v, date) else v) for k, v in m.items()})
                members.append(base)
            current['members'] = members
        store.save_profile(normalized(current))
        done.append('profile')
    if 'accounts' in data:
        today = date.today().isoformat()
        with store.tx() as conn:
            for number, item in enumerate(data['accounts'] or [], start=1):
                fields = {k: v for k, v in item.items() if k in ACCOUNT_FIELDS}
                if not fields.get('name') or not fields.get('type'):
                    raise ValueError('Each account needs at least "name" and "type".')
                fields['type'] = fields['type'].lower()
                fields.setdefault('tax_treatment', TAX_TREATMENT_DEFAULTS.get(fields['type'], 'none'))
                fields.setdefault('source', 'manual')
                if 'last4' in fields and fields['last4'] is not None:
                    fields['last4'] = str(fields['last4'])[-4:]
                account_id = store.upsert_account(fields, conn)
                balance = item.get('balance', item.get('value'))
                where = f'accounts, entry {number} ("{fields["name"]}")'
                if balance is not None:
                    store.set_balance(account_id, str(item.get('as_of') or today), _cents(balance), 'manual', conn,
                                      statement_id, f'{where}, balance')
                for point in item.get('history', []) or []:
                    store.set_balance(account_id, str(point['date']), _cents(point.get('balance', point.get('value'))),
                                      'manual', conn, statement_id, f'{where}, history {point["date"]}')
        done.append(f'{len(data["accounts"] or [])} accounts')
    if 'budgets' in data:
        count = 0
        with store.tx() as conn:
            for month_key, entries in (data['budgets'] or {}).items():
                month = '*' if str(month_key).lower() in ('default', '*', 'monthly') else str(month_key)[:7]
                for category, amount in (entries or {}).items():
                    store.set_budget(category, month, _cents(amount), conn)
                    count += 1
        done.append(f'{count} budget lines')
    if 'goals' in data:
        existing = {g['name']: g['id'] for g in store.rows('goals')}
        with store.tx() as conn:
            for g in data['goals'] or []:
                row = {'id': existing.get(g['name']), 'name': g['name'], 'goal_type': g.get('type', 'other'),
                       'target_cents': _cents(g.get('target')), 'current_cents': _cents(g.get('current', 0)),
                       'target_date': str(g['target_date']) if g.get('target_date') else None,
                       'monthly_contribution_cents': _cents(g.get('monthly_contribution', 0)),
                       'priority': int(g.get('priority', 3)), 'expected_return': g.get('expected_return'),
                       'notes': g.get('notes')}
                store.save_row('goals', row, conn=conn)
        done.append(f'{len(data["goals"] or [])} goals')
    if 'insurance' in data:
        existing = {(p['policy_type'], p['provider'], p['insured']): p['id'] for p in store.rows('insurance')}
        with store.tx() as conn:
            for p in data['insurance'] or []:
                key = (p['type'], p.get('provider'), p.get('insured'))
                beneficiaries = p.get('beneficiaries')
                row = {'id': existing.get(key), 'policy_type': p['type'], 'provider': p.get('provider'),
                       'insured': p.get('insured'), 'coverage_cents': _cents(p.get('coverage')),
                       'premium_cents': _cents(p.get('premium')), 'premium_frequency': p.get('premium_frequency', 'annual'),
                       'beneficiaries': ', '.join(beneficiaries) if isinstance(beneficiaries, list) else beneficiaries,
                       'renewal_date': str(p['renewal_date']) if p.get('renewal_date') else None, 'notes': p.get('notes')}
                store.save_row('insurance', row, conn=conn)
        done.append(f'{len(data["insurance"] or [])} insurance policies')
    if 'estate' in data:
        with store.tx() as conn:
            for e in data['estate'] or []:
                store.save_row('estate_items', {'item': e['item'], 'status': e.get('status', 'complete'),
                                                'last_reviewed': str(e['last_reviewed']) if e.get('last_reviewed') else None,
                                                'location': e.get('location'), 'notes': e.get('notes')}, key='item', conn=conn)
        done.append(f'{len(data["estate"] or [])} estate items')
    if 'assumptions' in data:
        current = store.get_assumptions()
        _deep_update(current, data['assumptions'] or {})
        store.save_assumptions(current)
        done.append('assumptions (new version)')
    return 'Imported ' + ', '.join(done) if done else 'Nothing to import.'


def _deep_update(base: dict, override: dict) -> None:
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_update(base[key], value)
        else:
            base[key] = value


def _import_manual_csv(store: Store, path: Path, text: str, statement_id: int | None = None) -> str:
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise ValueError('CSV is empty.')
    headers = {normalize_text(h): h for h in rows[0]}
    if 'CATEGORY' in headers and ('AMOUNT' in headers or 'BUDGET' in headers):
        amount_col = headers.get('AMOUNT') or headers['BUDGET']
        month_col = headers.get('MONTH')
        with store.tx() as conn:
            for r in rows:
                month = (r.get(month_col) or '*').strip() if month_col else '*'
                store.set_budget(r[headers['CATEGORY']].strip(), month or '*', _cents(r[amount_col]), conn)
        return f'Imported {len(rows)} budget lines'
    if 'ACCOUNT' in headers and 'BALANCE' in headers:
        today = date.today().isoformat()
        with store.tx() as conn:
            for number, r in enumerate(rows, start=2):  # row 1 is the header
                fields = {'name': r[headers['ACCOUNT']].strip(), 'type': (r.get(headers.get('TYPE', ''), '') or 'other_asset').strip().lower(),
                          'source': 'manual'}
                account_id = store.upsert_account(fields, conn)
                store.set_balance(account_id, (r.get(headers.get('DATE', ''), '') or today).strip(),
                                  _cents(r[headers['BALANCE']]), 'manual', conn, statement_id, f'Row {number}')
        return f'Imported {len(rows)} account balances'
    raise ValueError('Manual CSV must be a budget file (Category, Amount[, Month]) or a balance file '
                     '(Account, Type, Balance[, Date]).')
