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

"""Generate a fictional demo household with two years of statements in every
supported format (CSV, OFX, QIF, PDF, Excel, YAML). All names, banks and
numbers are invented. Used by ``main.py --demo`` and by the test-suite.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import yaml

from .config import DataPaths

DEMO_PASSWORD = 'Demo-Password-2026!'
DEMO_USER = 'demo'


@dataclass
class T:
    date: date
    description: str
    cents: int


def _months(start: date, end: date):
    current = date(start.year, start.month, 1)
    while current <= end:
        yield current
        current = date(current.year + (current.month == 12), current.month % 12 + 1, 1)


def _clamp_day(first: date, day: int) -> date:
    import calendar
    return first.replace(day=min(day, calendar.monthrange(first.year, first.month)[1]))


def generate(paths: DataPaths, today: date | None = None, seed: int = 42) -> None:
    today = today or date.today()
    rng = random.Random(seed)
    start = date(today.year - 2, today.month, 1) + timedelta(days=0)
    start = date(start.year, start.month, 1)
    checking: list[T] = []
    savings: list[T] = []
    card: list[T] = []

    def add(target: list[T], when: date, desc: str, dollars: float) -> None:
        if when <= today:
            target.append(T(when, desc, round(dollars * 100)))

    # ---- income: biweekly paychecks with a raise after 15 months, annual bonus in March
    payday = start + timedelta(days=(4 - start.weekday()) % 7)  # first Friday
    raise_date = date(start.year + 1, 3, 1)
    while payday <= today:
        bump = 1.04 if payday >= raise_date else 1.0
        add(checking, payday, 'ACME CORP PAYROLL DIRECT DEP', 3650.00 * bump)
        add(checking, payday + timedelta(days=0), 'GLOBEX INC PAYROLL DIR DEP', 2350.00)
        payday += timedelta(days=14)
    for year in range(start.year, today.year + 1):
        add(checking, date(year, 3, 14), 'ACME CORP BONUS PAYROLL', 9800.00)

    card_balance_by_month: dict[date, int] = {}
    for first in _months(start, today):
        m = first.month
        # ---- fixed monthly bills from checking
        add(checking, _clamp_day(first, 1), 'HOMETOWN MORTGAGE PMT', -2850.00)
        add(checking, _clamp_day(first, 3), 'HORIZON AUTO LOAN PMT', -520.00)
        add(checking, _clamp_day(first, 6), 'CITY ELECTRIC CO UTILITY', -(95 + 60 * (m in (1, 2, 7, 8)) + rng.uniform(-10, 10)))
        add(checking, _clamp_day(first, 9), 'COUNTY WATER SEWER', -round(58 + rng.uniform(-6, 6), 2))
        add(checking, _clamp_day(first, 11), 'FIBER INTERNET SVC', -79.99)
        add(checking, _clamp_day(first, 12), 'MOBILE WIRELESS UTILITY', -142.00)
        add(checking, _clamp_day(first, 15), 'ONLINE TRANSFER TO SAV 7710', -800.00)
        add(savings, _clamp_day(first, 15), 'TRANSFER FROM CHK 4821', 800.00)
        add(checking, _clamp_day(first, 16), 'BROKERAGE TRANSFER 9902', -1500.00)
        add(checking, _clamp_day(first, 17), 'COLLEGE 529 PLAN CONTRIB', -450.00)
        add(checking, _clamp_day(first, 18), 'BRIGHT START CHILD CARE TUITION', -1450.00)
        add(checking, _clamp_day(first, 19), 'MAPLE STREET CHURCH DONATION', -250.00)
        add(checking, _clamp_day(first, 20), 'IRONWORKS GYM MEMBERSHIP', -59.00)
        if m in (1, 7):
            add(checking, _clamp_day(first, 20), 'COUNTY TAX COLLECTOR PROPERTY TAX', -2350.00)
        if m == 4:
            add(checking, _clamp_day(first, 10), 'SAFEGUARD AUTO INS PREMIUM', -780.00)
        add(savings, _clamp_day(first, 28), 'INTEREST EARNED', round(18 + first.year % 10 + rng.uniform(0, 4), 2))
        if rng.random() < 0.35:
            add(checking, _clamp_day(first, rng.randint(2, 27)), 'ATM WITHDRAWAL MAIN ST', -float(rng.choice((60, 80, 100, 200))))

        # ---- card spending
        def spend(desc: str, low: float, high: float, times: int) -> None:
            for _ in range(times):
                add(card, _clamp_day(first, rng.randint(1, 28)), desc, -round(rng.uniform(low, high), 2))
        spend('GREEN VALLEY GROCERY', 110, 230, 6)
        spend('CORNER MARKET', 15, 60, 3)
        spend('SUNRISE COFFEE', 4.5, 7.5, 6)
        spend('PIZZA PALACE', 28, 55, 1)
        spend('HARBOR GRILL RESTAURANT', 45, 110, 3)
        spend('DOORDASH ORDER', 22, 48, 2)
        spend('QUICKFILL FUEL', 38, 62, 3)
        spend('ONLINE STORE AMAZON MKTP', 25, 140, 5)
        spend('HOMEGOODS DEPOT HOME DEPOT', 40, 160, 2)
        spend('KIDS SOCCER LEAGUE ENTERTAINMENT', 20, 90, 1)
        spend('CITY CINEMA THEATER', 30, 70, 1)
        spend('NEIGHBORHOOD PHARMACY RX', 9, 35, 1)
        add(card, _clamp_day(first, 5), 'STREAMFLIX SUBSCRIPTION', -(17.99 if first >= date(today.year, 4, 1) else 15.49))
        add(card, _clamp_day(first, 8), 'MUSICBOX MEMBERSHIP', -11.99)
        add(card, _clamp_day(first, 22), 'CLOUDDRIVE STORAGE SUBSCRIPTION', -2.99)
        if m == 12:
            spend('ONLINE STORE AMAZON MKTP', 60, 220, 5)
            spend('TOWNE CENTER CLOTHING NORDSTROM', 80, 160, 2)
        if m == 7:
            add(card, _clamp_day(first, 3), 'SKYWAY AIRLINES TRAVEL', -1240.00)
            add(card, _clamp_day(first, 10), 'SEASIDE RESORT HOTEL', -1680.00)
        if m in (3, 9):
            add(card, _clamp_day(first, 14), 'FAMILY DENTAL CARE', -185.00)
        if m == 5:
            add(card, _clamp_day(first, 19), 'LAKEVIEW HOME DEPOT REPAIR', -430.00)
        add(card, _clamp_day(first, 26), 'RETURN ONLINE STORE AMAZON', 24.99) if rng.random() < 0.25 else None

    # Last complete month: dining spike (more visits + one expensive dinner), a large
    # first-time electronics purchase and a duplicated charge, to demo explanations/alerts.
    last_full = date(today.year, today.month, 1) - timedelta(days=1)
    lf = date(last_full.year, last_full.month, 1)
    for _ in range(5):
        add(card, _clamp_day(lf, rng.randint(1, 28)), 'HARBOR GRILL RESTAURANT', -round(rng.uniform(60, 120), 2))
    for _ in range(4):
        add(card, _clamp_day(lf, rng.randint(1, 28)), 'DOORDASH ORDER', -round(rng.uniform(30, 55), 2))
    add(card, _clamp_day(lf, 21), 'BAYSIDE STEAKHOUSE', -418.60)
    add(card, _clamp_day(lf, 17), 'MEGA ELECTRONICS OUTLET', -1899.00)
    add(card, _clamp_day(lf, 12), 'TRAILHEAD FITNESS GEAR CO', -129.99)
    add(card, _clamp_day(lf, 13), 'TRAILHEAD FITNESS GEAR CO', -129.99)

    # ---- pay the card in full each month from checking (a transfer, not spending)
    card.sort(key=lambda t: t.date)
    for first in _months(start, today):
        cycle_end = _clamp_day(first, 12)
        prev_end = _clamp_day(date(first.year - (first.month == 1), (first.month - 2) % 12 + 1, 1), 12)
        owed = -sum(t.cents for t in card if prev_end < t.date <= cycle_end and t.description != 'PAYMENT THANK YOU')
        pay_day = cycle_end + timedelta(days=16)
        if owed > 0 and pay_day <= today:
            add(checking, pay_day, 'SUMMIT CARD ONLINE PAYMENT', -owed / 100)
            add(card, pay_day, 'PAYMENT THANK YOU', owed / 100)
        card_balance_by_month[first] = owed
    for lst in (checking, savings, card):
        lst.sort(key=lambda t: (t.date, t.description))

    inbox = paths.inbox
    paths.ensure()
    _write_checking(inbox / 'Bank Accounts', checking, today)
    _write_qif(inbox / 'Bank Accounts' / 'Northwind_Savings_7710.qif', savings)
    _write_card(inbox / 'Credit Cards', card, today)
    _write_holdings(inbox / 'Investments')
    _write_manual(inbox / 'Manual Data' / 'household.yaml', today)


def _write_checking(folder: Path, txns: list[T], today: date) -> None:
    """Older history as a CSV export with running balance; the current year as OFX."""
    split = date(today.year, 1, 1)
    balance = 1250000  # cents, opening balance before the first transaction
    rows, ofx = [], []
    for t in txns:
        balance += t.cents
        (rows if t.date < split else ofx).append((t, balance))
    lines = ['Northwind Bank - Checking Account XXXX4821', '', 'Date,Description,Amount,Balance']
    for t, bal in reversed(rows):  # banks often export newest first
        lines.append(f'{t.date:%m/%d/%Y},"{t.description}",{t.cents / 100:.2f},{bal / 100:.2f}')
    (folder / 'Northwind_Checking_4821_history.csv').write_text('\n'.join(lines) + '\n')
    trns = []
    for i, (t, _) in enumerate(ofx):
        trns.append(f'<STMTTRN><TRNTYPE>{"CREDIT" if t.cents > 0 else "DEBIT"}<DTPOSTED>{t.date:%Y%m%d}120000'
                    f'<TRNAMT>{t.cents / 100:.2f}<FITID>NW{t.date:%Y%m%d}{i:05d}<NAME>{t.description[:32]}</STMTTRN>')
    end_balance = ofx[-1][1] if ofx else balance
    body = (f'OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\n\n<OFX><SIGNONMSGSRSV1><SONRS><STATUS><CODE>0</STATUS>'
            f'<FI><ORG>Northwind Bank</FI></SONRS></SIGNONMSGSRSV1><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>USD'
            f'<BANKACCTFROM><BANKID>999999999<ACCTID>000012344821<ACCTTYPE>CHECKING</BANKACCTFROM>'
            f'<BANKTRANLIST><DTSTART>{split:%Y%m%d}<DTEND>{today:%Y%m%d}\n' + '\n'.join(trns) +
            f'\n</BANKTRANLIST><LEDGERBAL><BALAMT>{end_balance / 100:.2f}<DTASOF>{today:%Y%m%d}</LEDGERBAL>'
            '</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>\n')
    (folder / f'Northwind_Checking_4821_{today.year}.ofx').write_text(body)


def _write_qif(path: Path, txns: list[T]) -> None:
    lines = ['!Type:Bank']
    for t in txns:
        lines += [f'D{t.date:%m/%d/%Y}', f'T{t.cents / 100:.2f}', f'P{t.description}', '^']
    path.write_text('\n'.join(lines) + '\n')


def _write_card(folder: Path, txns: list[T], today: date) -> None:
    """Card history as a CSV export (purchases shown positive, like many issuers)
    and the last three closed cycles as PDF statements."""
    from fpdf import FPDF
    cycles = []
    first = date(today.year, today.month, 1)
    for back in range(3, 0, -1):
        idx = first.year * 12 + first.month - 1 - back
        end = date(idx // 12, idx % 12 + 1, 12)
        prev_idx = idx - 1
        start = date(prev_idx // 12, prev_idx % 12 + 1, 13)
        cycles.append((start, end))
    csv_cutoff = cycles[0][0]
    lines = ['Transaction Date,Description,Amount,Category']
    owed = 0
    for t in txns:
        if t.date < csv_cutoff:
            lines.append(f'{t.date:%m/%d/%Y},{t.description},{-t.cents / 100:.2f},')
            owed -= t.cents
    (folder / 'Summit_Visa_3344_activity.csv').write_text('\n'.join(lines) + '\n')
    open_cycle = [t for t in txns if t.date > cycles[-1][1]]
    recent = ['Transaction Date,Description,Amount,Status']
    for i, t in enumerate(open_cycle):
        status = 'Pending' if i >= len(open_cycle) - 2 else 'Posted'
        recent.append(f'{t.date:%m/%d/%Y},{t.description},{-t.cents / 100:.2f},{status}')
    if open_cycle:
        (folder / 'Summit_Visa_3344_recent_activity.csv').write_text('\n'.join(recent) + '\n')
    for start, end in cycles:
        cycle_txns = [t for t in txns if start <= t.date <= end]
        new_owed = owed - sum(t.cents for t in cycle_txns)
        pdf = FPDF()
        pdf.add_page()
        pdf.set_font('Helvetica', size=10)

        def line(text: str) -> None:
            pdf.cell(0, 5, text, new_x='LMARGIN', new_y='NEXT')
        line('Summit Card Services')
        line('Visa Signature Card ending in 3344')
        line(f'Statement Period: {start:%m/%d/%Y} - {end:%m/%d/%Y}')
        line(f'Previous Balance ${owed / 100:,.2f}')
        line(f'New Balance ${new_owed / 100:,.2f}')
        line('Minimum Payment Due $35.00')
        line('')
        line('PAYMENTS AND OTHER CREDITS')
        for t in cycle_txns:
            if t.cents > 0:
                line(f'{t.date:%m/%d} {t.description} -{t.cents / 100:,.2f}')
        line('PURCHASES')
        for t in cycle_txns:
            if t.cents < 0:
                line(f'{t.date:%m/%d} {t.description} {-t.cents / 100:,.2f}')
        line(f'Total purchases ${-sum(t.cents for t in cycle_txns if t.cents < 0) / 100:,.2f}')
        pdf.output(str(folder / f'Summit_Visa_3344_statement_{end:%Y_%m}.pdf'))
        owed = new_owed


def _write_holdings(folder: Path) -> None:
    lines = ['Account: Individual Brokerage XXXX9902', '', 'Symbol,Description,Quantity,Last Price,Current Value,Cost Basis Total',
             'VTI,TOTAL STOCK MARKET ETF,310,301.40,93434.00,61200.00',
             'VXUS,TOTAL INTL STOCK ETF,520,68.10,35412.00,33800.00',
             'BND,TOTAL BOND MARKET ETF,240,73.20,17568.00,19100.00',
             'AAPL,APPLE INC,95,232.50,22087.50,9400.00',
             'ARKK,INNOVATION ETF,150,52.30,7845.00,11250.00',
             'SPAXX,MONEY MARKET FUND,4210.55,1.00,4210.55,4210.55']
    (folder / 'Brokerage_Holdings_9902.csv').write_text('\n'.join(lines) + '\n')
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['Acme Corp 401(k) Plan - Participant XXXX5566'])
    ws.append([])
    ws.append(['Fund', 'Investment Name', 'Shares', 'Share Price', 'Market Value', 'Cost Basis'])
    ws.append(['VFIAX', 'S&P 500 INDEX ADMIRAL', 520.4, 598.20, 311303.28, 205000.00])
    ws.append(['VTIAX', 'TOTAL INTL STOCK INDEX', 1850.0, 38.90, 71965.00, 64000.00])
    ws.append(['VBTLX', 'TOTAL BOND MARKET INDEX', 4400.0, 9.75, 42900.00, 45500.00])
    wb.save(folder / 'Acme_401k_5566_holdings.xlsx')


def _write_manual(path: Path, today: date) -> None:
    y = today.year
    data = {
        'profile': {
            'household_name': 'The Demo Household', 'marital_status': 'married', 'filing_status': 'married_joint',
            'state': 'CO', 'city': 'Boulder', 'risk_tolerance': 'moderate', 'income_variability': 'stable',
            'lifestyle_current': 'comfortable', 'retirement_lifestyle': 'similar', 'retirement_expense_pct': 85,
            'retirement_state': 'CO', 'extra_retirement_travel': 8000, 'savings_target_pct': 20,
            'objectives': {'short_term': 'Fully fund the emergency fund; Japan trip',
                           'medium_term': 'Kitchen remodel; college savings', 'long_term': 'Retire at 62 with the same lifestyle'},
            'members': [
                {'name': 'Alex', 'relationship': 'self', 'date_of_birth': '1984-06-15', 'employer': 'Acme Corp',
                 'occupation': 'Engineer', 'gross_salary': 165000, 'net_salary': 108000, 'salary_growth_pct': 3,
                 'annual_bonus': 15000, 'retirement_age': 62, 'life_expectancy': 90, 'ss_monthly_at_fra': 3350,
                 'ss_claim_age': 67, 'contrib_pct': 8, 'employer_match_pct': 50, 'employer_match_limit_pct': 6,
                 'ira_annual': 0, 'hsa_annual': 0},
                {'name': 'Sam', 'relationship': 'spouse', 'date_of_birth': '1986-02-20', 'employer': 'Globex Inc',
                 'occupation': 'Designer', 'gross_salary': 98000, 'net_salary': 68000, 'salary_growth_pct': 3,
                 'retirement_age': 62, 'life_expectancy': 93, 'ss_monthly_at_fra': 2450, 'ss_claim_age': 67,
                 'contrib_pct': 3, 'employer_match_pct': 100, 'employer_match_limit_pct': 4},
                {'name': 'Riley', 'relationship': 'child', 'date_of_birth': '2016-09-01'},
            ],
        },
        'accounts': [
            {'name': 'Northwind Savings', 'type': 'savings', 'last4': '7710', 'balance': 24500 + 800 * 6, 'as_of': str(today)},
            {'name': 'Primary Home', 'type': 'real_estate', 'value': 640000, 'as_of': str(today),
             'history': [{'date': f'{y - 2}-01-01', 'value': 598000}, {'date': f'{y - 1}-01-01', 'value': 618000}]},
            {'name': 'Hometown Mortgage', 'type': 'mortgage', 'balance': 352000, 'interest_rate': 6.1,
             'monthly_payment': 2850, 'as_of': str(today),
             'history': [{'date': f'{y - 2}-01-01', 'balance': 371000}, {'date': f'{y - 1}-01-01', 'balance': 362000}]},
            {'name': 'Family SUV', 'type': 'vehicle', 'value': 24000, 'as_of': str(today)},
            {'name': 'Horizon Auto Loan', 'type': 'auto_loan', 'balance': 14500, 'interest_rate': 5.9,
             'monthly_payment': 520, 'as_of': str(today)},
            {'name': 'Brokerage', 'type': 'brokerage', 'last4': '9902',
             'history': [{'date': f'{y - 2}-01-01', 'value': 128000}, {'date': f'{y - 1}-01-01', 'value': 151000}]},
            {'name': 'Acme 401(k)', 'type': '401k', 'last4': '5566', 'owner': 'Alex', 'employer_match_pct': 50,
             'employer_match_limit_pct': 6,
             'history': [{'date': f'{y - 2}-01-01', 'value': 318000}, {'date': f'{y - 1}-01-01', 'value': 371000}]},
            {'name': 'Sam Roth IRA', 'type': 'roth_ira', 'owner': 'Sam', 'balance': 58000, 'as_of': str(today)},
            {'name': 'Globex 401(k)', 'type': '401k', 'owner': 'Sam', 'balance': 96000, 'as_of': str(today)},
            {'name': 'Family HSA', 'type': 'hsa', 'balance': 12400, 'as_of': str(today)},
            {'name': 'Riley 529 Plan', 'type': '529', 'balance': 28000, 'as_of': str(today)},
        ],
        'budgets': {'default': {
            'Food and Dining > Groceries': 900, 'Food and Dining > Restaurants': 250,
            'Food and Dining > Takeout and delivery': 100, 'Food and Dining > Coffee and beverages': 45,
            'Transportation > Fuel': 180,
            'Family and Lifestyle > Subscriptions': 95, 'Family and Lifestyle > Entertainment': 100,
            'Family and Lifestyle > Travel and vacations': 300, 'Housing > Utilities': 400,
            'Housing > Mortgage or rent': 2850, 'Transportation > Car payments': 520,
            'Family and Lifestyle > Education and tuition': 1450, 'Family and Lifestyle > Shopping': 450, 'Healthcare > Prescriptions': 40}},
        'goals': [
            {'name': 'Emergency fund', 'type': 'emergency_fund', 'target': 45000, 'current': 29300,
             'target_date': f'{y + 1}-12-31', 'monthly_contribution': 900, 'priority': 1},
            {'name': 'Riley college fund', 'type': 'education', 'target': 95000, 'current': 28000,
             'target_date': '2034-08-01', 'monthly_contribution': 450, 'priority': 2},
            {'name': 'Kitchen remodel', 'type': 'property', 'target': 40000, 'current': 6000,
             'target_date': f'{y + 3}-06-01', 'monthly_contribution': 800, 'priority': 3},
            {'name': 'Japan trip', 'type': 'travel', 'target': 12000, 'current': 5200, 'target_date': f'{y + 1}-10-01',
             'monthly_contribution': 700, 'priority': 3},
        ],
        'insurance': [
            {'type': 'health', 'provider': 'Employer plan (Acme)', 'insured': 'Family', 'premium': 4200,
             'premium_frequency': 'annual'},
            {'type': 'life', 'provider': 'Term Life Co', 'insured': 'Alex', 'coverage': 1000000, 'premium': 690,
             'beneficiaries': ['Sam'], 'renewal_date': f'{y + 1}-05-01'},
            {'type': 'life', 'provider': 'Term Life Co', 'insured': 'Sam', 'coverage': 500000, 'premium': 410,
             'beneficiaries': ['Alex']},
            {'type': 'homeowners', 'provider': 'Hearth Mutual', 'insured': 'Primary Home', 'coverage': 600000,
             'premium': 1850, 'renewal_date': str(today + timedelta(days=26))},
            {'type': 'auto', 'provider': 'Safeguard Auto', 'insured': 'Family SUV', 'premium': 1560,
             'renewal_date': f'{y + 1}-04-10'},
        ],
        'estate': [
            {'item': 'Will', 'status': 'complete', 'last_reviewed': '2021-03-01', 'location': 'Fire safe'},
            {'item': 'Beneficiary designations: retirement accounts', 'status': 'complete', 'last_reviewed': f'{y - 1}-02-10'},
            {'item': 'Beneficiary designations: life insurance', 'status': 'complete', 'last_reviewed': f'{y - 1}-02-10'},
            {'item': 'Guardianship for minor children', 'status': 'complete', 'last_reviewed': '2021-03-01'},
            {'item': 'Financial power of attorney', 'status': 'missing'},
            {'item': 'Healthcare power of attorney', 'status': 'in_progress'},
        ],
    }
    path.write_text('# Demo household (fictional)\n' + yaml.safe_dump(data, sort_keys=False))
