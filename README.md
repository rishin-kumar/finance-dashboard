# Finance Command Center

A private desktop app for your household finances. It opens in its own window (no web browser) and reads the bank, card, investment and loan statements you drop into a folder. From those it builds budgets, net worth, investment analysis, retirement plans, what-if scenarios, alerts and an annual review.

Everything stays on your computer. Your data is stored in an encrypted vault (AES-256-GCM) that opens only with your password.

---

## Quick start: the app (no terminal needed)

Download the file for your computer, then double-click it.

| Computer | File | Start it |
|---|---|---|
| Mac with Apple silicon (M1 or later) | `Finance-Command-Center-macOS-apple-silicon.zip` | Double-click the zip, drag **Finance Command Center** into *Applications*, then open it. |
| Intel Mac | `Finance-Command-Center-macOS-intel.zip` | Same as above. |
| Windows 10/11 | `Finance Command Center.exe` | Double-click it. Startup takes a few seconds while it unpacks. |

**First launch.** The app is not signed with a paid Apple or Microsoft developer certificate, so the system warns you once.
- **Mac:** if you see *"cannot be opened because the developer cannot be verified"*, open *System Settings → Privacy & Security*, scroll down and click **Open Anyway**. Alternatively, right-click the app and choose **Open**.
- **Windows:** if SmartScreen says *"Windows protected your PC"*, click **More info → Run anyway**.

**Your data folder.** The app keeps your inbox and encrypted vault in **Documents/Finance Command Center/FinanceData**. Drop statements into its `Inbox` folders. The *Open inbox folder* button in the app takes you there. Session files and a log (`app.log`) are kept in *~/Library/Application Support/Finance Command Center* on Mac, or *%APPDATA%\Finance Command Center* on Windows.

The rest of this guide applies to the app as well, starting at *section 3*. Sections 1 and 2 cover running it from source instead.

## 1. Install from source (one time)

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

## 2. Run from source

```bash
.venv/bin/python main.py            # your own data, kept in ./FinanceData
.venv/bin/python main.py --demo     # try it first with a fictional household
```

| Option | What it does |
|---|---|
| `--offline` | Locks offline mode on: the app can never connect to anything, and the setting cannot be changed in the app. |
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

**Edited a file?** Keep the same name and folder, then scan again. The new version replaces the old one, so deleted or changed rows are updated too. To rebuild everything from your files, for example after deleting several files, use **Rescan all files** on *Import & inbox*. A backup is made first, and category changes you made by hand are kept.

**Where does a number come from?** Click a figure, a budget row or a chart column (double-click a cash-flow column) to see the transactions behind it. Each transaction links to its file and the exact row or page. The *Data sources* page lists every imported file and what it provided.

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

## 6. Offline mode (on by default)

The app starts **offline** and stays offline until an owner turns it off. While it is on, the app cannot connect to anything outside your computer: not over wifi, ethernet, cellular or any other route, and not even a DNS lookup. The only traffic it allows is the app talking to its own window.

- **What stops working:** only the two optional online features, the Claude advisor and bank connections. Importing files, budgets, forecasts, reports and the local advisor all work offline. The app has no update checks, analytics or other background connections.
- **Fails safe:** it is offline before you sign in, on the sign-in screen, and whenever the app is locked. After you sign in it follows your choice in **Settings → Network**, where an owner can turn it off (with a confirmation) or back on.
- **Check it:** *Settings → Network → Run the check* tries four ways of reaching the internet and shows that each was stopped before anything was sent. The page also lists anything that tried to connect, including content the window refused to load. The top bar shows an **OFFLINE** or **ONLINE** badge.
- **Lock it on:** start the app with `--offline` (or set `FINANCE_APP_OFFLINE=1`) and the setting cannot be changed in the app at all.
- **Limits:** this is a guard built into the app, not an operating-system firewall. For a guarantee that does not rely on the app, also block it in your system firewall (Little Snitch or LuLu on Mac, Windows Defender Firewall on Windows).

## 7. Security

- The database and archived statements are encrypted with AES-256-GCM. Your password unlocks the key through scrypt.
- There are no cloud servers. The UI is served only to this computer (127.0.0.1) and rejects requests from anything else. Offline mode (above) goes further and blocks every outside connection.

- Each person can have their own sign-in as an **owner**, **editor** or **viewer**, with optional two-factor codes from an authenticator app.
- The app locks automatically after idle time (10 minutes by default) and every change is recorded in the audit log.
- An encrypted backup is made after every import. Copy `.vault/` (including `vault.json`) to an external drive for disaster recovery.
- Retention settings can delete old transactions and statements, and you can export or erase all your data at any time.

## 8. Troubleshooting

| Problem | Fix |
|---|---|
| The window doesn't open | Check that pywebview is installed (`.venv/bin/pip show pywebview`). To diagnose, run once with `--browser`. |
| "Address already in use" | Use `--port 8123`. |
| A PDF imports 0 transactions | It may be a scan: install Tesseract, or download the CSV/OFX version from your bank instead. |
| A statement shows "Reconciled: NO" | The file may be missing pages or transactions. Open *Import & inbox → Statement reconciliation* for the difference. |
| Forgot your password | On the sign-in screen choose **Forgot your password? Use your recovery key**. |
| Want to start over | Use *Reports & export → Erase all financial data*, or delete the `FinanceData` folder (this destroys everything). |
| The app (Mac/Windows download) doesn't start | Look at `app.log` in the folder named under *Your data folder* above. |

## 9. Development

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

### Building the Mac and Windows apps

PyInstaller packages the app. It cannot cross-compile, so each operating system builds its own app.

```bash
uv pip install --python .venv/bin/python -r packaging/requirements-build.txt
.venv/bin/python packaging/build.py     # on a Mac: dist/Finance Command Center.app + a zip to share
```

On Windows, run `.venv\Scripts\python packaging\build.py` to get `dist\Finance Command Center.exe`.

To build all three (Apple silicon Mac, Intel Mac, Windows) without owning each machine, use the GitHub Actions workflow `.github/workflows/build-apps.yml`. Start it from the repository's *Actions* tab and download the apps from the run's *Artifacts*. Pushing a tag such as `v1.0.0` attaches them to a GitHub Release.

Tesseract (OCR for scanned PDFs) is not bundled. The app works without it, and text PDFs, CSV, Excel, OFX and QIF are unaffected.

## License

Copyright 2026 Rishin Kumar. Licensed under the [Apache License, Version 2.0](LICENSE). See [NOTICE](NOTICE).

The packaged apps include third-party open-source libraries, each under its own license.
