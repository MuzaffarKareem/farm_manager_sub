# Farm Ledger Platform: build plan

Source of truth: `SRS_MULTIFARM.md` (new, empty project). `MULTI_FARM_DESIGN.md` was written for retrofitting the old Friends system. Its migration steps (Farm #1, expand/code/contract, live `farm_app` check) **do not apply**: SRS decision D16 puts that migration out of scope. Its ideas are already folded into the SRS.

Status: **awaiting owner approval of the M1 plan and the package list (SRS 3.3 rules 1 and 4). No code or git repo exists yet.**

## 1. Whole plan (SRS section 23)

| M | Milestone | Acceptance |
|---|---|---|
| M1 | Foundation and tenancy: skeleton, CI, Farm, FarmDomain, minimal Membership, farm context, scoped manager, middleware, RLS machinery, db roles, audit, numbering, idempotency, sign-in, isolation harness | Isolation tests 3, 4, 6, 7, 8, 10, 11 pass on a throwaway farm table, none skipped; role precondition (FR-T5) verified |
| M2 | Ledger and approvals: chart, journal, balanced trigger, append-only, reversal, approvals service and queue, Hypothesis tests | SRS 22.2 ledger and approval tests |
| M3 | Masters, sales, payments (FIFO), opening balances, printing | Sales and FIFO tests; screens built |
| M4 | Cash, expenses, partners | Overdraft and custody tests |
| M5 | Purchases and returns, refunds | Vendor FIFO and return-limit tests |
| M6 | Reports and dashboard, CSV, print | Reports reconcile with ledger; trial balance balances |
| M7 | Users and permissions: farm usernames, PersonFarm, invitations, custom roles, `HasPermission`, support access | Matrix test and 22.4 tests |
| M8 | Subscriptions | State table tested row by row |
| M9 | Onboarding and platform console: starter template, `provision_farm`, checklist, CSV import, branding | Template equals seeded data; new farm reaches Balanced |
| M10 | Launch: per-farm export, restore tool, throttling, monitoring, 20-farm load test, deploy guide | Owner signs checklist |

Each milestone: own branch `phase-N-name`, own plan approved before coding, tests first for ledger, posting, permission and isolation code, screen built with its backend step, `frontend/src/modules/registry.ts` kept current. Commit and push only when you ask.

## 2. M1 in detail

Branch: `phase-1-foundation-tenancy` (after `git init`, no commits until you ask).

### 2.1 Database roles (FR-T5, FR-T21)
Roles are cluster-wide, so names are unique to this project.

| Role | Attributes | Used for |
|---|---|---|
| PostgreSQL superuser (yours) | existing | Only `setup_db_roles` and creating test roles. Password goes in `backend/.env`, never in chat or git |
| `fl_owner` | LOGIN, CREATEDB, NOSUPERUSER, NOBYPASSRLS; **owns** the tables | Migrations, backups, test DB creation |
| `fl_app` | LOGIN, NOSUPERUSER, NOBYPASSRLS, **owns nothing**; SELECT/INSERT/UPDATE/DELETE granted per table, UPDATE/DELETE revoked on append-only tables | The running application |
| `fl_test_<random>` | throwaway, created and dropped by the test fixture | Isolation tests (the restricted login) |

`setup_db_roles` verifies from `pg_roles` / `pg_tables` that `fl_app` is not superuser, has no BYPASSRLS and owns no table, and fails otherwise. If this ever cannot hold, fall back to `FORCE ROW LEVEL SECURITY` (FR-T5).

### 2.2 Layout created in M1
```
backend/
  config/ (settings base/dev/test, urls, wsgi)
  apps/core      numbering (DocumentSequence per farm), idempotency, db_constraints, ISOLATION check command
  apps/farms     Farm, FarmDomain, farm context (contextvar), FarmOwned base + scoped manager, FarmMiddleware, farm_context() helper for scripts/tests
  apps/accounts  Person (custom user), Membership (person, farm, role Owner|Admin, farm_username, active), one-Owner partial unique index, sign-in API
  apps/audit     AuditEvent (append-only), IdempotencyKey
  apps/platform  health check only in M1
docs/ PLAN.md DECISIONS.md
.github/workflows/ci.yml, Dockerfile, docker-compose.yml  (written, NOT verifiable here: Docker is not installed)
```
No front end in M1 except the sign-in page (React + Vite, in the next sub-step, after the backend tests are green).

### 2.3 Build order (tests first)
1. `git init`, branch, `.gitignore` (includes `.env`), venv, pinned requirements, ruff + mypy config.
2. Test infrastructure: pytest-django on real PostgreSQL 16; fixtures `db_owner`, `as_app_login` (switches to a throwaway restricted role); `farm_a`, `farm_b`, `farm_context`. **A skipped isolation test is a failure**: a conftest hook turns skips in `tests/isolation/` into errors.
3. **Throwaway farm table** `core_probe(farm, name, ...)` (test-only app, not shipped) used to prove tenancy machinery before any real model exists.
4. Write isolation tests, watch them fail, then implement:
   - **T3** raw query as `fl_app` with `app.farm_id` unset returns zero rows from every farm table.
   - **T4 (pooled connection).** No pooler locally, so we prove the property it relies on: (a) `set_config(..., true)` is gone after the transaction ends; (b) a second transaction on the same connection sees zero rows; (c) an autocommit read sees zero rows; (d) the middleware's **first** statement in the request transaction is the `set_config` call (query log assertion).
   - **T6** same document number / account code / names / username allowed in two farms; duplicates inside one farm refused.
   - **T7** per-farm counters independent and gap-free, including two concurrent threads.
   - **T8** a Farm A session is refused on Farm B's address (session stores farm id, compared per request, mismatch signs out).
   - **T10** every table with a `farm_id` column has RLS on and a policy (the catalogue check, also run by `setup_db_roles` after every migrate: FR-T20).
   - **T11** `/admin/` and whole-database tools answer a farm Owner with 404/403 (in M1 `/admin/` is not routed on farm addresses; backup endpoints do not exist yet, the test is extended as they appear).
5. Implement: Farm/FarmDomain, context var, `FarmOwned` + scoped manager, middleware, RLS migration helpers in `db_constraints.py`, `setup_db_roles`, numbering, idempotency, audit, Person/Membership, sign-in (same error for wrong farm/name/password, FR-U-2).
6. Gate: `ruff`, `mypy`, all tests green, report the output.

### 2.4 Design decisions I am fixing now (flag if you disagree)
- The scoped manager has `use_in_migrations = False` and raises with no farm. Django follows foreign keys through `_base_manager`; migrations and `RunPython` use `all_farms` explicitly.
- Factories run inside a `farm_context` fixture; there is no implicit default farm.
- One transaction per farm request (`ATOMIC_REQUESTS` behaviour via the middleware); the middleware refuses to continue if the first statement fails.
- Health check and (later) platform console run without a farm.
- Local dev and plain tests run as `fl_owner` (RLS does not apply); only the isolation suite runs as the restricted login (FR-T21).

### 2.5 Not verifiable on this machine
Docker is not installed, so `Dockerfile`, `docker-compose.yml` and the GitHub Actions workflow will be written but reported as **unverified**.

## 3. Packages for approval (SRS 3.3 rule 4)

Named in the SRS (treated as approved unless you object): Django 5.x, djangorestframework, psycopg 3 (binary), pytest, pytest-django, factory-boy, hypothesis, ruff, mypy.

**Needs your yes (not named in the SRS):**
- `django-stubs` and `djangorestframework-stubs` (mypy cannot check Django code without them)
- `python-dotenv` or `django-environ` (read `backend/.env`; I suggest `django-environ`)
- `gunicorn` (production server in the Dockerfile) and `whitenoise` (static files)
- Front end (React + TypeScript + Vite as in the SRS): `react`, `react-dom`, `react-router-dom`, `@tanstack/react-query`, `vitest`, `@testing-library/react`, `eslint`, `typescript`. Chart library: **decided later in M6**.
- Not added: two-step sign-in library (D7), e-mail sender (D12), payment gateway. These stay deferred.

Exact versions are pinned at install time and written to `requirements.txt`.

## 4. M1 status (2026-12-21)
Backend done: 35 tests pass (isolation suite runs as a restricted login), ruff and mypy clean. See `docs/DECISIONS.md` for two SRS deviations awaiting your confirmation. Sign-in page: in progress. Docker, compose and CI files are written but unverified.

Local database (project-local PostgreSQL 16 on port 5433):
`pg_ctl -D .localdb\data -o "-p 5433" -l .localdb\server.log start` (binaries in `C:\Program Files\PostgreSQL\16\bin`).

## 5. M2 plan: ledger and approvals (SRS 5, 6, 7; tests of 22.2)

Branch stays `phase-1-foundation-tenancy` until you ask me to commit; nothing is committed. Rule 4: no new packages.

**`apps/ledger`** (the ONLY writer of journal rows)
- `Account(farm, code, name, is_active)` unique `(farm, code)`; `starter.py` holds the SRS 6.1 starter chart as the single source (FR-L1), applied to a farm by `apply_starter_chart(farm)` (later reused by `provision_farm`).
- `JournalEntry(farm, number JE-…, date, memo, source_type/source_id, reverses OneToOne, reason, created_by)` and `JournalLine(farm, entry, account, debit, credit)`, money `Decimal(14,2)`, CHECK: exactly one of debit/credit is positive.
- DB protection: RLS; **deferred constraint trigger** refuses an unbalanced or empty entry at COMMIT; UPDATE/DELETE on both tables blocked by trigger and revoked from the app login; composite foreign keys `(farm_id, entry_id)` and `(farm_id, account_id)` (FR-T6); a trigger refuses reversing a reversal; `UNIQUE(reverses)` gives "reversed once".
- `services.post_entry()` (checks balance in code first, same farm, active accounts, then writes), `services.reverse_entry(entry, reason)`; `selectors`: account balance, trial balance "as of".

**`apps/approvals`**
- Abstract `FinancialDocument(farm, number, doc_date, status Pending|Approved|Rejected|Cancelled|Reversed, memo, created_by, approved_by/at, decision_reason, journal_entry, reversal_entry)`; unique `(farm, number)`. Each document type provides `doc_type`, `build_lines()`, `editable_fields`, and optional `lock_for_posting()` and `can_reverse()` hooks (rule 6 lock order, FR-A10, overdraft checks in M4).
- `services`: `create` (Pending, numbered), `edit_pending` (audited before/after), `approve` (Owner only, **re-checked in the service**, locks the document row, re-checks status, posts), `reject`/`cancel`/`reverse` (Owner only, reason required), `create_and_approve` (Owner's own entries, FR-A6). Every step audited.
- API: `GET /api/approvals/queue/` (Owner and Admin, read), `POST …/approve|reject|cancel|reverse/` (Owner only). Ledger read API: chart of accounts and trial balance. Real document types arrive in M3+; M2 proves everything with a test-only `ProbeDocument` type.

**Tests first** (all against a real PostgreSQL, restricted login where RLS matters):
unbalanced and empty entries refused at COMMIT; UPDATE/DELETE refused for the app login and the owner (trigger); reversal once only and not reversible; cross-farm line refused by the database; only the Owner approves (service level, even if the view allowed it); approve posts exactly once under two simultaneous approvals; rejected/cancelled never post; approved documents cannot be edited; rolled-back approval leaves no entry or number gap; **Hypothesis**: random sequences of entries, reversals and approvals across two farms keep every farm's trial balance balanced and no line crosses farms.

**Out of M2 (later milestones, as in the SRS):** real money documents, overdraft checks (need cash accounts, M4), FIFO (M3), `require_writable` (M8), `HasPermission` (M7; M2 uses Owner/Admin role checks).

### M2 status (2026-12-21)
Built and green: 72 backend tests (restricted login), ruff, mypy, migration check; Hypothesis two-farm invariants (mutation-checked); nothing committed. Open items listed in the hand-over message: composite FKs on document tables are only demonstrated on the test document type (real tables add them in M3+); overdraft checks wait for cash accounts (M4); approval queue and trial-balance screens come with the first real document type (M3) and reports (M6).

## 6. M3 plan: masters, sales, payments with FIFO (SRS 8, 9, 10; FR-C, FR-I, FR-U, FR-S, FR-P)

Status: **plan only, awaiting your approval. No M3 code exists.** No new packages beyond the front-end list already approved (`react-router-dom`, `@tanstack/react-query`). Nothing is committed.

### 6.1 Five decisions I need from you (each has my recommendation)

| # | Question | Recommendation |
|---|---|---|
| 1 | Customer payments are "received into Farm Cash, a bank or partner custody" (FR-P1), but financial accounts are M4 and partners are M4. | Pull a **minimal `FinancialAccount`** (Farm Cash and bank accounts, nothing else) forward into M3. Partner custody as a destination arrives in M4 with partners. Transfers, counts, adjustments and overdraft checks stay in M4. |
| 2 | Units are fixed Box, Tray, Egg (FR-U1), but feed is sold in whole Bags (FR-I2). | The units table gets a fourth fixed row **Bag** (not an egg unit, only valid for feed items). Users still cannot add or resize units. |
| 3 | Print headers need the farm's address and phone, but `FarmProfile` is M9. | Add a **minimal `FarmProfile`** (address, phone, time zone stays on `Farm`) in M3. Logo and palettes stay in M9. |
| 4 | The SRS does not say customer names must be unique. | **Not unique** (two customers can share a name; the list warns on a duplicate). Only the Walk-in customer is unique per farm. |
| 5 | Refunds (`RFD`) and returns (`RET`) are listed in SRS section 10 and 11 but in milestone M5. | Keep them in **M5** as the SRS plan says. M3 builds FIFO so that credit and return amounts plug in later without change. |

### 6.2 What M3 adds to earlier code

- **Ledger carries who a line is for.** `JournalLine` gets nullable `customer` and `financial_account` columns, each with a same-farm composite key (FR-T6). `LineSpec` accepts them. The ledger service enforces: lines on 1200 need a customer; lines on 1010/1020 need a financial account (1010 only Farm Cash, 1020 only a bank); other accounts forbid both. Existing rows are untouched (adding a nullable column fires no row trigger on the append-only tables; a test proves it).
- **Approvals base gets two small extensions:** `snapshot()` so audit events of an edit include a document's lines (FR-A2), and an `apply_edit()` hook so a document type can replace its lines atomically while pending.
- **Starter template.** One orchestrator `apply_starter_template()` in `apps/farms` calls each app's idempotent `apply_starter()`: chart of accounts (exists), units (Box 360, Tray 30, Egg 1, Bag), egg categories L1, L4, Starter, Dirty, Broken, the Feed Bags item, the Walk-in customer, the Farm Cash financial account. This is the template of SRS 6.1 / FR-L1; a test checks every farm has all of it.
- **Idempotency-Key.** A reusable DRF mixin makes every document-creating POST require the header, replays the saved answer on a retry, and stays correct under two simultaneous retries.

### 6.3 New apps and tables (all farm tables get RLS, a farm column and composite keys; the existing guards fail the build if one is forgotten)

| App | Tables |
|---|---|
| `masters` | `Unit`, `ItemCategory` (with optional default Box rate), `Item` (egg item or Feed Bags, unit rules), `Customer` (name, phone, address, notes, active, credit limit nullable, `is_walk_in` with a unique-per-farm partial index) |
| `cash` (minimal) | `FinancialAccount` (kind farm_cash or bank, name unique per farm, active, ledger account 1010 or 1020, partial unique "one Farm Cash per farm") |
| `farms` | `FarmProfile` (address, phone) |
| `sales` | `Invoice` (INV, `is_invoice`), `InvoiceLine`, `InvoiceLinePart` (unit + quantity "as typed"), `CustomerOpeningBalance` (OB) |
| `payments` | `Payment` (PAY; customer, financial account, optional link to the invoice it was entered with) |

### 6.4 The rules, made precise

- **Line amount (FR-S3).** `box_rate × (boxes×360 + trays×30 + eggs) / 360` computed from integer eggs, rounded half-up **once** to 2 places. Feed: `rate × bags`. Tests: 1 Box + 6 Trays at 4000 = 6,000.00; a Hypothesis test checks the integer method equals the SRS formula and that splitting a line into parts never changes the result before rounding.
- **Invoice posting (FR-S4).** One entry: Dr 1200 (customer) for lines minus discount; Dr 4200 for the discount; Cr 4000 egg lines; Cr 4010 feed lines. The discount must be positive-or-zero and less than the lines total. Inactive customer, item or unit refused (FR-S7). Over-credit-limit never blocks; a selector returns the flag (FR-S6, FR-C3).
- **FIFO, computed never stored (FR-P2, FR-S8, FR-C3).** Debits are approved invoices and opening balances ordered by (document date, opening balance before invoices of the same day, id). Credits are the customer's approved payments, oldest debit first. What is left over is customer credit. Reversing an invoice or a payment simply recomputes. The allocator is a pure function so it can be tested alone, and it already accepts per-invoice direct credits (returns, M5). Customer balance shown on screens equals the sum of that customer's 1200 journal lines; a test asserts both agree for every random scenario.
- **Payment received with an invoice (FR-S9, FR-S10, FR-A8).** The invoice form's payment lines become ordinary `PAY` documents dated the invoice date and linked to it, created with the invoice in one transaction (all or nothing). Editing a pending invoice may add, change or remove payment lines; removing one cancels that pending payment with a reason, the one exception to "only the Owner cancels", implemented as an explicit service path with its own test. Approved payments are only listed. The Owner approves each one from the queue (or creates and approves everything in one step for their own entry, FR-A6).
- **Customer opening balance (FR-C5).** `OB`: Dr 1200 (customer) / Cr 3900.
- **Statement (FR-C4).** Opening balance at the start date, every posting line on 1200 for that customer (invoices, payments, reversals) with running balance, closing balance; printable.
- **Last rate per category (FR-S13)** returned by a selector for the quick-entry form.

### 6.5 API (all Owner/Admin until M7's `HasPermission`; other farms always 404)

Masters: units (list), categories and items (list, add, edit, deactivate), customers (list with balance, credit, over-limit flag; add, edit, deactivate; Walk-in cannot be deactivated), financial accounts (list, add bank, deactivate; Farm Cash never). Sales: invoices (list with filters period, customer, paid status and the count / total / still-owed summary; create with lines and payment lines; detail; edit while pending), opening balances. Payments: list with filters and summary, create with the FIFO preview of what the amount will settle (FR-P4), edit while pending. Reports slice: customer statement. Approvals: the queue and decide endpoints from M2 now serve INV, PAY and OB.

### 6.6 Screens (front end built beside each backend step, SRS rule 6)

React app shell (farm name in the corner, menu hides pages by role, light/dark, phone-friendly), **Approval queue** (the screen deferred from M2), Customers (list, add/edit, opening balance, statement page and print), Invoice form (type-to-search customer, Enter moves to the next field, last rate remembered, lines stack as cards on a phone, payment received block with previous balance / this invoice / received / balance after, Print or New invoice after saving), Invoice list and detail with A5 print and receipt print (farm name, address, phone), Payments page with the FIFO preview. `registry.ts` is updated per step.

### 6.7 Tests first (all as the restricted login; isolation tests are never skipped)

1. Rounding and line amounts (examples above, half-up edge cases, Hypothesis property).
2. Invoice posting: exact journal lines, discount rules, inactive refusal, customer required on 1200, financial account required on 1010/1020, cross-farm party refused by the database.
3. FIFO: pure-allocator unit tests, then Hypothesis over random invoices, payments, reversals: no debit overpaid, oldest first, leftover is credit, statuses consistent, **and** customer balance equals the customer's 1200 journal lines.
4. Payment with invoice is all-or-nothing; pending edit add/change/remove; removal cancels the pending payment with a reason; approved payments cannot be edited.
5. Credit covers the next invoice; reversal of a payment or invoice recomputes statuses.
6. Walk-in unique per farm and cannot be deactivated; Farm Cash unique per farm and cannot be deactivated; the starter template equals what every farm holds.
7. Lock order: invoice approval locks customer then invoice; payment approval locks customer then financial account (captured-SQL tests like M2); simultaneous approvals on one customer do not deadlock.
8. Idempotency: same key replays, same key in two farms does not collide, two simultaneous identical POSTs create one document.
9. **Isolation tests 1 and 2 (endpoint sweep and lists):** a sweep that walks the URL configuration and calls every route as a user of Farm B with Farm A's ids, expecting 404 or an empty list; two farms with different data in every module, no list, summary, statement or dashboard figure contains the other's rows. New routes are covered automatically.
10. Front end: component tests for the invoice form (Enter moves, amount shown, cards on narrow width) and the queue.

### 6.8 Build order (I stop and report after each step; tests green before the next)

M3a masters, minimal cash accounts, FarmProfile, starter template, ledger customer / financial-account columns. M3b invoices and posting, approvals extensions, idempotency mixin. M3c FIFO selectors, payments, payment-with-invoice, opening balances. M3d statements, summaries, endpoint sweep. M3e front end: shell, queue, customers, invoice form, list/detail/print, payments. Final gate: ruff, mypy, pytest, vitest, tsc, `check_rls`, and the in-app requirements checklist.

### 6.9 Not in M3

Partner custody as a payment destination, transfers, cash counts, adjustments, overdraft checks (M4); refunds, returns, the invoice-reversal-blocked-by-returns rule FR-A10, vendors (M5); dashboard and other reports (M6); `HasPermission` and custom roles (M7); `require_writable` (M8); logo and palettes (M9). Performance for 10,000 documents per farm is measured in M6 with the reports; M3 adds the farm-first indexes `(farm, customer, doc_date)` it needs.

## 7. M4 plan: cash, expenses, partners (SRS 5 rules 8-12, 12, 13, 14; FR-K, FR-E, FR-PT)

Status: **plan only, awaiting your approval. No M4 code exists.** No new packages. Nothing is committed. M3 is complete (197 backend tests, 16 front-end tests, checked in a browser).

### 7.1 Decisions I need from you (each has my recommendation)

| # | Question | Recommendation |
|---|---|---|
| 1 | How is partner custody (FR-PT4) modelled? Payments, transfers, expenses, withdrawals can all use it. | A partner gets one **custody financial account** (kind `custody`), created with the partner. Every document already picks a financial account, so custody works everywhere with no special case. Lines on 1300 carry the partner **and** that account. Custody may go negative (flagged); cash and bank never do. |
| 2 | Overdraft rule (SRS rule 11): "never negative" measured when? | Measured on the **current balance** under the lock, at approval and at reversal. Backdated documents are not checked against each past day. (Checking every date would need a running-balance replay on each approval; I can add it later if you want.) |
| 3 | Cash counts (`CNT`, FR-K5) in the SRS "post nothing" but the table is append-only. | A count is **not an approval document**: staff save it straight away, it is append-only, it records notes 5000, 1000, 500, 100, 50, 20, 10 plus coins against the books at that moment. **Farm Cash only** (counting a bank balance makes no sense). The correction is a separate approved adjustment (`ADJ`) which may point at the count. |
| 4 | Starter expense heads (FR-E1). | Feed 5010, Medicine & Vaccines 5020, Labour & Salaries 5030, Transport 5040, Utilities 5050, Repairs & Maintenance 5060. A farm adds more; each new head takes the next free code (step 10) in that farm. Shipped as a template change plus a data migration to every existing farm (FR-L1). |
| 5 | Partner "linked to one login" (FR-PT1). | M4 stores an optional link to a membership; the screen to set it arrives with users in M7. |
| 6 | Suggested profit split (FR-PT3): shares of an amount rarely divide to the cent. | Largest-remainder rounding so the split always adds up exactly to the amount; the Owner can still edit every line. |
| 7 | Where does an expense get paid from (FR-E2)? | Three choices, exactly as the SRS: Farm Cash or a bank account; a partner's custody; or "paid personally by partner X" (credits 2200, owed to that partner). |

### 7.2 What M4 adds to earlier code

- **Ledger lines can name a partner.** `JournalLine.partner` (nullable, same-farm composite key). Rules in the ledger service: 1300, 2200 and 3100 lines **require** a partner; 1300 also requires that partner's custody account; no other account may carry one.
- **One overdraft guard for every cash-moving document.** It reads the balance change straight from the document's own journal lines (any line on a Farm Cash or bank account), checks `balance + change >= 0` under the account lock at approval, and the opposite at reversal. Written once in the approvals layer, so M5's vendor payments and refunds get it free. A guard test asserts every document type locks every financial account its lines touch.
- **A gap in M3 that M4 closes:** reversing an approved customer payment lowers cash today without a check. The guard fixes it, with a test (this is rule 11, not new scope).
- **Queue shows what is being approved.** Documents gain a one-line `describe()` (customer, amount, account) so the Owner sees what they approve; M3's queue only shows the memo.
- **Template change + data migration:** expense heads and their accounts (decision 4); the template test runs against every farm.

### 7.3 New tables (all farm tables with RLS, a farm column and composite keys; the build guards fail if one is forgotten)

| App | Tables |
|---|---|
| `cash` | `FinancialAccount` gains kind `custody` and a partner link; `CashOpeningBalance` (COB), `Transfer` (TRF), `CashAdjustment` (ADJ), `CashCount` + `CashCountLine` (**append-only**, added to the protected tables, rule 21) |
| `expenses` | `ExpenseHead` (own ledger account, active flag), `Expense` (EXP), `Reimbursement` (RMB), `MoneyIn` (MIN) |
| `partners` | `Partner` (never deleted, optional membership link), `PartnerShare` (percent, effective from, history kept), `ProfitAllocation` (PRF) + `ProfitAllocationLine`, `Withdrawal` (WDR) |
| `ledger` | `JournalLine.partner`; account creation service for expense-head accounts |

### 7.4 The rules, made precise

- **COB (FR-K3):** Dr the account / Cr 3900; for a bank or Farm Cash; positive amount.
- **TRF (FR-K4):** Dr destination / Cr source, between any two different financial accounts (cash, bank, custody). Never revenue or expense (test: profit before = profit after). Source cash or bank cannot go negative; two simultaneous approvals cannot both spend the same money (locks in id order, balance re-read under the lock). **Settle custody (FR-PT4):** one action creates a transfer from Farm Cash or a bank into a partner's negative custody, for the amount owed.
- **ADJ (FR-K6):** counted more than the books: Dr account / Cr 5900; short: Dr 5900 / Cr account (short cannot overdraw).
- **MIN (FR-K7):** memo required. Target is either an expense head (money returned, Dr money / Cr head, lowers that head) or Other Income 4900, shown apart from sales. Into cash, bank or custody.
- **EXP (FR-E2):** Dr head / Cr Farm Cash or bank (cannot overdraw), or Cr 1300 for a partner's custody, or Cr 2200 for "paid personally by partner X". Inactive head refused.
- **RMB (FR-E3):** Dr 2200 / Cr cash or bank, **never an expense**. A running balance: paying more than is owed leaves 2200 negative and **flagged, never blocked**. Cannot overdraw the account.
- **PRF (FR-PT5):** **Owner-only to create and approve**; Dr 3200 / Cr 3100 per partner; the lines add up to the total; no cash moves; the system calculates no profit.
- **WDR (FR-PT6):** Dr 3100 / Cr Farm Cash, bank or custody; **never an expense**; drawings may go negative (flagged).
- **Partner balances (FR-PT2, PT7):** custody (1300), owed to partner (2200), profit/drawings (3100), shown separately with flags for negative custody, negative payable, negative drawings; a statement per balance with running balance (the customer statement query, generalised).
- **Shares (FR-PT3):** percent from a date, history kept; they must add up to 100 at every effective date; used only to suggest a split.
- **Account views:** each financial account has a balance computed from lines and a statement; the accounts always sum to 1010, 1020 and 1300 (tested).

### 7.5 API (Owner/Admin until M7's `HasPermission`; other farms always 404)

Cash: accounts (list with balance, add bank, deactivate), opening balances, transfers (+ settle custody), adjustments, counts (create, list), account statement. Expenses: heads (list, add, deactivate), expenses (list with head and date filters and totals by head, create, edit while pending), money in, reimbursements. Partners: list, add, edit, shares, balances and flags, statements, profit allocation (with the suggested split), withdrawals. All creating POSTs need an `Idempotency-Key`. Every new route is covered by the endpoint sweep automatically; the sweep's seed data is extended to M4 tables.

### 7.6 Screens (built beside each backend step)

**Cash and bank** (accounts with balances and flags, add bank, opening balance, transfer, adjustment, cash count form with denominations and the books figure, account statement); **Expenses** (heads, new expense with the three "paid from" choices, list with head filter and totals by head); **Money in**; **Partners** (three balances with red flags, shares, statements, profit allocation with suggested split, withdrawal, reimbursement, settle custody); **queue** with the `describe()` line. M3's payment destination picker also offers custody accounts. Dashboard tiles and the reports are M6. `registry.ts` is updated per step.

### 7.7 Tests first (all as the restricted login; isolation tests never skipped)

1. Overdraft refused at approval for every cash-moving type, and at reversal (including the M3 payment gap); custody and drawings negative allowed and flagged.
2. **Concurrency:** several simultaneous approvals each spending the same cash: exactly the affordable ones succeed, the balance never goes below zero, no deadlock (captured-SQL lock order and real threads, as in M2/M3).
3. Transfer neutrality; reimbursement never an expense (overpay leaves payable negative and flagged); profit allocation moves no cash and the lines equal the total; withdrawal not an expense; money in lowers a head or posts to 4900.
4. Posting shapes: exact journal lines for COB, TRF, ADJ (over and short), MIN (both targets), EXP (three payment sources), RMB, PRF, WDR.
5. Partner rules: every 1300/2200/3100 line names a partner, 1300 also names that partner's custody account; a partner or account from another farm is refused **by the database**; partner cannot be deleted; shares must total 100 and keep history.
6. Cash count append-only (UPDATE/DELETE refused for the app login and by trigger); count figures versus books.
7. **Hypothesis (two farms at once):** random mixes of payments, expenses, transfers, money in, withdrawals, approvals and reversals; after every step every farm's trial balance balances, Farm Cash and every bank account are never negative, financial-account balances sum to 1010 / 1020 / 1300, per-partner balances equal their lines.
8. Template: expense heads and accounts are in every farm; the data migration applies to an existing farm and is repeatable.
9. Guard test: every document type locks every account its lines touch; every cash-moving type uses the overdraft guard.
10. Isolation: sweep extended; lists, balances, statements and queue contain no other-farm row.
11. Front end: transfer form, expense "paid from" choices, cash count totals, partner flags, queue describe line.

### 7.8 Build order (I run each phase end to end, with tests green, and ask you once at the end of each)

- **M4a:** ledger partner column and rules, partners and shares, custody accounts, expense heads + template migration, overdraft guard (and the M3 payment fix), account balances and statements.
- **M4b:** COB, transfers, settle custody, adjustments, cash counts.
- **M4c:** expenses, money in, reimbursements, queue `describe()`.
- **M4d:** profit allocation, withdrawals, partner balances, flags and statements.
- **M4e:** Hypothesis, concurrency and sweep extension; M4 data migration check.
- **M4f:** all front-end screens, plus the pending-edit screens deferred from M3 (editing a pending invoice and its payment lines).
- **M4g:** final gate (ruff, mypy, pytest, vitest, tsc, `check_rls`, requirements checklist) and report.

### 7.9 Not in M4

Vendors, purchases, vendor payments, refunds, returns (M5); dashboard, reports, CSV, carry-over (M6); permissions and the partner-login screen (M7); `require_writable` (M8); opening-balance import and go-live checklist (M9). Overdraft is checked on the current balance, not per past date (decision 2).

## 8. M5 plan: purchases, vendors, returns, refunds (SRS 11, 15; FR-V, FR-R, FR-P5, FR-A10)

Status: **plan only, awaiting your approval. No M5 code exists.** No new packages. Nothing is committed.

### 8.1 Decisions I need from you (each has my recommendation)

| # | Question | Recommendation |
|---|---|---|
| 1 | Unit of a purchase item (FR-V2: "with a unit"). The egg units (Box, Tray, Egg, Bag) are fixed and shared. | A purchase item has a **free-text unit label** (Bag, Bottle, kg, Dose) shown on bills. It converts to nothing, so no unit table is needed. |
| 2 | Vendor FIFO (FR-V8) | **Reuse the pure customer allocator** (`payments/fifo.py`): debits are approved bills and vendor opening balances; credits are approved vendor payments and credit notes. Status computed, never stored. |
| 3 | How a customer refund (RFD) reduces credit | Credit = approved payments **less approved refunds**, then FIFO as today. A refund is refused if it is more than the customer's credit at approval (checked under the customer lock). If a later reversal makes credit negative, the customer simply owes again (the ledger balance is always right). |
| 4 | Return limits (FR-R2) | Per invoice: for each item, returned quantity (in eggs, or bags) may not exceed sold less earlier **approved and pending** returns; and the money returned may not exceed the invoice's net total less earlier returns. Checked at creation **and** again at approval under the invoice lock, so two returns cannot both use the same eggs. |
| 5 | A return credits its own invoice first (FR-R3) | The allocator already accepts a per-invoice direct credit; a return is that credit. Anything beyond the invoice's open amount becomes customer credit as usual. |
| 6 | Vendor ledger line | `JournalLine.vendor` (nullable, same-farm composite key). Rule: every 2100 line names one vendor, no other account may. |
| 7 | Credit note against goods (FR-V7) | Item lines credit the item's expense account; a discount note credits 5800. No link to a specific bill and no quantity limit (the SRS keeps no stock); it settles the vendor's oldest debts by FIFO. |
| 8 | Vendor's own bill number | Stored and shown; a repeat for the same vendor is **warned, never blocked**. |
| 9 | Plan switch (FR-V10) | M5 adds the one check point `purchases_enabled(farm)` returning true; real plans arrive in M8. |
| 10 | Payables report by age (FR-V9, CSV) | Vendor statement in M5; the aged payables report is built with the other reports in M6. |

### 8.2 What M5 adds to earlier code

- `JournalLine.vendor`, with the party rule for 2100 (like customers on 1200).
- Rule-6 locking already names vendors; the document base gets vendor lock targets, and returns lock customer, then invoice, then the return.
- `approvals`: FR-A10, an invoice with approved returns cannot be reversed until they are reversed. Returns lock their invoice at approval so the check and the limits are race-free.
- Customer credit and balance code in `payments/selectors.py` subtract refunds; the existing random test (balance equals ledger, FIFO consistent) is extended to include returns and refunds.
- Starter template: the purchase chart accounts already exist (2100, 5800, 4100); nothing new is needed.

### 8.3 New tables (all farm tables with RLS, a farm column and composite keys)

| App | Tables |
|---|---|
| `purchases` | `Vendor`, `PurchaseItem` (unit label, optional default rate, expense head), `PurchaseBill` (BILL) + `PurchaseBillLine`, `VendorPayment` (VPAY, optional link to its bill), `VendorOpeningBalance` (VOB), `VendorCreditNote` (VCN) + `VendorCreditNoteLine` |
| `payments` | `CustomerRefund` (RFD) |
| `returns` | `SalesReturn` (RET) + `ReturnLine` + `ReturnLinePart` |
| `ledger` | `JournalLine.vendor` |

### 8.4 The rules, made precise

- **BILL (FR-V3):** line = quantity (up to 2 decimals) x rate, rounded half-up once; one discount less than the bill; posts Dr each line's head account / Cr 2100 (vendor); discount Cr 5800. Pending, editable while pending (audited, lines included), Idempotency-Key.
- **Paid now (FR-V4):** payment lines (Farm Cash, bank, custody) saved with the bill as ordinary vendor payments dated the bill date, all or nothing; edit and removal work exactly like invoice payment lines (FR-A8).
- **VPAY (FR-V5):** Dr 2100 / Cr cash, bank or custody; never an expense; cannot overdraw cash or bank (the existing guard); custody may go negative and is flagged.
- **VOB (FR-V6):** Dr 3900 / Cr 2100; can be typed while adding a vendor.
- **VCN (FR-V7):** Dr 2100 / Cr items' expense accounts (goods) or 5800 (discount).
- **Vendor balance and advance (FR-V1):** from 2100 lines; negative shown as an advance.
- **RFD (FR-P5):** Dr 1200 / Cr cash, bank or custody; never more than the customer's credit; cannot overdraw cash or bank.
- **RET (FR-R1 to R3):** against one approved invoice; by item in Boxes/Trays/Eggs (Bags for feed) at the invoice's rate, editable; Dr 4100 / Cr 1200; limits as in decision 4.
- **FIFO for vendors (FR-V8):** pure allocator reuse; opening balance before bills of the same day.

### 8.5 API and screens (Owner/Admin until M7's permissions; other farms 404; creating POSTs need an Idempotency-Key)

Vendors (list with balance and advance flag, add with optional opening balance, edit, deactivate, statement), purchase items, bills (form with lines, discount, paid-now lines, list filters by period, vendor and paid status with totals), vendor payments, credit notes, opening balances, customer refunds (on the customer page and payments list), returns (from an invoice's page). Screens are built beside each backend step; the queue gets `describe()` lines; `registry.ts` is updated.

### 8.6 Tests first (restricted login; isolation never skipped)

1. Posting shapes for BILL (with discount), VPAY, VOB, VCN (goods and discount), RFD, RET.
2. **Vendor FIFO** unit tests (pure) and DB tests incl. credit notes, advances and reversals; Hypothesis: vendor balance equals the 2100 lines and statuses stay consistent.
3. **Return limits:** quantity per item and money per invoice, earlier returns counted, feed bags, edit-while-pending, **two simultaneous returns cannot both use the same eggs** (real threads), FR-A10 (invoice reversal refused until its returns are reversed).
4. Refund limit (never more than credit), simultaneous refunds, overdraft on RFD and VPAY, custody flagged.
5. Paid-now: all or nothing, removal cancels, approved payment lines read-only.
6. Cross-farm: vendor, item, bill, return and refund links refused by the database; sweep extended; the two-farm property test gains bills, vendor payments, credit notes, returns and refunds.
7. Guard tests: every new type locks what it touches and keeps the overdraft guard.
8. Front end: bill form totals, paid-now lines, return screen limits, vendor flags, refund limit message.

### 8.7 Build order (each phase end to end, tests green, one confirmation from you at the end of each)

- **M5a:** vendor ledger column and rule, vendors, purchase items, VOB, bills with paid-now, vendor payments, vendor FIFO, locking.
- **M5b:** credit notes, vendor statement, vendor API.
- **M5c:** customer refunds, sales returns, return limits, FR-A10, customer credit update.
- **M5d:** property tests, concurrency, sweep.
- **M5e:** all screens.
- **M5f:** final gate and report.

### 8.8 Not in M5

Aged payables report and the other reports (M6); permissions (M7); plan switch for purchases (M8, a stub in M5); anything with stock.

## 9. M6 plan: reports and dashboard (SRS 16; FR-RP1 to FR-RP13, FR-V9; M6 acceptance: "Reports reconcile with the ledger; trial balance balances")

Status: **plan only, awaiting your approval. No M6 code exists.** No new packages (charts are plain SVG/CSS; print is the browser's, A4 print styles). Nothing is committed.

### 9.1 Decisions I need from you (each has my recommendation)

| # | Question | Recommendation |
|---|---|---|
| 1 | Month-end carry-over (FR-RP9) has no table yet (`LeftoverStock` is only named in the SRS). | New farm table `LeftoverStock`: one row per month-end per egg category (eggs) plus one feed row (Bags and cost per Bag). **Owner only, not a financial document**: no approval, posts nothing, edits are audited. A month can be re-entered; the latest entry counts. |
| 2 | How old stock is used up (FR-RP9). | Eggs left on the last day of month M are taken, oldest first, by M+1's approved invoice lines of that category (by invoice date, then line order); the value of that part, **at the invoice's own line rate after discount share**, moves from M+1 to M ("adjusted sales"). Feed: adjusted feed expense of M = feed expense of M, less the cost of feed left at the end of M, plus the cost of feed left at the end of M-1. Feed leftover cost defaults from the latest feed bills, newest first, and the Owner may adjust it. |
| 3 | What counts as "feed" and as "expenses" for cost per Box (FR-RP10) and the carry-over. | **Expenses = ledger expense accounts** (type expense), debit less credit, so approved bills, vendor discounts (5800) and reversals are all included, and reimbursements never are. Feed = the expense head the starter template calls Feed (I will confirm its account code before coding). Boxes = eggs sold net of returns / 360, carry-over adjusted. |
| 4 | Receivables aging buckets (FR-RP4). | Age of the **unpaid part after FIFO**, counted from the invoice date (opening balances from their own date), as at the report date; buckets 0-30, 31-60, 61-90, 90+; customers over their credit limit highlighted. Payables aging (FR-V9) uses the same method on vendor bills. |
| 5 | Money check (FR-RP11) must be a real check, not the ledger compared with itself. | "Money we should have" is built **from the documents** (opening balances + payments received + money in + transfers net − vendor payments, expenses, refunds, withdrawals, with reversals), compared with the **journal balance of each account**. Difference must be 0; each line links to its entries. |
| 6 | CSV and print (SRS 16). | Server-side CSV (UTF-8, header row, amounts as plain numbers with 2 decimals). Cells that start with `=`, `+`, `-` or `@` are prefixed with a quote so a spreadsheet cannot run them. Print: A4 print stylesheet with farm name, title, period and print date on every report; always light. PDF is not built. |
| 7 | "This week" and period edges. | Week starts Monday. Dates are the farm's own calendar dates (as everywhere). "Same days of last month" is the same day numbers, cut at the month's end. |
| 8 | Who may see reports until M7's permissions. | Owner and Admin; the carry-over entry screen is Owner only. |
| 9 | Speed. | Reports are read-only SQL aggregates over indexed ledger and document tables, no cache or summary tables in M6. The dashboard is one request. If a farm's volume makes it slow, a cache is a later decision. |

### 9.2 Principles (every report)

- Read-only (GET only), farm-scoped through the same three layers as everything else, **approved entries only**; a reversed document shows as its entry and its reversal, so totals net out.
- Money comes from the journal where a ledger account exists (cash, receivables, payables, expenses, partners); quantities (eggs, Boxes) come from approved invoice and return lines. Every report states its basis in one line on screen.
- One shared helper for period parsing, CSV writing and the print header; each report declares its columns once and gets screen, CSV and print from it.
- New app `apps/reports` (selectors only, plus the one `LeftoverStock` model and its service); screens beside each backend step; `registry.ts` kept in step.

### 9.3 The reports, made precise

| ID | Built in | Notes |
|---|---|---|
| FR-RP2 Daily sales | M6a | Per day: invoices, eggs, amount after discount, less returns shown in their own column |
| FR-RP3 Eggs by category | M6a | Boxes / Trays / Eggs (normalised) and amount |
| FR-RP13 Average rate per Box | M6a | Line value per 360 eggs before discounts, overall and per category, feed excluded |
| FR-RP8 Sales by customer, payments received | M6a | Net of returns; payments by customer and by account |
| FR-RP5 Cash book | M6b | Farm Cash, a bank or a custody account, running balance |
| FR-RP7 Trial balance | M6b | "As of" date, must say Balanced; existing selector reused |
| FR-RP11 Money check | M6b | Decision 5; also customers owe and we owe vendors |
| FR-RP12 Day summary | M6b | Previous/next day, A4, all sections of the SRS list, approved only, entries waiting approval shown as a count |
| FR-RP4 Receivables aging | M6c | Decision 4 |
| FR-V9 Payables by age (CSV) | M6c | Decision 4 |
| FR-RP8 Partner balances, expense detail, monthly summary | M6c | Expense detail by head and account; monthly summary of sales, collected, expenses, result per month |
| FR-RP9 Month-end carry-over | M6d | Decisions 1 and 2; information only |
| FR-RP6 Income & expenses | M6d | Includes carry-over result; money returned and other income apart from sales |
| FR-RP10 Cost per Box and margin | M6d | Decision 3; margin = average rate per Box less cost per Box |
| FR-RP1 Dashboard | M6e | Period buttons; Sales, Collected, Expenses (daily line, change against last month), Result, daily bars with a table twin, money per account and custody, rate / cost / margin per Box, sales by category, needs-attention list (waiting approval, over credit limit, customers owing and over 60 days, owed to vendors, leftover stock to enter), latest entries; light/dark already remembered per device |

Reports are grouped in the menu as Sales, Money, Partners & accounts, Month & year (a dropdown on phones).

### 9.4 New table

`LeftoverStock` (farm table with RLS, farm column, composite keys): month, kind (egg category or feed), quantity, unit cost for feed, entered by, entered at. One current row per month and kind (a re-entry replaces it and is audited).

### 9.5 API

`GET /api/reports/<report>/` with the report's own filters, `?format=csv` for the download; `GET /api/reports/dashboard/?period=`; `GET/PUT /api/reports/carry-over/<month>/` (Owner only for PUT). Other farms 404.

### 9.6 Tests first (restricted login; isolation never skipped)

1. **Reconciliation:** with a Hypothesis two-farm random mix (the M5 world plus bills, returns, refunds), after every step: trial balance balances; money check difference is 0; daily and monthly sales equal the sum of approved invoices less returns; receivables aging total equals customer balances; payables aging total equals vendor balances; cash book closing equals the account's ledger balance; dashboard tiles equal the matching reports.
2. **Hand-computed examples** for FIFO aging, carry-over (eggs and feed, month boundaries, old-stock-first), cost per Box and margin, rate per Box, day summary sections.
3. **Approved only:** pending, rejected, cancelled never appear; a reversal nets out and appears in the day summary's reversals.
4. **Cross-farm:** the isolation sweep gains every report URL (list, CSV, dashboard, carry-over); a Farm B row never appears in any report or CSV; Farm A control still sees its own data.
5. **CSV:** header, plain amounts, formula-injection prefixing, same totals as the screen.
6. **Read-only:** a report request writes no row and takes no ledger lock.
7. **Carry-over permissions:** Admin gets 403 on PUT, Owner succeeds, edit audited.
8. **Front end:** period buttons, report tables, CSV link, print header, dashboard tiles, needs-attention links, carry-over entry form.

### 9.7 Build order (each phase end to end, tests green, one confirmation from you at the end of each)

- **M6a:** reports app, shared helpers (period, CSV, print header), sales reports (RP2, RP3, RP13, RP8 sales and payments), screens, isolation sweep started.
- **M6b:** money reports (cash book, trial balance, money check, day summary), screens.
- **M6c:** receivables and payables aging, partner balances, expense detail, monthly summary, screens.
- **M6d:** `LeftoverStock`, carry-over, Income & expenses, cost per Box and margin, screens.
- **M6e:** dashboard (backend and screen).
- **M6f:** reconciliation property test, full sweep, final gate and `docs/M6_REPORT.md`.

### 9.8 Not in M6

Permissions and custom roles (M7); `require_writable` and plan switches (M8); farm logo in print headers, per-farm export and CSV import (M9); PDF files; stock keeping of any kind; automatic profit calculation.


## 10. M7 plan: users and permissions (SRS 17; FR-U-1 to FR-U-18; Appendix A; tests of 22.4; M7 acceptance: "Matrix test and tests of 22.4 pass")

Status: **plan only, awaiting your approval. No M7 code exists.** Nothing new is committed. The only package question is two-step sign-in (decision 9); everything else uses what is installed.

### 10.1 Where we are today

Roles are two fixed words on `Membership` (`owner`, `admin`). All 101 route guards are `IsFarmStaff` or `IsFarmOwner`; M2's `require_owner` already re-checks approve/reverse in the service. Sign-in is farm username + password with one error message, no lock, no farm switcher, no invitations; `Partner.membership` exists but nothing sets it. There is no audit-log browser yet. `Person` is a platform table; `Farm.status` exists but is used only from M8.

### 10.2 Decisions I need from you (each has my recommendation)

| # | Question | Recommendation |
|---|---|---|
| 1 | How custom roles sit beside Owner and Admin (FR-U-13). | Owner and Admin stay built in (fixed, not editable). New farm tables `Role` (name, active) and `RolePermission` (role, code). `Membership.role` gains the value `custom` plus a nullable `custom_role` FK (same-farm composite key); a check constraint says `custom_role` is set exactly when role is `custom`. **Admin = every grantable code**; Owner = everything. A custom role can never hold an Owner-only code: refused in the service **and** by a database check against the fixed list of Owner-only codes. |
| 2 | Plan-gating of custom roles ("Plan-gated", FR-U-13) before plans exist (M8). | M7 calls `has_feature(farm, "custom_roles")` through one function that returns true for every farm now. M8 swaps in the real plan check. No plan table in M7. |
| 3 | A "Data entry" role has `sales.create` but must not see customers' balances, yet the invoice form needs a customer picker. | **Pickers:** a create code also unlocks read-only picker lists for what that form needs (names and ids only, no balances, limits or totals): `sales.create` / `payments.create` / `returns.create` gives customers, items, accounts (name only); `purchases.create` gives vendors, purchase items; `expenses.create` gives heads and accounts; `cash.create` accounts; `partners.create` partners. Full lists with balances need the `.view` code. Documented in one table and tested row by row. |
| 4 | What the approval queue shows a custom role. | Only document types the person may view (`<module>.view`). Approve, reject, cancel and reverse need `approvals.decide` (Owner only, never grantable); everyone else sees the queue read-only, as Admin does today. |
| 5 | Sign-in lock (FR-U-10): counted per farm username and per address. | 5 wrong passwords in 15 minutes lock that farm username **and** that address for 15 minutes, in a farm table `SignInFailure` (RLS, so it needs no platform exemption). The address count is therefore per farm. The lock answers with the **same** message as a wrong password (no one learns whether a name exists), and a lock-out is written to the farm's audit log. Numbers are settings, not code. |
| 6 | Farm switcher across addresses (FR-U-3). | Sessions are host-only (FR-T11), so there is no shared login. The switcher only lists the person's farms from the platform table `PersonFarm(person, farm)` as links to each farm's own address, where they sign in with that farm's username and the same password. It shows only when the person has more than one farm. |
| 7 | Invitations without e-mail (FR-U-7, D12). | `Invitation` farm table: role (or custom role), code stored **hashed**, expires in 7 days, used once. The Owner gets the code to read out. A **new** person opens the farm's join page, enters code, a farm username and a strong password. An **existing** person (already in another farm) signs in there, opens "Join another farm" and enters the new farm's address and code; the service resolves the farm from `FarmDomain`, checks the code under that farm's context, and adds the membership and `PersonFarm`. The Owner can never attach someone by typing a name. |
| 8 | Support access (FR section 17.7) with the console not built until M9. | M7 builds the rules and the Owner side: platform table `SupportAccessGrant` (farm, granted by, starts, ends, ended early), an "Allow support" / "End support" control for the Owner (default 24 hours), and the **guard**: a platform operator holds no membership, so a request is served only if the host's farm has an active grant, **GET only**, with a "Support session" banner flag in `/api/auth/me/`, and **every** operator request is written to that farm's own audit log with the operator's name. The operator's entry screen is M9; M7 tests the grant by an API token exchange so nothing is left untested. |
| 9 | Two-step sign-in (FR-U-11, "assumed: required for Owners on paid plans; needs a package, ask first"). | **Not in M7.** It needs a package (`pyotp` or `django-otp`) and a paid-plan rule that does not exist until M8. I recommend deciding it together with M8. Tell me if you want it now and which package. |
| 10 | Audit log browser (FR-U-18; the table exists since M1, there is no screen or API). | Add it in M7 (needed for `audit.view`, and lock-outs and role changes must be visible): newest first, filters for date, user and text, read-only, paged. |
| 11 | Password reset by the Owner (FR-U-6). | Allowed only for a person with **no membership in another farm** (checked in the service, by a platform read of `PersonFarm`). Anyone else gets the plain message "This person uses more than one farm and resets their own password." Self-service change of one's own password screen is added. No e-mail reset in version 1. |

### 10.3 What M7 adds to earlier code

- **`HasPermission(code)`** replaces `IsFarmStaff` / `IsFarmOwner` on every route (101 uses in 13 files). Codes are those of Appendix A plus the Owner-only ones. A route with no `HasPermission` fails a guard test, like the other build guards.
- Owner and Admin are checked through the same function as custom roles, so there is **one** code path; a person's codes are loaded once per request.
- `require_owner` stays in services as the second check for `approvals.decide`, `partners.allocate_profit`, `reports.carry_over_edit`, `users.manage` and `subscription.manage` (the last is used from M8).
- `/api/auth/me/` also returns the person's permission codes, so the menu hides what they cannot use (comfort only; the server is the guard, FR-U-15).

### 10.4 New and changed tables

| Table | Scope | Notes |
|---|---|---|
| `Role`, `RolePermission` | farm (RLS, composite keys) | `RolePermission.code` has a check constraint that refuses the Owner-only codes. |
| `Membership` (changed) | farm | adds `custom_role`; constraint above; still one Owner per farm and one membership per person per farm. |
| `Invitation` | farm | hashed code, role, expiry, used by and when. |
| `SignInFailure` | farm | username, address, time; old rows pruned on sign-in. |
| `PersonFarm` | platform (no farm RLS) | `(person, farm)` only; kept in step with `Membership` by the services that add and deactivate memberships. Because it carries a `farm` column it goes on the existing explicit platform exemption list (the same decision as `farms_farmdomain`; I will add it to `docs/DECISIONS.md`). |
| `SupportAccessGrant` | platform | as above. Also gets the exemption entry. |

### 10.5 The rules, made precise

1. Owner and Admin keep exactly today's rights (the 17.4 matrix), checked by the new matrix test, so nothing changes for existing farms.
2. One Owner per farm; ownership moves only when the Owner names another **active** member and confirms with their password; audited; the old Owner becomes Admin in the same transaction.
3. A person is deactivated by deactivating the membership (and ending their sessions for this farm); nothing is deleted; audit keeps their name. The last active Owner cannot be deactivated.
4. A person's partner link: the users screen has "Link to partner" (the partner-login screen). A partner has at most one login and a login at most one partner; both are **data**, not a role, so a partner's login uses whatever role the Owner gives it (FR section 3).
5. Every role change, deactivation, ownership move, invitation, lock-out and support grant writes a farm audit event with before and after (FR-U-17).
6. The app login, not the code, still decides what data exists: RLS stays the isolation wall; permissions only narrow within a farm.
7. A custom role's permissions are changed only by the Owner; the change takes effect on the person's next request.

### 10.6 API and screens

- `GET/POST /api/users/` (list: Owner and Admin; change: Owner), role change, deactivate, reset password (decision 11), link/unlink partner, `POST /api/users/ownership/`.
- `GET/POST/PUT /api/roles/` and a permission picker grouped by module as in Appendix A.
- `POST /api/invitations/` (Owner), `POST /api/auth/join/` (new person), `POST /api/auth/accept-invitation/` (signed-in person), `GET /api/auth/farms/` (switcher).
- `POST /api/support/allow/`, `POST /api/support/end/`, `GET /api/support/` (Owner).
- `GET /api/audit/` (`audit.view`; paged and filtered).
- Screens: **Users** (list, add with first password, role, deactivate, reset password, partner link, ownership transfer), **Roles** (create and edit custom roles with ticks per module), **Invitations**, **Join**, **Farm switcher** (top bar, only when more than one farm), **Support access**, **Audit log**, **Change my password**. `registry.ts` updated per step; the menu follows the codes.

### 10.7 Tests first (restricted login; isolation never skipped)

1. **Role-by-route matrix (FR-U-16):** every route in the URL configuration, called as: anonymous, Owner, Admin, a custom role with all codes of one module, a custom role with the view code only, a custom role with nothing, a person of another farm, a deactivated person, and an operator with and without a grant. The expected answer is read from one declared table (route → code, method) and compared with SRS 17.4; a route missing from the table fails the build.
2. **Owner-only codes:** a custom role can never hold `approvals.decide`, `partners.allocate_profit`, `reports.carry_over_edit`, `users.manage`, `subscription.manage`, `settings.branding`: refused by the service, by the API and by the database check (raw SQL as the owner role too).
3. **Services re-check:** approving, reversing, allocating profit, editing leftover stock, managing users as a non-Owner whose screen was somehow allowed gets the service refusal (like M2's `require_owner` tests).
4. **One Owner per farm; ownership move** with and without the password; last Owner cannot be deactivated.
5. **Owner cannot reset a multi-farm person's password**; can reset a single-farm person's; password rules (10+ characters, validators).
6. **Invitation flow:** wrong, used and expired codes (all the same message), the 7-day expiry, new person, existing person joining a second farm, the Owner cannot attach a person by name, a code of Farm A is useless on Farm B.
7. **Sign-in lock:** five failures lock name and address; message equals the wrong-password message; locks expire; a lock in Farm A does not lock Farm B; audited.
8. **Pickers (decision 3):** each create code returns only names and ids from its pickers and gets 403 on the full lists.
9. **Approval queue by role** (decision 4).
10. **Support access:** read-only (POST refused), time-limited, ended by the Owner, every operator request in the farm's own log with the operator's name, banner flag present, not reachable without a grant, Farm B unaffected.
11. **Cross-farm:** the isolation sweep gains every new route; users, roles, invitations, grants and audit rows of another farm never appear; `PersonFarm` shows a person only their own farms.
12. **Front end:** users, roles (ticks per module), invitation, join, switcher visible only with two farms, menu hides what a role cannot use, support banner, audit filters.

### 10.8 Build order (each phase end to end, tests green, one confirmation from you at the end of each)

- **M7a:** `Role`, `RolePermission`, `Membership.custom_role`, the permission-code module and `HasPermission`; switch all 101 route guards; permission list in `/api/auth/me/`; the matrix test (first version) and the guard that fails on an unguarded route.
- **M7b:** Users API and screen (add, role, deactivate, reset password, partner link, ownership transfer) and Roles screen; Owner-only tests; menu follows codes; pickers.
- **M7c:** invitations, join, `PersonFarm`, farm switcher, change my password.
- **M7d:** sign-in lock with `SignInFailure` and the lock-out audit events.
- **M7e:** support access (grants, guard, audit into the farm's log, banner, Owner screen) and the audit-log browser.
- **M7f:** full matrix over every route, 22.4 tests complete, isolation sweep, full backend run (in the background), `docs/M7_REPORT.md`, commit and push.

I commit and push once at the end of each phase, as for M6.

### 10.9 Not in M7

Plans, states, `require_writable`, seat limits, feature flags other than the stub (M8); two-step sign-in (decision 9, with M8); the platform console, operator sign-in screen, farm creation and onboarding, branding, CSV import, per-farm export (M9); e-mail sending of any kind (D12); password reset by e-mail.

## 11. M8 plan: subscriptions (SRS 18; FR-B1 to FR-B7; 18.4 guards; tests of 22.4; M8 acceptance: "State table tested row by row")

Status: **plan only, awaiting your approval. No M8 code exists.** Needs no new package unless you ask for two-step sign-in (decision 11).

### 11.1 Where we are today

`Farm.status` (active, suspended, cancelled) exists but nothing sets or reads it. `has_feature(farm, "custom_roles")` is a stub that says yes; it is already called where custom roles are created. There are no plans, subscriptions, billing records or seat limits. Every posting service starts with `require_member` or `require_owner`; there is no write guard. `Membership.save` already keeps `PersonFarm` in step, so it is the natural place for a people counter. Platform operators work only through Django admin on the platform address; the console is M9.

### 11.2 Decisions I need from you (each has my recommendation)

| # | Question | Recommendation |
|---|---|---|
| 1 | Where the state lives, and how time moves it (Trial ends, Past due, grace). | A platform `Subscription` row per farm holds the stored state and its dates. The guard does not trust the stored state alone: `effective_state(subscription, now)` works it out from the dates (trial end, paid-until, grace days), so a farm is read-only the moment it must be even if no scheduled job ran. A command `evaluate_subscriptions` writes the result back and the audit rows; a scheduler for it comes with deployment (M10). |
| 2 | Trial and grace lengths (D10). | Fields on the plan row, defaults from the SRS: trial 30 days, grace 14 days. You can change them in the plan editor without a code change. |
| 3 | Plan prices. | Plan rows are seeded with the limits of 18.1 (people 2, 3, 6, 15; purchases, custom roles, own domain flags) and **no price**: the operator types the amount on each invoice. Tell me if you want prices stored on the plan; I need the amounts and the currency. |
| 4 | Billing records (FR-B5). | `SubscriptionInvoice` and `SubscriptionPayment` are platform tables that never touch a farm's ledger (a test checks the journal is unchanged). **Append-only**, by trigger, like the audit log: a mistake is a credit note (an invoice row of kind `credit_note` pointing at the invoice) or a reversing payment row. The amount paid is added up from payment rows, never stored. |
| 5 | Operator tools in M8. | Services plus Django admin pages on the platform address (plans, subscriptions, invoices, payments, with buttons for extend trial, suspend, reactivate, cancel, record payment) and a platform audit table `PlatformAuditEvent` (append-only) written by every one of them. The real console screens stay in M9. |
| 6 | Farms that already exist (demo farm, tests). | Creating any `Farm` also creates its Trial subscription in the same transaction (30 days), so no farm can exist without one. A migration gives the existing farms a Trial from the day it runs. A farm with no subscription row is treated as read-only (fails closed). |
| 7 | The write guard (FR-B2, 18.4). | `require_writable(farm)` is the **first** line of every public service function that changes data (about 60). Because that is easy to forget, a build test reads `services.py` of every app and fails if a function that takes `actor` and writes has neither the guard nor an entry on a short written exemption list (sign-in, change my password, support access). A write already running finishes; the guard runs only at the start. Blocked answers say what to do ("This farm's subscription is suspended; the Owner can see Subscription."). |
| 8 | Sign-in per state. | Trial, Active, Past due: everyone. Suspended: Owner and Admin only (custom roles are refused after the right password). Cancelled: Owner only. Support grants and per-farm export (M10) are never gated. |
| 9 | Seats (FR-B1 counts people, never records). | Seats used = active memberships, Owner included, kept in a platform counter `FarmUsage.people` updated by `Membership.save` in the same transaction, so the platform never reads farm tables. `require_seat` runs when adding a person, when an invitation is used, when a deactivated person is reactivated, and when an invitation is created (waiting invitations reserve a seat). Moving to a smaller plan never removes anyone; the farm simply cannot add until it is under the limit. |
| 10 | Feature flags. | `has_feature` reads the plan's feature rows: `purchases`, `custom_roles`, `own_domain`, `export`, `two_step`. **Purchases on credit** off blocks creating (vendors, bills, vendor payments, credit notes, vendor opening balances) and hides "New bill" in the menu, but old purchase records stay readable (nothing is hidden or lost). `custom_roles` off blocks creating or editing roles; roles already in use keep working. `own_domain` is only a flag until M9. |
| 11 | Two-step sign-in (FR-U-11). | Still needs a package (`pyotp`: about 300 lines, pure Python, no other dependencies). I recommend a separate optional phase M8g **only if you say yes**, with a one-time QR set-up, ten backup codes, "required for the Owner" on Standard and Business and optional elsewhere. Without a yes it stays out and is recorded as not built. |
| 12 | After cancelling (D11). | M8 records `cancelled_at` and keeps all data; it deletes nothing. How long a cancelled farm stays readable and when permanent deletion on request may happen is for you to set; I will ask when per-farm export is built (M10). |
| 13 | "Export still works while suspended" (22.4). | Export itself is M10. M8 builds the rule (the write guard never applies to export) and a test that any route named `export` is allowed in every state; the full export test is added in M10. |

### 11.3 Tables (all platform tables; each with a farm column joins the explicit exemption list in `db_constraints.py`)

| Table | Notes |
|---|---|
| `Plan` | code, name, period days, grace days, max people, active; seeded Trial, Basic, Standard, Business. |
| `PlanFeature` | plan, feature key, value (on/off or "optional", "required_owner" for two-step). |
| `Subscription` | one per farm: plan, state, trial end, period start and end, cancel-at-period-end, cancelled at, state changed at. |
| `SubscriptionInvoice` | farm, number, period, amount, due date, kind (invoice or credit note), credit-for link. Append-only. |
| `SubscriptionPayment` | farm, invoice, amount, date, method, reference, kind (payment or reversal). Append-only. |
| `FarmUsage` | farm, people counter (active memberships), last activity. |
| `PlatformAuditEvent` | who (operator), what, farm, before, after, when. Append-only. |

### 11.4 The state table, made precise

| From | Event | To |
|---|---|---|
| Trial | operator records a payment on a chosen plan | Active |
| Trial | trial end passes with no plan | Suspended |
| Active | paid-until passes with no payment | Past due |
| Past due | payment recorded | Active |
| Past due | grace days pass | Suspended |
| Suspended | payment recorded | Active |
| Trial, Active, Past due, Suspended | Owner cancels (trial: at once; others: at the end of the paid period) | Cancelled |
| Cancelled | farm returns and pays | Active |
| any | operator suspends or reactivates by hand | Suspended / back to the computed state |

Every other pair is refused (a test lists them). Per state, the permissions are exactly the table of 18.2 (sign in, view/print/export, create/edit, approve/reverse, banner); the Owner banner for Past due names the pay-by date, Trial shows days left, Suspended and Cancelled say read-only. `Farm.status` is written only by the subscription service (one writer).

### 11.5 API and screens

`GET /api/subscription/` (Owner only, code `subscription.manage`): plan, state, days left, people used and allowed, features, this farm's invoices and payments (read from platform tables filtered by the request's farm, with a cross-farm test). `POST /api/subscription/cancel/` and `/keep/` (undo a pending cancel). `/api/auth/me/` gains a `subscription` block (state, banner text, pay-by or days-left) for every role; the front end shows the banner on every screen, a **Subscription** page for the Owner (plan, people, invoices, payments, cancel) and greys out what a state forbids.

### 11.6 Tests first (restricted login; isolation never skipped)

1. **State table row by row** (22.4): for each of the five states, sign in as Owner, Admin, custom role; view, print and CSV; create, edit pending, approve, reverse, add person: expected yes or no from the table, with a controllable clock.
2. **Transition table**: every allowed row, every refused pair, time-driven moves (trial end, paid-until, grace) with the clock, `evaluate_subscriptions` idempotent, `effective_state` correct without it.
3. **Guard coverage**: the build test that finds an unguarded writing service; the guard runs once at the start; a posting already running finishes after the state flips.
4. **Seats**: add, invite (waiting invitations reserve), accept, reactivate, Owner counted, downgrade keeps people, counter equals active memberships after every kind of change.
5. **Feature flags**: purchases and custom roles on and off per plan; old data still readable; menu flag.
6. **Billing**: invoices and payments append-only (raw SQL refused), credit note and reversal, paid amount derived, payment moves Past due or Suspended to Active and extends the period, the farm's journal is unchanged, every platform action in `PlatformAuditEvent`.
7. **Owner flow**: cancel in trial at once, cancel when paid at period end, undo, return and pay.
8. **Isolation**: the Subscription page and `me` show only the farm's own records; the exemption list is explicit; `check_rls` clean; the matrix and sweep gain the new routes.
9. **Front end**: banner per state and role, Subscription page, greyed actions.

### 11.7 Build order (each phase end to end, tests green, one confirmation from you at the end of each)

- **M8a:** plans, plan features, subscription, usage, platform audit tables; seeding; Trial created with every farm; state machine, `effective_state`, `evaluate_subscriptions`; transition tests row by row.
- **M8b:** `require_writable` in every writing service with the coverage test; sign-in rules; blocked answers; the state-by-action tests.
- **M8c:** `FarmUsage`, `require_seat`, real `has_feature`, gating of purchases and custom roles, menu flags; tests.
- **M8d:** billing records (append-only), operator services, Django admin pages, payment moves the state; tests.
- **M8e:** Subscription API and screen, banners, cancel and undo; tests.
- **M8f:** full backend run (in the background), `docs/M8_REPORT.md`, commit and push. **M8g** (two-step sign-in) only if you approve the package.

One commit and push at the end of each phase, as before.

### 11.8 Not in M8

Platform console screens, `provision_farm`, onboarding, branding, CSV import (M9); per-farm export itself, scheduler, backups, throttling (M10); payment gateway, e-mail reminders, own-domain handling beyond the flag; deleting any data.

## 12. M9 plan: onboarding, platform console, import, branding, go-live (SRS 19; FR-O1 to O3, FR-BR1 to BR4, FR-PL1, FR-L1; M9 acceptance: "Template equals seeded data; a new farm reaches Balanced; two farms look different")

Status: **plan only, awaiting your approval. No M9 code exists.** M8 is finishing in parallel (its final full run is in progress; its report and the single M8a to M8f commit follow when it is green). The one open M8 question is still two-step sign-in (item 12 below).

### 12.1 Where we are today

There is a starter template (`apps/farms/starter.py`) that fills the current farm, and `FarmProfile` (address, phone). Farms are created only by hand in tests and the dev database. Platform operators exist as `Person` rows with the platform flag, but have no sign-in screen: the platform address serves only health, Django admin and the support-token endpoint, and the M8 billing pages live in Django admin. A farm's name shows on sign-in and the tab; print headers show whatever each page was given; there is no logo, palette or currency label setting for the Owner; the client address for the sign-in lock is `REMOTE_ADDR` only.

### 12.2 Decisions I need from you (each has my recommendation)

| # | Question | Recommendation |
|---|---|---|
| 1 | Console technology. | Real console screens in the same React app, shown only when the page is opened on the platform address, over a separate API `/api/platform/...` that serves the operator only. Django admin stays as a back-stop for me and is not the product. FR-PL1 is enforced by a test: no console answer contains a farm record, amount, customer or partner name. |
| 2 | Operator sign-in. | `POST /api/platform/login/` (login name and password), host-only cookie on the platform address, CSRF, own lock table (five wrong tries in 15 minutes, same rule as farms), audited in the platform log. Two-step for operators is part of item 12 if you approve the package. |
| 3 | The Owner's first password at provisioning. | The operator types one or lets the system generate it; it is shown once on the "farm created" screen and never stored in clear. The Owner is **forced to choose a new password at first sign-in** (a `must_change_password` flag on the person, cleared by the change). Invitation link by e-mail stays out until e-mail exists (D12). |
| 4 | Address rules. | Subdomain only, one label: 3 to 40 letters, digits and hyphens, no leading or trailing hyphen, not on the reserved list (`www api admin platform app static mail support help billing console root`, and the platform host's own name), unique, lower-cased. The domain suffix is a setting (`FARM_DOMAIN_SUFFIX`, no default farm name anywhere). Own domain (Business plan only) is added by the operator after checking the plan feature; DNS and certificates are deployment (M10). |
| 5 | Logo. | Upload PNG or JPEG only, up to 200 KB, 40 to 1000 pixels each side, checked by file signature and decoded size without a new package (a small header reader), stored in the database (`FarmProfile.logo`), served from the farm's own address with `nosniff`, never SVG (script risk). If you would rather store files on disk or in object storage, say so; that changes M10 backups. |
| 6 | Palettes. | Six fixed palettes, each with a light and a dark variant. A test computes the contrast ratio of text on background, links and buttons (at least 4.5 to 1) for every pair and fails the build if a palette is below it. The Owner chooses one; no free colour pickers (FR-BR1). |
| 7 | What the Owner may edit. | New code `settings.branding` (already in the Owner-only list): farm display name, logo, palette, phone, address, currency label (up to 10 characters, label only, no conversion), time zone (a list of valid names). Changes are audited in the farm's log. |
| 8 | CSV import (FR-O3). | Customers, vendors, purchase items. Two steps: **check** (nothing saved; every row's problem listed) then **import** (all rows or none, in one transaction, through the existing master services, so every rule and audit line applies). Up to 2,000 rows and 1 MB; UTF-8; formula-injection characters stripped on the way in. An optional opening-balance column creates an ordinary pending opening-balance document, so the Owner still approves it. Names that already exist are reported, not duplicated. |
| 9 | Announcements (console list). | A platform table with text, audience (all farms, or one farm), start and end. Shown as a line under the subscription banner. Plain text only. |
| 10 | Platform health. | Console shows: last migration applied, count of farms by state, count of open support grants, and the last-backup line as "not set up yet" until M10 supplies it. Error counts need monitoring, which is M10; M9 shows the count of server errors recorded by a tiny counter in the platform log (one row per 5xx, no request body). |
| 11 | Client address behind a proxy. | New setting `TRUSTED_PROXY_COUNT` (default 0). With 0, `REMOTE_ADDR` only, as today. With N, the Nth address from the right of `X-Forwarded-For` is used; a test sends forged headers and shows they are ignored at 0 and cannot push the real address out at N. The sign-in lock and the support-request log both use it. |
| 12 | Two-step sign-in (still open from M8). | Needs one small package (`pyotp`). **Recommended: yes, as a separate optional phase M9g after M9f**, Owners first (required on Standard and Business plans, optional elsewhere), operators too. If you say no it stays out and is recorded as not built. |

### 12.3 Tables and code (new platform tables with a farm column join the explicit list in `db_constraints.py`)

| Item | Notes |
|---|---|
| `Person.must_change_password` | Added by migration; sign-in and every request answer "choose a new password" until cleared. |
| `PlatformSignInFailure` | Operator sign-in lock rows (no farm column). |
| `Announcement` | Text, audience (all or one farm), starts, ends, created by. Append-only edits are not needed; an announcement is ended, not edited. |
| `FarmProfile` (farm table) | Gains `display_name`, `logo` (bytes), `logo_type`, `palette`, `currency_label` stays on `Farm`. RLS already applies. |
| `ServerError` | Platform table: time and route name only, for the health count. |
| `apps/onboarding/` | `provision_farm()`, address rules, the golden template, CSV import, go-live checklist. |
| `apps/platform/` | Operator login, console API, health. |

### 12.4 Build order (each phase end to end, tests green, one commit and push, one confirmation from you per phase)

- **M9a provisioning:** reserved and valid addresses; `provision_farm()` in one transaction (farm, address, profile, trial, Owner with first password and the forced change, starter template, audit lines in the new farm's log and the platform log); `manage.py provision_farm`; the golden template file and the test that every farm (new and existing) equals it; roll-back test (any step failing leaves nothing behind).
- **M9b operator sign-in and console API:** login, lock, logout, session; farms list (name, address, plan, state, created, last activity, people count: nothing from farm tables), farm actions (create, extend trial, suspend, reactivate, cancel) through the M8 services, plans editor, billing (invoices, payments, credit notes, reversal, overdue list), support requests and grants, announcements, platform audit log, health. FR-PL1 test.
- **M9c console screens:** the screens above in React, behind the platform address only (a farm address serves none of them and the farm API refuses operators outside a support session).
- **M9d branding:** Owner's settings screen, logo upload, palettes with the contrast test, name and currency label on every amount and print header (invoice, receipt, statement, day summary, every report), tab title and sign-in page; no hard-coded farm name, logo or currency anywhere (a source scan test, FR-BR4); "two farms look different" test; words like "tenant" never on a farm screen (scan).
- **M9e go-live checklist and CSV import:** the four checklist items worked out from the farm's own data with links to fix each; "a new farm reaches Balanced" test from a provisioned farm using only the checklist steps; import check and import for customers, vendors and items.
- **M9f addresses, announcements, final gate:** `TRUSTED_PROXY_COUNT`; own-domain entry for plans that include it; announcements on farm screens; full backend run in the background, front-end gates, `docs/M9_REPORT.md`, push.
- **M9g (only if you approve the package):** two-step sign-in for Owners and operators.

### 12.5 Tests first

1. **Template equals seeded data (acceptance):** a golden description of the starter (chart of accounts with codes, Farm Cash, expense heads, units, egg categories, Feed Bags, Walk-in customer); the test runs against a newly provisioned farm and against every existing farm and fails on any difference. Adding starter data later therefore needs the golden file and a data migration (FR-L1).
2. **A new farm reaches Balanced (acceptance):** provision a farm, then use only the steps of the go-live checklist (bank, opening balances, partners, customers, vendors): the checklist turns green and the trial balance says Balanced.
3. **Two farms look different (acceptance):** two farms with different name, logo, palette and currency label; every print header, the sign-in page, the tab title and the amounts show their own and nothing of the other.
4. **Provisioning is all or nothing:** failure at each step (address taken, bad password, template error) leaves no farm, domain, user or audit row.
5. **Console never shows farm data (FR-PL1):** every console answer is scanned for farm record fields and names; operator cannot reach farm routes except inside a support session; farm users cannot reach console routes.
6. **Operator sign-in lock and platform audit:** the lock rule, forced password change, every console action in the platform log.
7. **Isolation:** every new farm route (settings, logo, checklist, import) is in the sweep and the matrix; `check_rls` clean; the logo of one farm is never served on another farm's address.
8. **Import:** header problems, bad rows, formula characters, size limit, duplicate names, all-or-nothing, opening balance creates a pending document only, every row audited.
9. **Proxy handling:** forged `X-Forwarded-For` at 0 and N.
10. **Front end:** console screens, settings screen, checklist, import, forced password change.

### 12.6 Not in M9

Backups, restore, per-farm export, throttling, monitoring, attack checklist, terms and privacy pages, load test, deployment guide (M10); payment gateway; e-mail of any kind; automatic scheduling of the daily state update (M10); permanent deletion of a farm's data (only on the Owner's written request, by hand, outside the product).
