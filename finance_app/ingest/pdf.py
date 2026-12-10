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

"""PDF bank and credit-card statement parsing, with OCR fallback.

Strategy
--------
1. Extract text page by page (streams large files; one page in memory at a time).
   Pages with no text layer (scans) are rendered and OCR'd with Tesseract.
2. Detect institution, account type, last-4, statement period and the
   opening/closing balances from the text.
3. Read transaction lines: a date, a description and an amount, optionally
   followed by a running balance.
4. Decide each amount's sign from, in order: the running balance change,
   an explicit sign/CR marker, the statement section heading (e.g.
   "Deposits and additions" vs "Withdrawals"), then the account type.
5. Reconcile: opening balance + transactions must equal the closing balance.
"""
from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
from datetime import date
from pathlib import Path

from .common import (ParsedStatement, ParsedTxn, detect_account_type, detect_institution, detect_last4, parse_amount,
                     parse_date)

log = logging.getLogger(__name__)

MONTHS = 'JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|SEPT|OCT|NOV|DEC'
_DATE_TOKEN = rf'(?:\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?|(?:{MONTHS})[a-z]*\.? \d{{1,2}}(?:,? \d{{4}})?)'
_AMOUNT_TOKEN = r'(?:[-−(]?\$?\s?[\d,]*\d\.\d{2}\)?(?:\s?CR|\s?DR|-)?)'
TXN_LINE = re.compile(
    rf'^(?P<date>{_DATE_TOKEN})\s+(?:(?P<date2>{_DATE_TOKEN})\s+)?(?P<desc>.*?\S)\s+'
    rf'(?P<amt>{_AMOUNT_TOKEN})(?:\s+(?P<bal>{_AMOUNT_TOKEN}))?\s*$', re.I)

POSITIVE_SECTIONS = ('DEPOSITS', 'ADDITIONS', 'CREDITS', 'PAYMENTS AND OTHER CREDITS', 'PAYMENTS AND CREDITS',
                     'OTHER CREDITS', 'INTEREST EARNED', 'REFUNDS')
NEGATIVE_SECTIONS = ('WITHDRAWALS', 'SUBTRACTIONS', 'DEBITS', 'CHECKS PAID', 'PURCHASES', 'FEES CHARGED',
                     'ELECTRONIC PAYMENTS', 'CARD PURCHASES', 'ATM', 'INTEREST CHARGED', 'CASH ADVANCES',
                     'OTHER WITHDRAWALS', 'SERVICE FEES', 'PURCHASES AND ADJUSTMENTS', 'TRANSACTIONS')
SKIP_LINE_WORDS = ('BEGINNING BALANCE', 'ENDING BALANCE', 'OPENING BALANCE', 'CLOSING BALANCE', 'PREVIOUS BALANCE',
                   'NEW BALANCE', 'TOTAL ', 'SUBTOTAL', 'DAILY BALANCE', 'BALANCE FORWARD', 'MINIMUM PAYMENT',
                   'PAYMENT DUE DATE', 'CREDIT LIMIT', 'AVAILABLE CREDIT', 'STATEMENT PERIOD')

PERIOD_PATTERNS = [
    re.compile(rf'(?P<a>{_DATE_TOKEN})\s*(?:-|–|to|through|thru)\s*(?P<b>{_DATE_TOKEN})', re.I),
]
OPENING_PATTERNS = [re.compile(rf'(?:BEGINNING|OPENING|PREVIOUS|STARTING)\s+BALANCE[^\d\-($]*(?P<v>{_AMOUNT_TOKEN})', re.I)]
CLOSING_PATTERNS = [re.compile(rf'(?:ENDING|CLOSING|NEW)\s+BALANCE[^\d\-($]*(?P<v>{_AMOUNT_TOKEN})', re.I)]
INCOME_WORDS = ('DEPOSIT', 'PAYROLL', 'DIRECT DEP', 'TRANSFER FROM', 'INTEREST PAID', 'INTEREST EARNED', 'REFUND',
                'CREDIT', 'REVERSAL', 'CASHBACK', 'CASH BACK', 'PAYMENT THANK', 'PAYMENT RECEIVED')


def extract_pages(path: Path) -> list[str]:
    import pdfplumber
    pages: list[str] = []
    with pdfplumber.open(path) as pdf:
        for index, page in enumerate(pdf.pages):
            text = page.extract_text() or ''
            if len(text.strip()) < 40:
                text = _ocr_page(path, index) or text
            pages.append(text)
            page.flush_cache()
    return pages


def _ocr_page(path: Path, index: int) -> str:
    """OCR a scanned page with the Tesseract CLI (if installed)."""
    tesseract = shutil.which('tesseract')
    if not tesseract:
        return ''
    try:
        import pypdfium2
        document = pypdfium2.PdfDocument(str(path))
        image = document[index].render(scale=300 / 72).to_pil()
        with tempfile.TemporaryDirectory() as tmp:
            image_path = Path(tmp) / 'page.png'
            image.save(image_path)
            result = subprocess.run([tesseract, str(image_path), 'stdout', '--psm', '6'], capture_output=True,
                                    text=True, timeout=120, check=False)
        document.close()
        return result.stdout
    except Exception as exc:  # OCR is best-effort; the caller reports missing text
        log.warning('OCR failed on page %s of %s: %s', index + 1, path.name, exc)
        return ''


def _parse_any_date(token: str, period: tuple[date | None, date | None]) -> date | None:
    token = token.strip().rstrip(',')
    full = parse_date(token)
    if full:
        return full
    start, end = period
    anchor_year = (end or start or date.today()).year
    candidate = None
    for fmt_token in (f'{token}/{anchor_year}', f'{token} {anchor_year}', f'{token}, {anchor_year}'):
        candidate = parse_date(fmt_token)
        if candidate:
            break
    if candidate is None:
        match = re.match(rf'({MONTHS})[a-z]*\.? (\d{{1,2}})', token, re.I)
        if match:
            month = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'].index(
                match.group(1).upper()[:3]) + 1
            try:
                candidate = date(anchor_year, month, int(match.group(2)))
            except ValueError:
                return None
    if candidate and end and candidate > end and (candidate - end).days > 31:
        # Statement crosses a year boundary (e.g. Dec 15 - Jan 14): December dates belong to the prior year.
        candidate = candidate.replace(year=candidate.year - 1)
    return candidate


def parse_pdf(path: Path, folder_hint: str | None = None) -> ParsedStatement:
    pages = extract_pages(path)
    full_text = '\n'.join(pages)
    if len(full_text.strip()) < 40:
        raise ValueError('No readable text in this PDF (OCR found nothing). Try a CSV/OFX export instead.')
    head = '\n'.join(pages[:2])
    statement = ParsedStatement(file_type='pdf')
    statement.institution = detect_institution(path.stem, head[:3000])
    statement.account_type = detect_account_type(path.stem, head[:4000]) or folder_hint or 'checking'
    if folder_hint and folder_hint != 'checking' and statement.account_type in ('checking', 'savings') and folder_hint != statement.account_type:
        statement.account_type = folder_hint if folder_hint != 'loan' else statement.account_type
    statement.last4 = detect_last4(head[:4000], path.stem)
    for pattern in PERIOD_PATTERNS:
        for match in pattern.finditer(head):
            a, b = parse_date(match.group('a')), parse_date(match.group('b'))
            if a and b and 0 < (b - a).days <= 62:
                statement.period_start, statement.period_end = a, b
                break
            if b and not a:  # "Dec 15 - Jan 14, 2025": infer start year from end
                a2 = _parse_any_date(match.group('a'), (None, b))
                if a2 and 0 < (b - a2).days <= 62:
                    statement.period_start, statement.period_end = a2, b
                    break
        if statement.period_end:
            break
    for pattern in OPENING_PATTERNS:
        match = pattern.search(full_text)
        if match:
            statement.opening_cents = parse_amount(match.group('v').replace(' ', ''))
            statement.opening_ref = _page_of(pages, match.start()) + ' (opening/previous balance)'
            break
    for pattern in CLOSING_PATTERNS:
        match = pattern.search(full_text)
        if match:
            statement.closing_cents = parse_amount(match.group('v').replace(' ', ''))
            statement.closing_ref = _page_of(pages, match.start()) + ' (closing/new balance)'
            break
    _read_transactions(pages, statement)
    if not statement.txns:
        raise ValueError('No transaction lines were recognized in this PDF. Export CSV or OFX from your bank '
                         'if possible; the original PDF is still archived.')
    statement.txns.sort(key=lambda t: t.date)
    if not statement.period_start:
        statement.period_start, statement.period_end = statement.txns[0].date, statement.txns[-1].date
    return statement


def _page_of(pages: list[str], offset: int) -> str:
    """Page number of a character offset in the pages joined with newlines."""
    for number, page in enumerate(pages, start=1):
        if offset <= len(page):
            return f'Page {number}'
        offset -= len(page) + 1
    return f'Page {len(pages)}'


def _numbered_lines(pages: list[str]):
    for page_number, page in enumerate(pages, start=1):
        for line_number, line in enumerate(page.splitlines(), start=1):
            yield f'Page {page_number}, line {line_number}', line


def _read_transactions(pages: list[str], statement: ParsedStatement) -> None:
    text = '\n'.join(pages)
    period = (statement.period_start, statement.period_end)
    is_card = statement.account_type == 'credit_card'
    section_sign = 0
    uses_explicit_signs = bool(re.search(r'(^|\s)[-−(]\$?\d[\d,]*\.\d{2}', text, re.M))
    previous_balance = statement.opening_cents
    for where, raw_line in _numbered_lines(pages):
        line = ' '.join(raw_line.split())
        upper = line.upper()
        match = TXN_LINE.match(line)
        if not match:
            if len(line) < 80:
                if any(word in upper for word in NEGATIVE_SECTIONS):
                    section_sign = -1
                if any(word in upper for word in POSITIVE_SECTIONS):
                    section_sign = 1
            continue
        if any(word in upper for word in SKIP_LINE_WORDS):
            continue
        when = _parse_any_date(match.group('date'), period)
        if when is None:
            continue
        if period[0] and period[1] and not (period[0].toordinal() - 7 <= when.toordinal() <= period[1].toordinal() + 7):
            continue
        description = match.group('desc').strip()
        amount_text = match.group('amt').replace(' ', '')
        printed = parse_amount(amount_text)
        if printed is None or printed == 0:
            continue
        balance = parse_amount(match.group('bal').replace(' ', '')) if match.group('bal') else None
        magnitude = abs(printed)
        explicit_negative = printed < 0
        explicit_credit = amount_text.upper().endswith('CR')
        if balance is not None and previous_balance is not None and abs(abs(balance - previous_balance) - magnitude) <= 1:
            cents = balance - previous_balance
            if is_card:
                cents = -cents  # card balance is "amount owed": owed going up = money spent
        elif explicit_credit:
            cents = magnitude
        elif uses_explicit_signs and explicit_negative:
            cents = magnitude if is_card else -magnitude
        elif section_sign:
            cents = magnitude * section_sign
        elif is_card:
            cents = -magnitude if not any(w in upper for w in INCOME_WORDS) else magnitude
        elif uses_explicit_signs:
            cents = magnitude
        else:
            cents = magnitude if any(w in upper for w in INCOME_WORDS) else -magnitude
        if balance is not None:
            previous_balance = balance
        statement.txns.append(ParsedTxn(date=when, description=description, cents=cents, balance_cents=balance,
                                        location=where))
    if not section_sign and not uses_explicit_signs and statement.txns and statement.txns[0].balance_cents is None:
        statement.warnings.append('Debit/credit direction was inferred from descriptions; please review this statement.')
