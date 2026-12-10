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

"""OFX / QFX (SGML 1.x and XML 2.x) and QIF parsers. No third-party deps."""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from .common import (ParsedHolding, ParsedInvestmentTxn, ParsedStatement, ParsedTxn, detect_account_type,
                     detect_institution,
                     fix_credit_card_signs, parse_amount)

_TAG = re.compile(r'<([A-Z0-9.]+)>([^<\r\n]*)', re.I)


def _blocks(text: str, tag: str) -> list[str]:
    return re.findall(rf'<{tag}>(.*?)</{tag}>', text, re.S | re.I)


def _value(block: str, tag: str) -> str | None:
    match = re.search(rf'<{tag}>([^<\r\n]*)', block, re.I)
    return match.group(1).strip() if match and match.group(1).strip() else None


def _ofx_date(value: str | None) -> date | None:
    if not value or len(value) < 8:
        return None
    try:
        return date(int(value[0:4]), int(value[4:6]), int(value[6:8]))
    except ValueError:
        return None


def _ofx_amount(value: str | None) -> int | None:
    if value is None:
        return None
    return parse_amount(value.replace(',', '.') if value.count(',') == 1 and '.' not in value else value)


def parse_ofx(path: Path, folder_hint: str | None = None) -> ParsedStatement:
    raw = path.read_bytes()
    text = raw.decode('utf-8', errors='replace')
    if '<OFX>' not in text.upper():
        raise ValueError('Not a valid OFX/QFX file (no <OFX> element).')
    body = text[text.upper().index('<OFX>'):]
    statement = ParsedStatement(file_type='ofx')
    org = _value(body, 'ORG')
    statement.institution = detect_institution(org or '', path.stem) or (org.title() if org else None)
    statement.account_name = None
    if re.search(r'<CCSTMTRS>', body, re.I):
        statement.account_type = 'credit_card'
    elif re.search(r'<INVSTMTRS>', body, re.I):
        statement.account_type = 'brokerage'
    else:
        acct_type = (_value(body, 'ACCTTYPE') or '').upper()
        statement.account_type = {'CHECKING': 'checking', 'SAVINGS': 'savings', 'MONEYMRKT': 'money_market',
                                  'CREDITLINE': 'heloc', 'CD': 'cd'}.get(acct_type, folder_hint or 'checking')
    acct_id = _value(body, 'ACCTID')
    if acct_id:
        statement.last4 = re.sub(r'\D', '', acct_id)[-4:] or acct_id[-4:]
    statement.period_start = _ofx_date(_value(body, 'DTSTART'))
    statement.period_end = _ofx_date(_value(body, 'DTEND'))
    for number, block in enumerate(_blocks(body, 'STMTTRN') or _sgml_blocks(body, 'STMTTRN'), start=1):
        when = _ofx_date(_value(block, 'DTPOSTED') or _value(block, 'DTUSER'))
        cents = _ofx_amount(_value(block, 'TRNAMT'))
        if when is None or cents is None:
            continue
        name = _value(block, 'NAME') or ''
        memo = _value(block, 'MEMO') or ''
        description = name if not memo or memo in name else f'{name} {memo}'.strip()
        fitid = _value(block, 'FITID')
        statement.txns.append(ParsedTxn(date=when, description=description or 'Unknown', cents=cents,
                                        external_id=fitid, type_hint=_value(block, 'TRNTYPE'),
                                        location=f'Transaction {number}' + (f' (FITID {fitid})' if fitid else '')))
    ledger = _blocks(body, 'LEDGERBAL') or _sgml_blocks(body, 'LEDGERBAL')
    if ledger:
        balance = _ofx_amount(_value(ledger[0], 'BALAMT'))
        statement.as_of = _ofx_date(_value(ledger[0], 'DTASOF'))
        if balance is not None:
            # OFX reports card balances as negative (owed); we store liabilities as positive owed.
            statement.closing_cents = -balance if statement.account_type == 'credit_card' else balance
            statement.closing_ref = 'Ledger balance (LEDGERBAL)'
    if statement.account_type == 'credit_card':
        fix_credit_card_signs(statement.txns)
    if statement.account_type == 'brokerage':
        _parse_investments(body, statement)
    statement.txns.sort(key=lambda t: t.date)
    if statement.closing_cents is not None and statement.txns:
        total = sum(t.cents for t in statement.txns)
        statement.opening_cents = (statement.closing_cents + total if statement.account_type == 'credit_card'
                                   else statement.closing_cents - total)
        statement.opening_ref = 'Derived: ledger balance minus the transactions in the file'
    if not statement.txns and not statement.holdings:
        raise ValueError('The OFX file contains no transactions or positions.')
    return statement


def _sgml_blocks(text: str, tag: str) -> list[str]:
    """SGML OFX may omit closing tags on leaf elements but keeps aggregates closed;
    this handles files that also omit aggregate closers by splitting on the opener."""
    parts = re.split(rf'<{tag}>', text, flags=re.I)[1:]
    return [p.split('</')[0] if f'</{tag}>' not in p.upper() else p for p in parts]


def _parse_investments(body: str, statement: ParsedStatement) -> None:
    securities: dict[str, tuple[str, str]] = {}
    for info in _blocks(body, 'SECINFO'):
        unique = _value(info, 'UNIQUEID')
        if unique:
            securities[unique] = (_value(info, 'TICKER') or unique, _value(info, 'SECNAME') or unique)
    for tag, asset_class in (('POSSTOCK', 'stock'), ('POSMF', 'fund'), ('POSDEBT', 'bond'), ('POSOPT', 'other'),
                             ('POSOTHER', 'other')):
        for block in _blocks(body, tag):
            unique = _value(block, 'UNIQUEID') or ''
            ticker, name = securities.get(unique, (unique, unique))
            units = float(_value(block, 'UNITS') or 0)
            price = float(_value(block, 'UNITPRICE') or 0)
            value = _ofx_amount(_value(block, 'MKTVAL')) or round(units * price * 100)
            statement.holdings.append(ParsedHolding(symbol=ticker.upper(), name=name, quantity=units, price=price,
                                                    value_cents=value, asset_class=asset_class,
                                                    location=f'Position {ticker.upper()} ({tag})'))
    cash = _ofx_amount(_value(body, 'AVAILCASH'))
    if cash:
        statement.holdings.append(ParsedHolding(symbol='CASH', name='Cash & sweep', quantity=cash / 100, price=1.0,
                                                value_cents=cash, asset_class='cash', location='Available cash (AVAILCASH)'))
    for tag, action in (('BUYMF', 'buy'), ('BUYSTOCK', 'buy'), ('SELLMF', 'sell'), ('SELLSTOCK', 'sell'),
                        ('INCOME', 'income'), ('REINVEST', 'reinvest')):
        for block in _blocks(body, tag):
            when = _ofx_date(_value(block, 'DTTRADE'))
            unique = _value(block, 'UNIQUEID') or ''
            ticker = securities.get(unique, (unique, unique))[0]
            if when:
                statement.investment_txns.append(ParsedInvestmentTxn(
                    date=when, symbol=ticker.upper(), action=action, quantity=float(_value(block, 'UNITS') or 0),
                    cents=_ofx_amount(_value(block, 'TOTAL')) or 0))
    if statement.holdings:
        statement.closing_cents = sum(h.value_cents for h in statement.holdings)
        statement.closing_ref = 'Sum of the positions listed'


def parse_qif(path: Path, folder_hint: str | None = None) -> ParsedStatement:
    text = path.read_text(errors='replace')
    statement = ParsedStatement(file_type='qif')
    header = text.splitlines()[0].upper() if text else ''
    statement.account_type = 'credit_card' if 'CCARD' in header else (
        detect_account_type(path.stem) or ('savings' if 'SAV' in header else folder_hint or 'checking'))
    statement.institution = detect_institution(path.stem)
    record: dict[str, str] = {}
    count, first_line = 0, None
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line or line.startswith('!'):
            continue
        code, value = line[0], line[1:].strip()
        if first_line is None:
            first_line = line_number
        if code == '^':
            count += 1
            location = f'Record {count} (line {first_line})'
            first_line = None
            when = _qif_date(record.get('D'))
            cents = parse_amount(record.get('T') or record.get('U'))
            if when and cents is not None:
                statement.txns.append(ParsedTxn(date=when, description=record.get('P') or record.get('M') or 'Unknown',
                                                cents=cents, statement_category=record.get('L'), location=location))
            record = {}
        else:
            record[code] = value
    if not statement.txns:
        raise ValueError('No transactions found in the QIF file.')
    statement.txns.sort(key=lambda t: t.date)
    statement.period_start, statement.period_end = statement.txns[0].date, statement.txns[-1].date
    return statement


def _qif_date(value: str | None) -> date | None:
    if not value:
        return None
    cleaned = value.replace("'", '/').replace(' ', '')
    match = re.match(r'(\d{1,2})/(\d{1,2})/(\d{2,4})', cleaned)
    if not match:
        match = re.match(r'(\d{1,2})-(\d{1,2})-(\d{2,4})', cleaned)
    if not match:
        return None
    month, day, year = (int(g) for g in match.groups())
    if year < 100:
        year += 2000 if year < 70 else 1900
    try:
        return date(year, month, day)
    except ValueError:
        return None
