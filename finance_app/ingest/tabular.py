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

"""CSV / TSV / Excel parsing for transaction exports and holdings exports.

Column detection is header-synonym based, so exports from most banks,
card issuers and brokerages work without configuration.
"""
from __future__ import annotations

import csv
import io
from pathlib import Path

from ..engine.categorize import normalize_text
from .common import (ParsedHolding, ParsedStatement, ParsedTxn, detect_account_type, detect_institution, detect_last4,
                     fix_credit_card_signs, parse_amount, parse_date)

SYNONYMS = {
    'date': ('TRANSACTION DATE', 'TRANS DATE', 'DATE', 'POSTED DATE', 'POSTING DATE', 'POST DATE', 'TRADE DATE',
             'RUN DATE', 'SETTLEMENT DATE'),
    'description': ('DESCRIPTION', 'MERCHANT', 'PAYEE', 'NAME', 'TRANSACTION DESCRIPTION', 'DETAILS', 'MEMO',
                    'ORIGINAL DESCRIPTION', 'TRANSACTION', 'NARRATIVE', 'ACTION'),
    'amount': ('AMOUNT', 'TRANSACTION AMOUNT', 'AMOUNT USD', 'NET AMOUNT', 'VALUE'),
    'debit': ('DEBIT', 'DEBITS', 'WITHDRAWAL', 'WITHDRAWALS', 'WITHDRAWAL AMOUNT', 'MONEY OUT', 'CHARGE', 'CHARGES'),
    'credit': ('CREDIT', 'CREDITS', 'DEPOSIT', 'DEPOSITS', 'DEPOSIT AMOUNT', 'MONEY IN', 'PAYMENT', 'PAYMENTS'),
    'balance': ('BALANCE', 'RUNNING BALANCE', 'RUNNING BAL', 'AVAILABLE BALANCE', 'LEDGER BALANCE'),
    'category': ('CATEGORY', 'TRANSACTION CATEGORY', 'TYPE CATEGORY'),
    'status': ('STATUS', 'TRANSACTION STATUS', 'PENDING'),
    'type': ('TYPE', 'TRANSACTION TYPE', 'DETAILS TYPE', 'DEBIT CREDIT', 'CR DR'),
    'account': ('ACCOUNT', 'ACCOUNT NUMBER', 'ACCOUNT NAME', 'CARD NO', 'CARD NUMBER', 'CARD'),
    'id': ('TRANSACTION ID', 'REFERENCE', 'REFERENCE NUMBER', 'FITID', 'ID'),
    # holdings
    'symbol': ('SYMBOL', 'TICKER', 'SYMBOL CUSIP', 'INVESTMENT', 'FUND'),
    'quantity': ('QUANTITY', 'SHARES', 'UNITS', 'SHARES QUANTITY', 'QTY'),
    'price': ('PRICE', 'LAST PRICE', 'SHARE PRICE', 'CLOSING PRICE', 'PRICE USD', 'CURRENT PRICE', 'NAV'),
    'market_value': ('CURRENT VALUE', 'MARKET VALUE', 'VALUE', 'TOTAL VALUE', 'MKT VAL', 'ENDING VALUE', 'BALANCE'),
    'cost_basis': ('COST BASIS', 'COST BASIS TOTAL', 'TOTAL COST BASIS', 'COST', 'BASIS', 'TOTAL COST'),
    'security_name': ('DESCRIPTION', 'SECURITY DESCRIPTION', 'NAME', 'INVESTMENT NAME', 'SECURITY NAME', 'FUND NAME'),
    'asset_class': ('ASSET CLASS', 'SECURITY TYPE', 'ASSET TYPE'),
}


def read_rows(path: Path) -> list[list[str]]:
    return read_rows_located(path)[0]


def read_rows_located(path: Path) -> tuple[list[list[str]], list[str]]:
    """Non-blank rows, plus where each one is in the file ("Row 14", or
    "Sheet 'Activity', row 14" for a workbook), so every imported record can
    be traced back to the exact spot it came from."""
    suffix = path.suffix.lower()
    if suffix in ('.xlsx', '.xlsm'):
        import openpyxl
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        rows: list[list[str]] = []
        where: list[str] = []
        named = len(workbook.worksheets) > 1
        for sheet in workbook.worksheets:
            for number, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                if any(v not in (None, '') for v in row):
                    rows.append(['' if v is None else v for v in row])
                    where.append(f"Sheet '{sheet.title}', row {number}" if named else f'Row {number}')
            if rows:
                break
        workbook.close()
        return rows, where
    if suffix == '.xls':
        raise ValueError('Legacy .xls files are not supported. Open it in Excel/Numbers and save as .xlsx or .csv.')
    raw = path.read_bytes()
    for encoding in ('utf-8-sig', 'cp1252', 'latin-1'):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    dialect_delim = '\t' if suffix == '.tsv' else None
    if dialect_delim is None:
        try:
            dialect_delim = csv.Sniffer().sniff(text[:4096], delimiters=',;\t|').delimiter
        except csv.Error:
            dialect_delim = ','
    rows, where = [], []
    reader = csv.reader(io.StringIO(text), delimiter=dialect_delim)
    line = 1
    for row in reader:
        if any(c.strip() for c in row):
            rows.append(row)
            where.append(f'Row {line}')
        line = reader.line_num + 1
    return rows, where


def _find_header(rows: list[list]) -> tuple[int, dict[str, int]]:
    """Find the header row (exports often have preamble lines) and map columns."""
    best = (-1, {})
    for index, row in enumerate(rows[:40]):
        names = [normalize_text(str(c)) for c in row]
        mapping: dict[str, int] = {}
        for field, synonyms in SYNONYMS.items():
            for synonym in synonyms:  # synonyms are ordered by preference
                if synonym in names and names.index(synonym) not in mapping.values():
                    mapping[field] = names.index(synonym)
                    break
        if len(mapping) > len(best[1]):
            best = (index, mapping)
    return best


def is_holdings_table(mapping: dict[str, int]) -> bool:
    return 'symbol' in mapping and 'quantity' in mapping and ('market_value' in mapping or 'price' in mapping) \
        and 'date' not in mapping or ('symbol' in mapping and 'quantity' in mapping and 'cost_basis' in mapping)


def parse_tabular(path: Path, folder_hint: str | None = None) -> ParsedStatement:
    rows, where = read_rows_located(path)
    if not rows:
        raise ValueError('The file is empty.')
    header_index, mapping = _find_header(rows)
    preamble = ' '.join(' '.join(str(c) for c in r) for r in rows[:max(header_index, 0)])
    file_type = 'excel' if path.suffix.lower() in ('.xlsx', '.xlsm') else 'csv'
    statement = ParsedStatement(file_type=file_type)
    statement.institution = detect_institution(path.stem, preamble)
    statement.last4 = detect_last4(preamble, path.stem)
    statement.account_type = detect_account_type(path.stem, preamble) or folder_hint
    if header_index < 0:
        raise ValueError('Could not find a header row with date/description/amount columns.')
    if is_holdings_table(mapping):
        return _parse_holdings(rows, header_index, mapping, statement, where)
    if 'date' not in mapping or not ({'amount', 'debit', 'credit'} & mapping.keys()):
        raise ValueError('Could not identify date and amount columns. Expected headers like "Date", '
                         '"Description", "Amount" (or "Debit"/"Credit").')
    account_values = set()
    for offset, row in enumerate(rows[header_index + 1:], start=header_index + 1):
        def cell(field: str) -> str:
            idx = mapping.get(field)
            return str(row[idx]).strip() if idx is not None and idx < len(row) and row[idx] is not None else ''
        when = parse_date(row[mapping['date']] if mapping['date'] < len(row) else None)
        if when is None:
            continue
        if 'amount' in mapping:
            cents = parse_amount(row[mapping['amount']] if mapping['amount'] < len(row) else None)
            type_value = cell('type').upper()
            if cents is not None and type_value in ('DEBIT', 'DR', 'WITHDRAWAL') and cents > 0:
                cents = -cents
            elif cents is not None and type_value in ('CREDIT', 'CR', 'DEPOSIT') and cents < 0:
                cents = -cents
        else:
            debit, credit = parse_amount(cell('debit') or None), parse_amount(cell('credit') or None)
            cents = (abs(credit) if credit else 0) - (abs(debit) if debit else 0) if (debit or credit) else None
        if cents is None or cents == 0:
            continue
        description = cell('description') or cell('type') or 'Unknown'
        status_value = cell('status').upper()
        status = 'pending' if status_value in ('PENDING', 'TRUE', 'YES', 'P') else 'posted'
        balance = parse_amount(cell('balance') or None) if 'balance' in mapping else None
        if cell('account'):
            account_values.add(cell('account'))
        statement.txns.append(ParsedTxn(date=when, description=description, cents=cents,
                                        statement_category=cell('category') or None, status=status,
                                        external_id=cell('id') or None, balance_cents=balance,
                                        type_hint=cell('type') or None, location=where[offset]))
    if not statement.txns:
        raise ValueError('No transactions with valid dates and amounts were found.')
    if len(account_values) == 1 and not statement.last4:
        statement.last4 = detect_last4(f'ACCOUNT {next(iter(account_values))}') or None
    statement.institution = statement.institution or detect_institution(' '.join(t.description for t in statement.txns[:5]))
    if statement.account_type is None:
        descriptions = ' '.join(t.description.upper() for t in statement.txns)
        statement.account_type = 'credit_card' if 'PAYMENT THANK YOU' in descriptions or 'AUTOPAY' in descriptions \
            and 'PAYROLL' not in descriptions else 'checking'
    if statement.account_type == 'credit_card':
        if fix_credit_card_signs(statement.txns):
            statement.warnings.append('Card export lists purchases as positive amounts; signs were normalized.')
    statement.txns.sort(key=lambda t: t.date)
    statement.period_start, statement.period_end = statement.txns[0].date, statement.txns[-1].date
    _balances_from_running(statement, rows, header_index, mapping)
    return statement


def _balances_from_running(statement: ParsedStatement, rows: list[list], header_index: int, mapping: dict) -> None:
    """If the export has a running-balance column, derive opening/closing balances
    so the statement can be reconciled."""
    with_balance = [t for t in statement.txns if t.balance_cents is not None]
    if len(with_balance) < 2:
        return
    # Exports are often newest-first; determine order from the original file.
    first, last = with_balance[0], with_balance[-1]
    same_day_first = [t for t in with_balance if t.date == first.date]
    same_day_last = [t for t in with_balance if t.date == last.date]
    opening_candidates = [(t.balance_cents - t.cents, t) for t in same_day_first]
    closing_candidates = [(t.balance_cents, t) for t in same_day_last]
    # Pick the candidates that make the arithmetic consistent.
    total = sum(t.cents for t in statement.txns)
    chosen = (opening_candidates[0], closing_candidates[-1])
    for opening in opening_candidates:
        for closing in closing_candidates:
            if opening[0] + total == closing[0]:
                chosen = (opening, closing)
                break
        else:
            continue
        break
    (statement.opening_cents, first_txn), (statement.closing_cents, last_txn) = chosen
    statement.opening_ref = f'Running balance before {first_txn.location or "the first transaction"}'
    statement.closing_ref = f'Running balance at {last_txn.location or "the last transaction"}'


def _parse_holdings(rows: list[list], header_index: int, mapping: dict[str, int], statement: ParsedStatement,
                    where: list[str]) -> ParsedStatement:
    statement.file_type += '-holdings'
    for offset, row in enumerate(rows[header_index + 1:], start=header_index + 1):
        def cell(field: str) -> str:
            idx = mapping.get(field)
            return str(row[idx]).strip() if idx is not None and idx < len(row) and row[idx] is not None else ''
        symbol = cell('symbol').upper().strip('*')
        if not symbol or symbol in ('TOTAL', 'ACCOUNT TOTAL', 'PENDING ACTIVITY') or len(symbol) > 15:
            continue
        quantity = parse_amount(cell('quantity'))
        price = parse_amount(cell('price'))
        value = parse_amount(cell('market_value'))
        if quantity is None and value is None:
            continue
        qty = (quantity or 0) / 100
        px = (price or 0) / 100
        value_cents = value if value is not None else round(qty * px * 100)
        if px == 0 and qty:
            px = value_cents / 100 / qty
        cost = parse_amount(cell('cost_basis'))
        statement.holdings.append(ParsedHolding(
            symbol=symbol, name=cell('security_name') or cell('description') or symbol, quantity=qty, price=px, value_cents=value_cents,
            cost_basis_cents=cost, asset_class=cell('asset_class') or None, account_hint=None, location=where[offset]))
    if not statement.holdings:
        raise ValueError('Holdings table found but no positions could be read.')
    statement.closing_cents = sum(h.value_cents for h in statement.holdings)
    statement.closing_ref = 'Sum of the positions listed'
    if statement.account_type in (None, 'checking', 'savings'):
        statement.account_type = 'brokerage'
    return statement
