# Finance Command Center

A private desktop app for your household finances. It opens in its own window (no web browser) and reads the bank, card, investment and loan statements you drop into a folder. From those it builds budgets, net worth, investment analysis, retirement plans, what-if scenarios, alerts and an annual review.

Everything stays on your computer. Your data is stored in an encrypted vault (AES-256-GCM) that opens only with your password.

---

## 1. Install (one time)

You need **Python 3.12 or newer** (3.14 recommended) and [uv](https://docs.astral.sh/uv/) (or plain `pip`).

```bash
cd "/path/to/Finance App"
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -r requirements.txt
```

Without uv:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

**Optional:** install [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) if you want to read *scanned* (image-only) PDF statements. On macOS: `brew install tesseract`. PDFs that contain real text, which is most bank downloads, work without it.

## 2. Run

```bash
.venv/bin/python main.py            # your own data, kept in ./FinanceData
.venv/bin/python main.py --demo     # try it first with a fictional household
```

| Option | What it does |
|---|---|
| `--demo` | Uses a made-up sample household in `./DemoData`. Sign in as **demo** / **Demo-Password-2026!** |
| `--reset-demo` | Rebuilds the demo data from scratch (use with `--demo`). |
| `--data-dir PATH` | Keeps your inbox and vault in another folder (for example an encrypted external drive). |
| `--port N` | Uses a different local port if 8000 is taken. |
| `--browser` | Troubleshooting only: opens the UI in your browser instead of a desktop window. |

The first time you run it without `--demo`, the app asks you to create a password. It then shows a **recovery key** once. Write the key down and keep it somewhere safe. It is the only way back in if every password is forgotten.

A **guided walkthrough** starts after setup. It shows the inbox folder, asks a few questions about your household, imports your first files and tours the app. You can replay it anytime with the **?** button in the top bar.

## 3. Add your data: the inbox folder

```
FinanceData/
├── Inbox/
│   ├── Bank Accounts/   checking & savings statements
│   ├── Credit Cards/    card statements or activity exports
│   ├── Investments/     brokerage, 401(k), IRA, HSA, 529 statements or holdings exports
│   ├── Loans/           mortgage, auto, student-loan statements
│   └── Manual Data/     your household profile, budgets, balances, goals (YAML/JSON/CSV)
├── Templates/           ready-to-fill examples for Manual Data
├── Exports/             reports you generate (not encrypted)
└── .vault/              encrypted database, encrypted statement archive, backups (do not edit)
```

1. Download statements from your bank's website and drop them into the matching subfolder. Supported formats: **PDF, CSV, Excel (.xlsx), OFX, QFX, QIF**.
2. Copy `Templates/household-template.yaml` into `Inbox/Manual Data/` and fill it in. It covers ages, income, 401(k) and match, Social Security estimates, budgets, goals, insurance and assets like your home.
3. Press **Scan inbox** on the *Import & inbox* page. By default the app also scans automatically when you sign in.

Rescanning is safe. Files already imported are skipped, overlapping statements are de-duplicated, and transfers between your own accounts (such as card payments) are matched so they are never counted as spending. Each statement is checked against its opening and closing balance, and any mismatch is flagged.

If a transaction lands in the wrong category, fix it once on the *Transactions* page. The app learns the merchant and applies the fix to the rest.

**Bank connections (optional).** If you have your own Plaid developer keys, *Settings → Bank connections* can pull transactions directly, with your consent per connection. Statement files remain the default and need no account.

## 4. What's inside

| Area | Pages |
|---|---|
| Overview | Dashboard (monthly, annual, net worth and retirement tabs), action plan and health score, alerts, advisor |
| Spending | Budget vs. actual (with explanations of increases), transactions, cash flow, recurring charges and subscriptions |
| Wealth | Accounts and net worth, debt payoff, investments (allocation, concentration, fees, tax-loss harvesting) |
| Planning | Retirement (Monte Carlo, stress tests, Social Security timing, withdrawal order), what-if, goals, tax, protection (emergency fund, insurance, estate), annual review |
| Data | Import, reports (Excel, PDF, full data export), settings, audit log |

Every number is labeled as **Actual**, **Current balance**, **Assumption** or **Estimate**. Projections are estimates, not guarantees, and the app is educational, not personalized investment, tax or legal advice. You can change every assumption (inflation, returns, tax brackets and more) in *Settings → Assumptions*. Each save creates a new version.

## 5. The advisor

The **local advisor** works offline. Ask questions like *"Can I afford a $50,000 vehicle?"*, *"Am I on track to retire at 60?"* or *"Why did my dining expenses increase?"*. Each answer shows the reasoning, the assumptions behind it, the expected impact, the risks and the alternatives.

The **Claude advisor** is optional and off by default. Turn it on in *Settings → AI advisor* after reading what is shared. Claude explains the results, and every number still comes from this app's own calculations. Account numbers, passwords and your statement files are never sent. To sign in to the Claude API:

```bash
ant auth login        # recommended; or set ANTHROPIC_API_KEY, or paste a key in Settings → AI advisor
```

## 6. Security

- The database and archived statements are encrypted with AES-256-GCM. Your password unlocks the key through scrypt.
- There are no cloud servers. The UI is served only to this computer (127.0.0.1) and rejects requests from anything else.
- Each person can have their own sign-in as an **owner**, **editor** or **viewer**, with optional two-factor codes from an authenticator app.
- The app locks automatically after idle time (10 minutes by default) and every change is recorded in the audit log.
- An encrypted backup is made after every import. Copy `.vault/` (including `vault.json`) to an external drive for disaster recovery.
- Retention settings can delete old transactions and statements, and you can export or erase all your data at any time.

## 7. Troubleshooting

| Problem | Fix |
|---|---|
| The window doesn't open | Check that pywebview is installed (`.venv/bin/pip show pywebview`). To diagnose, run once with `--browser`. |
| "Address already in use" | Use `--port 8123`. |
| A PDF imports 0 transactions | It may be a scan: install Tesseract, or download the CSV/OFX version from your bank instead. |
| A statement shows "Reconciled: NO" | The file may be missing pages or transactions. Open *Import & inbox → Statement reconciliation* for the difference. |
| Forgot your password | On the sign-in screen choose **Forgot your password? Use your recovery key**. |
| Want to start over | Use *Reports & export → Erase all financial data*, or delete the `FinanceData` folder (this destroys everything). |

## 8. Development

```bash
.venv/bin/python -m pytest -q      # engines, import, encryption, advisor and every page (simulated UI)
```

The project is laid out as follows:

- `main.py` is the entry point.
- `finance_app/engine/` holds the deterministic calculations. They are pure functions and are unit-tested.
- `finance_app/ingest/` holds the file parsers and the inbox scanner.
- `finance_app/storage/` handles the encrypted vault and database.
- `finance_app/services/` combines the engines into dashboards, insights and reports.
- `finance_app/advisor/` holds the local and Claude advisors.
- `finance_app/ui/` holds the NiceGUI pages.

Tests and the demo use only fictional data.
