# M5 report: purchases and returns

Status (2026-12-23): **M5 complete.** Nothing is committed.

## Final gate (M5f)

| Check | Result |
|---|---|
| Full backend run, restricted login | 361 passed, 1 failed (10 min 35 s); the failure was a too-strict M4 guard test (see below), now fixed and passing on its own |
| `ruff check`, `ruff format --check` | clean |
| `mypy` | clean (167 files) |
| `makemigrations --check`, `setup_db_roles --grants-only`, `check_rls` | clean |
| Front end: `tsc`, `vitest`, `vite build` | clean, 38 tests passed, build OK |
| Secrets | `.env` is git-ignored; nothing secret added |

**The one failure.** `test_every_document_type_declares_what_it_locks_and_keeps_the_overdraft_guard` (M4) required that no document type override `lock_for_posting` or `check_can_reverse`. M5 adds three legitimate overrides: Invoice (FR-A10, no reversal while approved returns exist), Customer refund (limit is the customer's credit) and Sales return (return limits at approval). Each adds a check and then calls `super()`, so the overdraft guard still runs. The test now allows an override only if its source calls the base method. The full suite was not re-run after this test-only change.

## What M5 built

- **Vendors (FR-V):** vendors, purchase items (free-text unit label), vendor opening balances (VOB), purchase bills (BILL) with discount and paid-now lines, vendor payments (VPAY), vendor credit notes (VCN: goods or discount). Vendor FIFO reuses the customer allocator; credit notes count as receipts. Vendor statement. Repeated vendor bill number only warns.
- **Ledger:** `JournalLine.vendor`; account 2100 requires a vendor and no other party.
- **Refunds (FR-P5):** customer refunds (RFD) reduce customer credit; limit checked at creation and again at approval under the customer lock.
- **Returns (FR-R, FR-A10):** sales returns (RET) credited to their own invoice; limits per item (matches plan decision 4, a deviation from the SRS "by category", recorded in `docs/DECISIONS.md`) plus money not above invoice net; checked at creation and approval; invoice reversal is refused while approved returns exist.
- **Screens:** Vendors, Purchase items, New bill, Purchase bills, Vendor payments, Vendor credit notes, vendor statement, refunds on Payments, Return goods, Returns list.

## Tests added in M5

Purchases and credit-note posting and FIFO, refund and return limit tests, extended two-farm isolation sweep (17 queue types), Hypothesis two-farm random mix (balance, no negative cash, vendor/customer balance equals due minus credit, returns within sold, 2100 rule), three real-thread races (refunds, returns, vendor payments), 9 front-end tests. Mutation checks: loosening the refund limit, loosening the return limit and removing the customer/invoice locks were each caught.

Real-browser check on the demo farm: vendor with opening balance, bill with part payment, FIFO status, vendor statement, return blocked above the limit and approved within it.

## Still open

- Carried from M1/M2 (unanswered): `farms_farmdomain` exempt from RLS; TRUNCATE allowed for the table owner on audit and journal tables; SECURITY DEFINER trigger functions; composite-FK check; lock order in `locking.py`. All in `docs/DECISIONS.md`.
- FR-V9 (aged payables report and CSV) is in M6.
- Overdraft is checked on the current balance, not per past date. Docker/CI files remain unverified (Docker is not installed here).
