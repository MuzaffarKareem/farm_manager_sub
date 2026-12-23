# M4 report: cash, expenses, partners

Status (2026-12-22): **M4 complete.** Nothing is committed.

## Final gate (M4g)

| Check | Result |
|---|---|
| Full backend run, restricted login | **310 passed, 0 skipped** (6 min 40 s) |
| `ruff check`, `ruff format --check` | clean |
| `mypy` | clean (145 files) |
| `makemigrations --check`, `migrate`, `setup_db_roles --grants-only`, `check_rls` | clean |
| Front end: `tsc`, `vitest`, `vite build` | clean, 29 tests passed, build OK |
| Secrets | `.env` is git-ignored; no secrets tracked |

## What M4 built

- **Cash and bank (FR-K):** financial accounts incl. partner custody, opening balances (COB), transfers (TRF), adjustments (ADJ), append-only cash counts (CNT) with note denominations.
- **Expenses (FR-E):** expense heads with their own ledger accounts and starter heads, expenses (EXP) paid from cash, bank, custody or "paid personally by partner", reimbursements (RMB, never an expense, overpay flagged), money in (MIN).
- **Partners (FR-PT):** partners with custody accounts, shares with history, profit allocations (PRF, Owner only, largest-remainder split), withdrawals (WDR), custody settlement, partner statements.
- **Cross-cutting:** one overdraft guard for every cash-moving document (approval and reversal, under the account lock); `describe()` summary line for the approval queue; create-and-approve is atomic (a refused approval leaves nothing behind).
- **Screens:** Cash and bank, Cash count, account statement, Expenses, Money in, Partners, Partner detail and statement, Profit shares; invoice and payment edit while pending.

## Tests added in M4

Posting shapes per document type, overdraft and simultaneous-approval tests, count append-only triggers, Hypothesis random mixes on two farms (invariants and overdraft prediction), threaded two-farm approval test, document-type guard test, API tests, 13 front-end tests.

## Still open (carried from M1/M2, unanswered)

`farms_farmdomain` is exempt from RLS; TRUNCATE is allowed for the table owner on audit and journal tables; trigger functions are SECURITY DEFINER; composite-FK check; lock order in `locking.py`. All recorded in `docs/DECISIONS.md`.

## Not in M4

Overdraft is checked on the current balance, not per past date (plan decision 2). Docker/CI files remain unverified (Docker is not installed here).
