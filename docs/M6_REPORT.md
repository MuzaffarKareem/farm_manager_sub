# M6 report: reports and dashboard

Status (2026-12-23): **M6 complete.** Committed and pushed phase by phase (M6a to M6f) on `phase-1-foundation-tenancy`.

Acceptance (SRS section 23): "Reports reconcile with the ledger; trial balance balances." Met: see the property test below.

## Final gate (M6f)

| Check | Result |
|---|---|
| Full backend run, restricted login | **453 passed** (21 min 16 s) |
| `ruff check`, `ruff format --check` | clean (193 files) |
| `mypy` | clean (193 files) |
| `makemigrations --check`, `setup_db_roles --grants-only`, `check_rls` | clean |
| Front end: `tsc`, `vitest`, `vite build` | clean, 58 tests passed (6 files), build OK |
| Secrets | `.env`, `.localdb`, `.venv` git-ignored; nothing secret committed |

## What M6 built

- **M6a sales reports:** daily sales, eggs by category, average rate per Box, sales by customer, payments received.
- **M6b money reports:** cash book, trial balance, money check, day summary (A4 print).
- **M6c aging and accounts:** receivables and payables aging, partner balances, expense detail, monthly summary.
- **M6d month reports:** `LeftoverStock` table (RLS, same-farm key, Owner-only entry, audited re-entry), month-end carry-over, income and expenses, cost per Box and margin.
- **M6e dashboard:** one request, period buttons, four tiles with change on the same days last month, daily bars with table twin, money per account and custody, per-Box figures, categories, needs-attention list, latest entries. It is now the landing page.
- **M6f:** reconciliation property test, full run, this report.

Every report is read-only, Owner and Admin, filters `from`/`to`/`as_of`/`day`, `?as=csv` download (formula-injection safe), and uses approved documents only.

## Tests added in M6

- `tests/reports/`: sales (16), money (14), accounts (17), month reports (26), dashboard (15), reconciliation (1 property test, 25 random mixes on two farms).
- **Reconciliation (PLAN 9.6 item 1):** after every random step on either farm: journal balances and trial balance balances; money check difference is 0.00; daily sales equal approved invoices less approved returns; receivables and payables aging equal customer and vendor balances; each cash book closes on its account's ledger balance; dashboard tiles, daily bars and account balances equal the reports and the ledger.
- Isolation sweep covers every report URL, every CSV, the carry-over and the dashboard; Farm A control still sees its own data.
- Database test: leftover stock cannot name another farm's item.
- Front end `m6.test.tsx`: reports, drill-down, carry-over entry form, dashboard.

## Decisions and notes

See `docs/DECISIONS.md` (M6a to M6d notes). Carry-over applies to whole calendar months only; returns are not netted against carry-over; expenses are shown gross of returned money on a head in Income and expenses.

## Still open

- Performance for 10,000 documents per farm was not measured separately; reports are plain indexed aggregates and no cache was added (PLAN 9 item 9).
- M1/M2 deviations remain open in `docs/DECISIONS.md`: `farms_farmdomain` RLS exemption; TRUNCATE allowed for the table owner on audit and journal tables; SECURITY DEFINER trigger functions; composite-FK check; lock order in `locking.py`.
- Next: M7 (permissions and partner-login screen).
