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

"""Exports: Excel workbook, PDF report, and full data export (CSV + JSON).

Files are written to the data folder's ``Exports`` directory. Exports are
unencrypted by nature: the UI warns the user to store them carefully.
"""
from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..engine.budget import month_label
from . import insights, reporting
from .analytics import Analytics

HEADER_FILL = PatternFill('solid', fgColor='1F3A8A')
HEADER_FONT = Font(color='FFFFFF', bold=True)
MONEY = '"$"#,##0.00;[Red]-"$"#,##0.00'
DISCLAIMER = ('Projections are estimates based on your data and assumptions; they are not guarantees. Educational '
              'information, not personalized investment, tax or legal advice.')


def _stamp() -> str:
    return datetime.now().strftime('%Y%m%d-%H%M%S')


def _sheet(wb: Workbook, title: str, headers: list[str], rows: list[list], money_cols: set[int] = frozenset()):
    ws = wb.create_sheet(title[:31])
    ws.append(headers)
    for cell in ws[1]:
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
        cell.alignment = Alignment(vertical='center')
    for row in rows:
        ws.append(row)
    for idx in money_cols:
        for (cell,) in ws.iter_rows(min_row=2, min_col=idx, max_col=idx):
            cell.number_format = MONEY
    for i, header in enumerate(headers, 1):
        width = max([len(str(header))] + [len(str(r[i - 1])) for r in rows[:300] if i - 1 < len(r) and r[i - 1] is not None])
        ws.column_dimensions[get_column_letter(i)].width = min(60, max(10, width + 2))
    ws.freeze_panes = 'A2'
    return ws


def excel_report(a: Analytics, folder: Path) -> Path:
    wb = Workbook()
    summary = wb.active
    summary.title = 'Summary'
    nw = a.networth_now
    t = a.trailing
    ret = a.retirement
    lines = [('Finance Command Center report', ''), ('Generated', datetime.now().strftime('%Y-%m-%d %H:%M')),
             ('', ''), ('Net worth (current balances)', nw.net_worth / 100), ('Total assets', nw.total_assets / 100),
             ('Total liabilities', nw.total_liabilities / 100),
             (f'Income, last {t["months"]} months (actual)', t['income_cents'] / 100),
             (f'Spending, last {t["months"]} months (actual)', t['expense_cents'] / 100),
             ('Savings rate % (actual)', t['savings_rate']),
             ('Emergency fund months covered', a.emergency.months_covered)]
    if ret:
        lines += [('Retirement: required corpus (estimate)', ret.corpus_required),
                  ('Retirement: projected corpus (estimate)', ret.corpus_at_retirement),
                  ('Retirement: gap (+) / surplus (-) (estimate)', ret.gap)]
    lines += [('', ''), (DISCLAIMER, '')]
    for label, value in lines:
        summary.append([label, value])
        if isinstance(value, float) and 'rate' not in label and 'months' not in label:
            summary.cell(summary.max_row, 2).number_format = MONEY
    summary['A1'].font = Font(bold=True, size=14)
    summary.column_dimensions['A'].width = 52
    summary.column_dimensions['B'].width = 20

    _sheet(wb, 'Monthly cash flow', ['Month', 'Income', 'Spending', 'Net', 'Savings rate %', 'Saved & invested'],
           [[month_label(m.month), m.income_cents / 100, m.expense_cents / 100, m.net_cents / 100, m.savings_rate,
             m.savings_contrib_cents / 100] for m in a.summaries], {2, 3, 4, 6})
    from ..engine.budget import shift_month
    for month in (shift_month(a.current_month, -1), a.current_month):
        r = a.budget_report(month)
        _sheet(wb, f'Budget {month_label(month)}', ['Category', 'Budget', 'Actual', '$ variance', '% variance', 'Previous month',
                                       'Same month last year', '12-month average', 'Trend', 'Month-end forecast', 'Status',
                                       'Increase type', 'Explanation'],
               [[x.category, (x.budget_cents or 0) / 100 if x.budget_cents is not None else None, x.actual_cents / 100,
                 x.variance_cents / 100 if x.variance_cents is not None else None, x.variance_pct,
                 x.previous_month_cents / 100,
                 x.same_month_last_year_cents / 100 if x.same_month_last_year_cents is not None else None,
                 x.avg_12m_cents / 100 if x.avg_12m_cents is not None else None, x.trend, x.forecast_cents / 100,
                 x.status, x.increase_type, x.explanation] for x in r.rows], {2, 3, 4, 6, 7, 8, 10})
    _sheet(wb, 'Transactions', ['Date', 'Account', 'Description', 'Merchant', 'Amount', 'Category', 'Type', 'Status'],
           [[t.date.isoformat(), t.account_name, t.description, t.merchant, t.cents / 100, t.category, t.kind, t.status]
            for t in a.txns], {5})
    _sheet(wb, 'Accounts', ['Account', 'Type', 'Owner', 'Institution', 'Balance', 'As of'],
           [[x.name, x.type, x.owner, x.institution, x.current_balance / 100,
             x.balance_history[-1][0].isoformat() if x.balance_history else None] for x in a.accounts], {5})
    buckets = ['Cash', 'Investments', 'Retirement', 'Real Estate', 'Other Assets']
    _sheet(wb, 'Net worth history', ['Month end'] + buckets + ['Liabilities', 'Net worth'],
           [[h.as_of.isoformat()] + [h.buckets.get(b, 0) / 100 for b in buckets] + [h.total_liabilities / 100, h.net_worth / 100]
            for h in a.networth_history], set(range(2, 9)))
    if ret:
        _sheet(wb, 'Retirement projection', ['Year', 'Age', 'Start balance', 'Contributions', 'Income', 'Expenses',
                                             'Withdrawal', 'End balance', 'Price index'],
               [[r.year, r.age, r.start_balance, r.contributions, r.income, r.expenses, r.withdrawal, r.end_balance,
                 round(r.price_index, 4)] for r in ret.rows], {3, 4, 5, 6, 7, 8})
    _sheet(wb, 'Goals', ['Goal', 'Type', 'Target', 'Saved', 'Target date', 'Monthly', 'Required monthly', 'Probability %',
                         'On track'],
           [[g.name, g.goal_type, g.target_cents / 100, g.current_cents / 100, g.target_date.isoformat() if g.target_date else None,
             g.monthly_contribution_cents / 100, (g.required_monthly_cents or 0) / 100, g.probability_pct, g.on_track]
            for g in a.goals], {3, 4, 6, 7})
    _sheet(wb, 'Action plan', ['Priority', 'Action', 'Detail', 'When', 'Estimated impact'],
           [[x.priority, x.title, x.detail, x.horizon, x.impact] for x in insights.action_plan(a)])
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'finance-report-{_stamp()}.xlsx'
    wb.save(path)
    return path


def pdf_report(a: Analytics, folder: Path, year: int | None = None) -> Path:
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos
    year = year or a.today.year
    y = reporting.year_summary(a, year)
    review = insights.annual_review(a, year)
    pdf = FPDF()
    pdf.set_auto_page_break(True, margin=15)
    pdf.add_page()

    def heading(text: str, size: int = 14) -> None:
        pdf.set_font('Helvetica', 'B', size)
        pdf.cell(0, 9, _latin(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_font('Helvetica', size=10)

    def line(text: str) -> None:
        pdf.multi_cell(0, 5.5, _latin(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def kv(rows: list[tuple[str, str]]) -> None:
        for k, v in rows:
            pdf.cell(95, 6, _latin(k))
            pdf.cell(0, 6, _latin(v), new_x=XPos.LMARGIN, new_y=YPos.NEXT, align='R')

    def d(cents: float) -> str:
        return f'-${-cents / 100:,.0f}' if cents < 0 else f'${cents / 100:,.0f}'

    heading(f'Financial report {year}' + (' (year to date)' if y['partial'] else ''), 18)
    line(f'Generated {datetime.now():%B %d, %Y}. Household: {a.profile.get("household_name") or ""}')
    pdf.ln(2)
    heading('Summary (actual)')
    kv([('Take-home income', d(y['net_income'])), ('Spending', d(y['expenses'])), ('Saved', d(y['savings'])),
        ('Invested from bank accounts', d(y['contributions'])),
        ('Net worth', f'{d(y["nw_start"])} -> {d(y["nw_end"])}'), ('Debt', f'{d(y["debt_start"])} -> {d(y["debt_end"])}')])
    pdf.ln(2)
    heading(f'Annual review: {review["overall"]}')
    for item in review['items']:
        target = f'${item["target"]:,.0f}' if item['target'] else 'n/a'
        line(f'- {item["item"]}: actual ${item["actual"]:,.0f} vs. {target} ({item["status"]})')
    pdf.ln(1)
    line('Key reasons: ' + ' '.join(review['reasons']))
    pdf.ln(2)
    heading('Top spending categories')
    for category, cents in review['top_categories']:
        kv([(category, d(cents))])
    pdf.ln(2)
    ret = a.retirement
    if ret:
        heading('Retirement (estimates)')
        mc = a.monte_carlo
        kv([('Required corpus at retirement', f'${ret.corpus_required:,.0f}'),
            ('Projected corpus', f'${ret.corpus_at_retirement:,.0f}'),
            ('Gap (+) / surplus (-)', f'${ret.gap:,.0f}'),
            ('Probability of success', f'{mc.success_rate:.0f}%' if mc else 'n/a')])
        pdf.ln(2)
    heading('Recommended next steps')
    for x in insights.action_plan(a)[:8]:
        line(f'{x.priority}. {x.title}: {x.detail} (impact: {x.impact})')
    pdf.ln(3)
    pdf.set_font('Helvetica', 'I', 8)
    line(DISCLAIMER)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'financial-report-{year}-{_stamp()}.pdf'
    pdf.output(str(path))
    return path


def _latin(text: str) -> str:
    """Core PDF fonts are Latin-1 only."""
    return (str(text).replace('→', '->').replace('—', '-').replace('–', '-').replace('•', '*')
            .replace('’', "'").replace('“', '"').replace('”', '"').replace('…', '...')
            .encode('latin-1', 'replace').decode('latin-1'))


def full_export(a: Analytics, folder: Path) -> Path:
    """Everything in the vault as CSV files + JSON, zipped (data portability)."""
    store = a.store
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'finance-data-export-{_stamp()}.zip'
    tables = ['accounts', 'balances', 'transactions', 'statements', 'budgets', 'holdings', 'investment_txns', 'goals',
              'insurance', 'estate_items', 'merchant_rules', 'custom_categories', 'assumptions', 'alerts', 'audit_log',
              'forecast_runs', 'health_scores', 'annual_reviews', 'plan_snapshots', 'imported_files']
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for table in tables:
            rows = [dict(r) for r in store.query(f'SELECT * FROM {table}')]
            if not rows:
                continue
            buffer = io.StringIO()
            writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
            zf.writestr(f'{table}.csv', buffer.getvalue())
        zf.writestr('profile.json', json.dumps(store.get_profile(), indent=2, default=str))
        settings = {k: v for k, v in store.all_settings().items() if 'secret' not in k and 'api_key' not in k}
        zf.writestr('settings.json', json.dumps(settings, indent=2, default=str))
        zf.writestr('README.txt', 'Export from Finance Command Center. Amounts are in cents (integer); negative = money '
                                  'leaving the account; liability balances are amounts owed. This file is NOT encrypted.\n')
    with store.tx('viewer', bump=False) as conn:
        store.audit(conn, 'export', 'data', details={'file': path.name})
    return path
