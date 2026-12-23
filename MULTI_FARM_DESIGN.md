# One system, many farms: design proposal

**Status:** proposal for the owner to approve. Nothing in this document is built. No code, database, `CLAUDE.md` or live data has been changed.

**Where the facts come from.** `CLAUDE.md` says the full requirements are in `docs/SRS.md`, but that file is not in the repository and was never committed. This design uses `CLAUDE.md`, the code and the in-app requirements list (`frontend/src/modules/registry.ts`). No SRS section or test numbers are quoted. If you have the SRS, add it, so this proposal can be checked against it.

## The short version

- **Keeping farms apart.** One database. A `farm` column on every farm row, filtered in code and filtered again by PostgreSQL row-level security. Every farm request runs in one transaction that sets the farm. Section 2 explains why this beats a schema or a database per farm on your Vercel and Neon setup.
- **Each farm has its own address,** name, logo, document numbers and people. A farm can never see another farm, not even by guessing an id (the answer is always 404).
- **People.** A person can belong to more than one farm through a membership. Roles: Owner (today's Super Admin, the only approver), Admin, and optional custom roles. The permission matrix is in 6.3.
- **Subscriptions.** Plans limit people and optional modules, never records. A farm that stops paying becomes read-only. Nothing is deleted, and the farm can always export its own data.
- **Friends Poultry Farm becomes Farm #1** with every number and balance unchanged, proved by a before-and-after reconciliation (section 10).
- **Six phases, S1 first and alone** (section 13).
- **One thing is unsafe the day a second farm exists.** The Backups screen's "export" downloads the whole database (4.7). Closing it is the first job of S1.
- **Your decisions** are in section 15, each with a recommendation. S1 needs 1, 2, 8, 9 and 16.

## Contents

1. [What we want](#1-what-we-want)
2. [The big decision: how farms are kept apart](#2-the-big-decision-how-farms-are-kept-apart)
3. [What every farm gets, and what each farm chooses](#3-what-every-farm-gets-and-what-each-farm-chooses)
4. [Where the code assumes one farm today](#4-where-the-code-assumes-one-farm-today)
5. [Keeping farms apart](#5-keeping-farms-apart)
6. [Users and permissions](#6-users-and-permissions)
7. [Subscriptions](#7-subscriptions)
8. [How a farm feels: name, logo, address](#8-how-a-farm-feels-name-logo-address)
9. [Onboarding a new farm](#9-onboarding-a-new-farm)
10. [Moving Friends Poultry Farm to Farm #1](#10-moving-friends-poultry-farm-to-farm-1)
11. [Backups and exports](#11-backups-and-exports)
12. [The platform console](#12-the-platform-console)
13. [Phases](#13-phases)
14. [What changes in CLAUDE.md if you approve](#14-what-changes-in-claudemd-if-you-approve)
15. [Open decisions](#15-open-decisions)
16. [Risks](#16-risks)
- [Appendix A: every table and its scope](#appendix-a-every-table-and-its-scope)
- [Appendix B: permission codes](#appendix-b-permission-codes)

---

## 1. What we want

Today one deployment serves one business, Friends Poultry Farm. We want other farms to subscribe and use the same system. The promises:

1. **Each farm feels the system is only for them.** Their name, logo, address, people, document numbers and reports. Nothing of another farm ever shows: no "name already taken" message, no record count, no id that hints at other farms.
2. **The money rules do not change.** Every farm gets the same ledger, approvals and protections (section 3).
3. **Each farm runs its own people.** The farm's Owner adds users and chooses what each may do, inside the limits of the farm's plan.
4. **Farms pay a subscription.** A farm that stops paying keeps its data and can export it. It can no longer post new entries.
5. **One codebase, one deployment, one database.** The modular monolith in `CLAUDE.md` stays.

Not part of this proposal: inventory, WhatsApp/SMS and a customer portal (all "not needed" in `CLAUDE.md`), more languages (English only), several currencies inside one farm, mobile apps.

```mermaid
flowchart LR
    A["Farm A staff<br/>farm-a.example.com"] --> APP
    B["Farm B staff<br/>farm-b.example.com"] --> APP
    OP["Platform operator<br/>platform.example.com"] --> APP
    APP["One Django app<br/>finds the farm from the address"] --> DB[("One PostgreSQL database<br/>every farm row carries a farm id")]
```

The addresses are examples. Section 8 explains why each farm gets its own address.

---

## 2. The big decision: how farms are kept apart

Three ways to keep Farm A's data away from Farm B:

| | **A. Shared tables with a farm column** (recommended) | **B. One schema per farm** | **C. One database per farm** |
|---|---|---|---|
| How it works | Every farm table gets a `farm` column. Code filters by it, and PostgreSQL row-level security refuses other farms' rows even if the code forgets | Each farm gets its own set of tables inside the one database | Each farm gets its own database |
| New package | None | `django-tenants` (needs your approval, `CLAUDE.md`) | None, but a database router and one connection per farm |
| Migrations, triggers, `setup_db_roles` | Run once | Run once per farm | Run once per farm |
| `migrate.yml` and `backup.yml` as they are today | Keep working | Must loop over every farm | Must loop over every farm |
| Neon pooled link on Vercel | Works, with one rule (below) | Needs the same care for the per-request schema setting | One link per farm, many connections |
| Strength of separation | Good: two database layers plus tests (section 5) | Strong | Strongest |
| Restore one farm from a backup | New tooling (section 11) | Easier | Easiest |
| Cost with 50 farms | Same as one farm | 50 sets of tables to migrate | 50 databases to pay for and watch |

**Recommendation: A.** The deciding facts are in the live setup:

- One database, one `migrate.yml`, one `backup.yml` and one `farm_app` login (no UPDATE or DELETE on journal, audit and cash count rows) keep working. With B or C every one of them has to be rebuilt to loop over farms.
- No new package.
- Friends' journal holds roughly 700 entries after about seven weeks of use, so one set of tables is plenty for many small farms.
- Every row will carry its farm, so a big farm can be moved to its own database later without changing its data.

Choose C for a single farm only if a customer demands physical separation in a contract.

### The one real risk with A

Row-level security needs the database to know which farm this request is for. We pass it as a setting that lives only inside the current transaction: `set_config('app.farm_id', '<id>', true)`. Two facts in today's setup make this easy to get wrong:

- The Vercel settings are written for Neon's **pooled** link (`config/settings/vercel.py` turns server-side cursors off for it). A pool can give each statement a different connection, so a setting made for the whole connection (`SET`) can land on someone else's request. Only a setting made inside a transaction is safe.
- `ATOMIC_REQUESTS` is `False` (`config/settings/base.py`), so a plain read runs in autocommit, with no transaction around it. A setting made before such a read is already gone.

**How it is handled.** Every farm request runs inside one transaction. A small middleware opens `transaction.atomic()` and its first statement sets `app.farm_id`. Only the health check and the platform console have no farm. **Sign-in on a farm's address is a farm request too:** the farm comes from the address and is set before the username is looked up (`Membership`) and before the logo is read (`FarmProfile`). Looking up the address itself (`FarmDomain`) uses a platform table, so it works before any farm is set.

**It fails closed.** Each policy compares `farm_id` with `NULLIF(current_setting('app.farm_id', true), '')::bigint`. With no setting that is NULL, and a comparison with NULL matches no rows. A forgotten setting gives an empty page, never another farm's data. A test proves it (section 5.6).

**Cost.** One BEGIN, one `set_config` and one COMMIT per request: a few milliseconds. The isolation level stays READ COMMITTED, as today.

**What this changes.** One transaction per request is the same as turning `ATOMIC_REQUESTS` on for farm requests.

- The `transaction.atomic()` blocks inside posting become savepoints.
- The row locks of rule 6 are held until the response is finished, a little longer than today.
- A view that catches a database error outside its own `atomic()` block leaves the whole request's transaction broken. Such code must wrap the risky statement in its own `atomic()`.

The gate for S1, every existing test passing, is what finds the places that need this.

---

## 3. What every farm gets, and what each farm chooses

### 3.1 The system a farm gets

Every farm gets the whole system as it is today. The in-app checklist (`frontend/src/modules/registry.ts`) has the detail.

| Area | What it does | Document types (number prefix) |
|---|---|---|
| Sales | Invoices (Boxes, Trays, Eggs at a Box rate; Feed Bags), customers, credit-limit highlight, returns | INV, OB (customer opening balance), RET |
| Customer money | Payments settled oldest first (FIFO), refunds, customer credit | PAY, RFD |
| Purchases on credit | Vendors, purchase items, bills, vendor payments, credit notes | BILL, VPAY, VOB, VCN |
| Cash and bank | Farm Cash, banks, transfers, cash counts, adjustments | COB, TRF, ADJ |
| Expenses | Business expenses, reimbursements, money in | EXP, RMB, MIN |
| Partners | Shares, custody, payable, profit allocation, withdrawals | PRF, WDR |
| Approvals | Every entry waits for the Owner; approving posts it to the ledger | all of the above |
| Ledger | Chart of accounts, journal, trial balance (read-only) | JE (journal entry) |
| Reports | Dashboard, day summary, statements, month-end carry-over, money check | none |
| Audit | Who did what, with before and after. Append-only | none |

### 3.2 Rules that are the same for every farm

The 20 money rules in `CLAUDE.md` apply to every farm, unchanged. **No setting may weaken them.** There is no switch to skip approval, let Farm Cash go negative, edit a posted entry or change the unit chain.

Where more than one farm makes a difference:

- **Rule 5, approval.** Each farm has one Owner who approves, rejects, cancels and reverses. The Owner's own entries are created and approved in one step.
- **Rule 15, numbers.** `TYPE-YYYYMMDD-NNN`, gap-free. The daily counter is kept per farm, so every farm's first invoice of a day is `INV-…-001`.
- **Rule 16, partners see all data.** Inside one farm. Nobody sees across farms.
- **Rule 6, locking order.** Unchanged. The farm is fixed for the whole request before any lock is taken.

### 3.3 What becomes a farm choice

The choices Friends Poultry Farm made become either a farm setting or a **starter template** that every new farm is copied from.

| Item | Today | In the platform |
|---|---|---|
| Farm name, address, phone | One `FarmSettings` row | One profile per farm |
| Logo and colours | Friends' logo built into the front end | Per farm, with a neutral default |
| Time zone | One `TIME_ZONE` for the whole deployment | Per farm (decision 8) |
| Currency label | None in `lib/money.ts`; the dashboard has a hard-coded "Rs" badge | One label per farm |
| Chart of accounts (1010 Farm Cash … 5800 Purchase Discounts) | Built up by nine data migrations in `ledger` | One starter chart, copied to each farm. A farm can add accounts but cannot renumber the core ones, because rules refer to them (1300 custody, 2200 payable, 3100 drawings) |
| Farm Cash account | Created by `cash/0002_farm_cash` | Created for each farm |
| Expense heads (Feed, Medicine & Vaccines, Labour & Salaries, …) | Created by `expenses/0002_default_heads` | Starter template. A farm can add heads |
| Units (Box, Tray, Loose Eggs; 1 Box = 12 Trays, 1 Tray = 30 Eggs) | Created by the masters migrations; users cannot change them | Starter template, copied per farm. Not editable in version 1, as today |
| Egg categories (L1, L4, Starter, Dirty, Broken) and Feed Bags | Created by the masters migrations | Starter template. A farm can add and deactivate items |
| Walk-in customer | Exactly one | One per farm, created with the farm |
| Document counters | One per type and day | One per farm, type and day |

**Why a template.** The starter data, and the later changes to it, live today in 17 data migrations across 7 apps (`ledger`, `masters`, `cash`, `expenses`, `partners`, `returns`, `sales`). A new farm must not replay that history. It is collected once into a single template file, and a test checks that the template equals what Friends has now (same account codes, same units, same items).

**Changing the starter data later.** The chart has already grown by migration several times (`ledger` 0008, 0012, 0013, 0015 and 0016). With many farms, the template is the one source, and **every change to the starter data does two things:** it updates the template, and it ships a data migration that applies the change to every existing farm (adds the missing account, item or head). The template test runs against every farm, not only a new one.

---

## 4. Where the code assumes one farm today

This is the checklist of single-farm assumptions found in the code. Each one must change before a second farm exists.

### 4.1 Values that are unique across the whole system today

| What | Where | Becomes |
|---|---|---|
| Document `number` (INV, PAY, RFD, RET, OB, COB, TRF, ADJ, EXP, RMB, MIN, PRF, WDR, BILL, VPAY, VOB, VCN) | `approvals/models.py`, `FinancialDocument.number` | unique per farm: (farm, number) |
| Journal entry `number` | `ledger/models.py`, `JournalEntry.number` | (farm, number) |
| Cash count `number` | `cash/models.py`, `CashCount.number` | (farm, number) |
| Account `code` | `ledger/models.py`, `Account.code` | (farm, code) |
| Names of units, item categories and items | `masters/models.py` | (farm, name) |
| Name of a financial account | `cash/models.py`, `FinancialAccount.name` | (farm, name) |
| Name of an expense head | `expenses/models.py`, `ExpenseHead.name` | (farm, name) |
| Name of a partner | `partners/models.py`, `Partner.name` | (farm, name) |
| Names of vendors and purchase items | `purchases/models.py` | (farm, name) |
| Document counter `DocumentSequence(doc_type, day)` | `core/models.py` | (farm, doc_type, day) |
| Idempotency key `(user, key)` | `audit/models.py` | (farm, user, key) |
| `User.username`, unique across the whole system by Django's default | `accounts/models.py` | the name people type is unique inside one farm only (section 6.2). This is done in S2. Until then it stays unique across the system |
| `Partner.user`, one login per partner | `partners/models.py` | one membership per partner |

### 4.2 "Exactly one" rules that become "one per farm"

| Rule today | Where | Becomes |
|---|---|---|
| Exactly one Super Admin | partial unique index `accounts_user_single_super_admin` | one Owner per farm: a partial unique index on the membership (farm, role = Owner) |
| One farm-settings row | check `masters_farmsettings_single_row` (`id = 1`) | one profile row per farm |
| One Farm Cash account | `cash_single_farm_cash` | one per farm |
| One Walk-in customer | `masters_customer_single_walk_in` | one per farm |
| One month-end leftover row per item, and one for feed | `masters_leftover_one_row_per_item`, `masters_leftover_one_feed_row` | add the farm to both |

### 4.3 Which rows need a farm, which belong to the platform

- **Every table with a farm's business data** gets a non-null `farm` column: documents, their lines, customers, vendors, partners, accounts, journal, cash, leftover stock, `AuditEvent`, `IdempotencyKey`. Appendix A lists them all.
- **Line tables carry their own `farm` column**, copied from the parent. This keeps every database policy a plain `farm_id = …` with no joins.
- **`BackupRecord`** (one row per whole-database backup, `core/models.py`) belongs to the platform, not to a farm.
- Django's own tables (sessions, content types) stay shared.

### 4.4 Journal lines must stay inside one farm

A journal line points at an account and, depending on the account, at a customer, vendor, partner or financial account (`ledger/models.py`). A line must never point at another farm's row, even through a bug.

A CHECK constraint cannot look at another table, and a trigger on every line is slower and more code. **Recommendation: composite foreign keys.** Each referenced table gets `UNIQUE (farm_id, id)`, and the line gets `FOREIGN KEY (farm_id, customer_id) REFERENCES masters_customer (farm_id, id)`, and the same for account, vendor, partner, financial account and entry.

- PostgreSQL skips a composite key when any column is NULL, which fits the optional columns (most lines have no customer).
- Django cannot model composite foreign keys, so the normal single-column keys stay in the models and the composite ones are extra database constraints. They go in `apps/core/db_constraints.py`, the one place for raw SQL, the same way the append-only triggers are added today.
- Do this for every link that carries money: journal lines, documents to customer, vendor and financial account, allocations and lines to their parents. Every other link is covered by a test that walks every foreign key between farm tables, and by a nightly query that counts mismatches (expected: 0).

### 4.5 Time zone

`TIME_ZONE` is one setting for the whole deployment (`config/settings/base.py`), and document numbers take their date from `timezone.localdate()` (`core/numbering.py`). The nightly workflows set `TIME_ZONE: Asia/Karachi`.

- **Option 1:** every farm shares one time zone. Nothing changes, but a farm in another zone gets the wrong "today".
- **Option 2 (recommended):** each farm has its own time zone. The middleware activates it for the request, so `timezone.localdate()` and the numbering code keep working unchanged. Background jobs activate it per farm.

Option 2 is cheap now and hard to add after farms have numbered documents (decision 8).

### 4.6 The farm name and logo are written into screens and files

These must read the farm's own profile instead:

- `frontend/index.html` (page title)
- `frontend/src/components/Icon.tsx` (the logo image and its alt text)
- `frontend/src/layout/AppLayout.tsx` (home link label)
- `frontend/src/pages/LoginPage.tsx` (the heading above the sign-in form)
- `frontend/src/print/PrintPages.tsx` and `frontend/src/reports/ReportHeading.tsx` (fallback name)
- `FarmSettings.farm_name` default, and the same default in `masters/migrations/0001_initial.py`
- `Dockerfile`, `docker-compose.yml`, `docs/DEPLOYMENT.md` (titles and comments)
- tests that use the name as fixture data

The sign-in page is shown before anyone is signed in. It is a farm request (section 2): the farm comes from the address, so the page reads only that farm's profile and shows only that farm's name and logo.

### 4.7 Tools that see every farm

Found while reading the code. **These must be closed before a second farm exists.**

- **Backups screen.** `apps/core/api/views.py` lets the Super Admin list, download, run and **export** backups. `BackupExportView` calls `export_data()` in `core/backups.py`, which runs Django `dumpdata` on the whole database and leaves out only Django's own bookkeeping tables. With many farms, one Owner pressing "Download" would get every farm's data, including every user's password hash.
- **`restore_db` and `backup_db`** work on the whole database.
- **The nightly backup** (`.github/workflows/backup.yml`) dumps the whole database. That is right for disaster recovery, and stays platform-only.
- **Django admin** at `/admin/` (`config/urls.py`) lists rows of every farm.

All of these become platform-operator only. Farms get a per-farm export instead (section 11). The System page in the front end (`/system`, Super Admin only today) is split in two: the farm's own part (backup status, export) and the platform's part.

---

## 5. Keeping farms apart

Three layers, so one mistake cannot show another farm's data. Layer 1 is code, layers 2 and 3 are the database.

### 5.1 Finding the farm for each request

```mermaid
sequenceDiagram
    participant U as Farm A user
    participant M as Farm middleware
    participant DB as PostgreSQL
    U->>M: GET farm-a.example.com/api/sales/invoices/
    M->>M: address gives Farm A
    M->>M: person has an active membership in Farm A, session belongs to Farm A
    M->>M: subscription state allows this request
    M->>DB: BEGIN
    M->>DB: set_config app.farm_id = Farm A, for this transaction only
    M->>DB: SELECT from sales invoices, code filters by farm
    DB-->>M: row-level security also filters, so only Farm A rows
    M->>DB: COMMIT
    M-->>U: 200 with Farm A data only
```

Rules:

1. The address says which farm (a `FarmDomain` table). An unknown address gets the same plain "not found" page as any other bad address.
2. The signed-in person needs an active membership in that farm. The farm id is also stored in the session and checked on every request.
3. The subscription state is checked (section 7.2). A read-only farm accepts reads and refuses writes.
4. The middleware opens the transaction, sets `app.farm_id`, activates the farm's time zone and stores the farm in a context variable for the scoped manager.
5. **The farm is never taken from the request body, a header or a parameter the browser sends.**
6. Cookies are host-only. A path-based address such as `/farm-a/` would share one cookie between all farms, so it is not recommended.
7. `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` need wildcard entries for the farm domain. `config/settings/vercel.py` builds both lists from Vercel's own host names today.

Wildcard addresses on Vercel need a domain you own and DNS set up for it. Check the current plan limits before relying on this (decision 2).

### 5.2 Layer 1: in code

- An abstract base class `FarmOwned` adds the `farm` column and the farm-first indexes.
- The default manager (`objects`) returns only the current farm's rows. With **no** current farm it **raises an error** instead of returning everything.
- A second manager, `all_farms`, is unfiltered. Only platform code, farm creation and the Friends migration may use it. A test fails if any other module does.
- `services.py` stays the only place that changes state. It takes the farm from the context. Passing another farm's object into a service (Farm B's customer on a Farm A invoice) is refused.
- `apps/ledger`, the only writer of journal rows, checks that every account, customer, vendor, partner and financial account on a line belongs to the entry's farm, before the database check does.
- Selectors and reports read through the default manager. No farm screen has a total across farms.

### 5.3 Layer 2: row-level security in PostgreSQL

- Every farm table gets `ENABLE ROW LEVEL SECURITY` and one policy, `USING` and `WITH CHECK`: `farm_id = (SELECT NULLIF(current_setting('app.farm_id', true), '')::bigint)`. The `(SELECT …)` form makes PostgreSQL read the setting once per query, not once per row.
- **Precondition for S1, checked on live before any policy is written:** `farm_app` must not own the tables, and must not be a superuser or have `BYPASSRLS`. Check `rolsuper` and `rolbypassrls` for `farm_app` in `pg_roles`, and `tableowner` in `pg_tables`. `docs/DEPLOYMENT.md` says the owner login owns the tables and `farm_app` is only the app's login, but the comment on `append_only()` in `apps/core/db_constraints.py` says the app user owns the tables (true on a developer PC). If one role turns out to be both owner and app login, the plan needs `FORCE ROW LEVEL SECURITY`, and the owner tasks must set the farm too. This is checked, not assumed.
- If that holds, the owner login (migrations, `backup_db`, `setup_db_roles`) is not filtered by the policies, as today.
- **One-off correction scripts run as the owner today, so they see every farm.** From the first phase they use a helper that sets the farm and refuses to run without one.
- **Tests and local development run as the table owner**, so row-level security does not apply to that login. Layer 1 is what protects you on a developer PC. The isolation tests reuse the existing `as_app_login` fixture (`apps/approvals/tests/test_as_app_login.py`), which switches to a throwaway role with `farm_app`'s rights. It needs `PG_SUPERUSER_PASSWORD` and **skips without it**, so for this work a skipped isolation test counts as a failed acceptance test.
- The policies live in `apps/core/db_constraints.py` and are applied by a migration. After every migrate, `setup_db_roles` checks that **every table with a `farm_id` column has row-level security on and a policy**, and fails if not. A new table cannot slip through unprotected.
- The balanced-journal triggers (`ledger_journalentry_balanced`, `ledger_journalline_balanced`) fire at COMMIT inside the same transaction, so they still see the farm setting. A test proves it.
- The append-only triggers and the revoked UPDATE and DELETE rights stay exactly as they are.
- Indexes start with `farm_id`, for example (farm, doc_date) and (farm, account, entry date), because every query is for one farm.

### 5.4 Layer 3: links between rows stay inside a farm

Composite foreign keys, section 4.4.

### 5.5 Leaks that are easy to miss

| Leak | Why it matters | What we do |
|---|---|---|
| "Username already taken" | tells a farm that someone elsewhere uses the name | usernames are unique inside a farm only (section 6.2). Invitation and sign-up messages never say whether a name or e-mail exists elsewhere |
| A record of another farm answered with 403 | "forbidden" confirms it exists | always **404**, with the same body as a record that does not exist |
| Sequential ids in URLs and the API, like `/api/sales/invoices/227/` | an id of 227 in a farm with 40 invoices shows how much all farms have entered | 404 protects the content. The count leak is cosmetic. Decision 9 (opaque ids) |
| Django admin at `/admin/` | lists every farm | platform address only, not routed on farm addresses |
| Whole-database backup, export and restore | see 4.7 | platform operator only |
| Cookies | one sign-in working on every farm | one address per farm, host-only cookies, farm id in the session |
| Caches, uploaded files, exports, e-mail | a key or path without the farm mixes farms | every key and path starts with the farm id. E-mails are sent in the farm's name |
| Background jobs and management commands | run with no farm and read everything | refuse to start without a farm. A loop over farms sets each one in turn |
| Logs and error reports | contain names and amounts | log the farm id only, never names or amounts |
| Idempotency key reused in two farms | one farm's saved answer replayed to the other | the key is unique per farm |
| Sign-in error messages | reveal which farms or people exist | one message whether the farm, the person or the password is wrong |
| Platform numbers | the platform reads farm tables to count | it does not: counters (seats, entries per month) are written by each farm's own transactions |

### 5.6 Tests (phase one writes these first)

`CLAUDE.md` asks for tests first on ledger and posting code. For isolation they come first in the first phase too.

1. **Endpoint sweep.** A user of Farm B calls every route (list, detail, create, edit, approve, reverse, print) with Farm A's ids and gets **404** or an empty list. The sweep reads the URL configuration, so a new endpoint is covered automatically.
2. **Lists.** Two farms with different data in every module. No list, report, dashboard figure or statement of one farm contains the other's rows.
3. **Fail closed.** With no farm set, the scoped manager raises, and raw SQL as `farm_app` returns zero rows.
4. **Autocommit read.** A read outside the farm transaction returns zero rows. This is the Neon pooled-link risk from section 2.
5. **Row-level security.** Raw SQL as `farm_app` with Farm A set cannot read, change or insert Farm B's rows.
6. **Journal links.** A line pointing at another farm's customer, vendor, partner, account or financial account is refused by the database.
7. **Numbers.** Two farms both get `INV-…-001` on the same day. Two threads in one farm stay gap-free.
8. **Idempotency.** The same key in two farms does not collide or replay.
9. **Balanced entries under row-level security.** An unbalanced entry is still refused at COMMIT.
10. **Catalogue.** Every table with a `farm_id` column has row-level security on and a policy.
11. **Whole-database tools.** Backup list, download, run and export, and `/admin/`, answer an Owner with 404 or 403.
12. **Export.** A farm's export holds only its rows, and its trial balance balances.
13. **Ledger properties.** The existing Hypothesis ledger tests run for two farms at once. Each farm's trial balance balances, and no line crosses farms.
14. **Friends migration.** Before and after totals are identical (section 10).

---

## 6. Users and permissions

### 6.1 Who is who

| Who | What they are | What they can do |
|---|---|---|
| **Platform operator** | You and your staff. **Not a farm user.** Signs in on the platform address only | Sees the list of farms, plans, billing and health. Sees no farm records unless the Owner allows it for a limited time (6.6) |
| **Farm Owner** | Today's Super Admin. One per farm | Everything in the farm. The only one who approves, rejects, cancels or reverses (rule 5). Adds users, sets roles, manages the subscription, exports data |
| **Farm Admin** | Today's Admin | Sees all of the farm's data (rule 16). Creates and edits pending entries and the lists (customers, items, …). Cannot approve, reverse, allocate profit or manage users |
| **Custom role** (optional, by plan) | A role the Owner makes, such as "Data entry" or "Viewer" | Any mix of view and create permissions per module. Never approve, reverse, users or subscription |

### 6.2 People, farms and sign-in

- A **person** is one login identity: a password, an optional e-mail, an optional 2-step code.
- A **membership** puts a person in a farm: person, farm, role, and the **farm username** they type. The farm username is unique inside that farm only, so "username taken" never reveals another farm.
- One person can have memberships in two farms (a vet, an accountant). The password belongs to the person, so it is the same in both farms, and the roles can differ. **A farm's Owner therefore manages the membership, never the person** (see "Who may change what about a person" below).
- People sign in on the farm's own address with farm username and password. The error message is the same whether the name or the password is wrong.
- Behind the scenes Django keeps an internal login name that nobody sees. `User.username` stops being something people type. Friends' existing users keep their usernames as farm usernames in Farm #1.
- The **farm switcher** shows only when a person has more than one farm. It is a list of links to the farms' own addresses. Each farm has its own session (section 5.1). Row-level security hides a person's memberships in other farms, so the switcher reads a narrow platform table, `PersonFarm` (two ids, person and farm, nothing else). The service that adds or removes a membership keeps it in step.
- A platform operator is a person with a platform flag and no membership.
- `User.role` and the single-Super-Admin index move to the membership (4.2).

Who may change what about a person. This closes a hole: the password belongs to the person, who may be in two farms.

- The Owner of a farm manages the **membership**: the role, deactivating it, signing the person out of **this** farm.
- The Owner may **set or reset a password only for a person who belongs to no other farm.** Otherwise Farm A's Owner could change a vet's access to Farm B. A person in several farms resets their own password (by e-mail once it exists, until then the operator does it after checking identity).
- **A person joins a second farm only by accepting an invitation themselves.** The Owner makes a one-time invitation code for a role (valid for 7 days). The person signs in as themselves and enters the code on a "Join a farm" page. Someone new opens the code on the farm's address and chooses a username and password. The Owner can never attach an existing person by typing a name or e-mail, which would also reveal who exists elsewhere.

Security around sign-in:

- The four Django password validators stay (`AUTH_PASSWORD_VALIDATORS`).
- New: a short lock after repeated failures, counted per farm username and per address. The Owner can sign a person out of this farm.
- **Two-step sign-in** (a code from an authenticator app) is recommended for the Owner. It needs a package, so it needs your approval (decision 7).
- Password reset by e-mail, invitation links and billing reminders need an e-mail sender, which is a service and probably a package (decision 12). Version 1 can run without it: the Owner creates a new person and hands over a first password, as the Super Admin does today.

### 6.3 Permission matrix

**Admin** means Admin and Owner can. **Owner** means only the Owner. A dash means it does not apply.

Money documents. All of them are created Pending Approval (rule 5):

| Module | View | Create | Edit while pending | Approve | Reject, cancel, reverse |
|---|---|---|---|---|---|
| Sales invoices | Admin | Admin | Admin | Owner | Owner |
| Customer payments and refunds | Admin | Admin | Admin | Owner | Owner |
| Sales returns | Admin | Admin | Admin | Owner | Owner |
| Purchase bills, vendor payments, credit notes, vendor opening balances | Admin | Admin | Admin | Owner | Owner |
| Cash and bank: opening balances, transfers, adjustments | Admin | Admin | Admin | Owner | Owner |
| Expenses, reimbursements, money in | Admin | Admin | Admin | Owner | Owner |
| Partners: withdrawals | Admin | Admin | Admin | Owner | Owner |
| Partners: profit allocation (rule 17, moves no cash) | Admin | Owner | – | Owner, in the same step | Owner |

The one exception in rule 19 stays: removing a payment line while editing a pending invoice cancels that pending payment.

Lists, settings and the rest. No approval; every change is audited and nothing is deleted:

| Area | View | Add or change | Notes |
|---|---|---|---|
| Customers, vendors, purchase items, items and categories, expense heads, financial accounts, partners | Admin | Admin | Deactivate, never delete |
| Farm details: name, address, phone | Admin | Admin | As today |
| Logo, colours, time zone, currency label | Admin | Owner | New |
| Users and roles: add a person, change a role, deactivate a membership, reset a password (only for a person with no other farm, section 6.2) | Admin | Owner | Only the Super Admin can change users today. Admins can see the list |
| Month-end leftover stock (the carry-over report's typed counts and feed value) | Admin | Owner | Super Admin only today |
| Reports, day summary, statements, ledger, audit log | Admin | – | Read-only |
| Subscription: plan, invoices, cancel | Owner | Owner | New |
| Export this farm's data | Owner | – | New. Can be granted to a custom role |
| Whole-database backup, export, restore | nobody in a farm | – | Platform operator only (4.7) |

**Custom roles.** A custom role is a list of permission codes (Appendix B). It can hold any cell marked Admin, module by module: a "Data entry" role can create invoices and payments and see nothing else. It can **never** hold a cell marked Owner. Rule 16 (everyone sees all data) holds for the Owner and the Admin. A custom role may see less.

### 6.4 Rules that never move, for any role

- Only the Owner approves, rejects, cancels or reverses. The service checks this again when it posts, whatever the screen allowed.
- Exactly one Owner per farm. Ownership moves only when the Owner names another member, confirms with their password, and the change is audited. If an Owner is lost, the operator checks identity outside the system (papers, a phone call) and the transfer is written in both the platform log and the farm's log.
- Removing a person from a farm deactivates their membership there. It never deletes their history, and it never touches their identity or their other farms. The audit log and documents keep their name.
- Every role change, lock-out and user change goes in the farm's audit log.

### 6.5 How permissions are checked

- A permission class `HasPermission("sales.create")` replaces `IsStaffUser` and `IsSuperAdmin` (`accounts/api/permissions.py`). The two old classes become shortcuts for the built-in roles, so existing views change a little. Views still hold no business logic.
- Services check the sensitive ones again: approve, reverse, user changes, subscription changes.
- The menu hides what a person cannot use (`frontend/src/layout/nav.ts` already hides Super Admin pages from Admins). That is for comfort. The server is the guard.
- A matrix test runs every role against every route and compares the result with the tables above.

### 6.6 Support access by the platform operator

1. The Owner presses "Allow support" for a set time (default 24 hours, read-only).
2. The operator opens the farm. A "Support session" banner is on every screen.
3. Every request the operator makes is written to **that farm's own audit log**, with the operator's name, so the Owner can see exactly what was looked at.
4. The operator cannot post anything. A fix the operator suggests is entered as a normal pending entry, and the Owner approves it.
5. The grant ends by itself. The Owner can end it earlier.

Without a grant the operator sees counts and plan information only (section 12).

---

## 7. Subscriptions

### 7.1 Plans and limits

Plans are rows in a table, not code, so changing a limit needs no deployment. Limits count **people and optional features, never records.** A farm is never stopped from recording a sale because of volume.

Every number below is a placeholder for you to set.

| | Trial | Basic | Standard | Business |
|---|---|---|---|---|
| Length and price | 30 days, free | you set | you set | you set |
| People (Owner and others) | 2 | 3 | 6 | 15 |
| Sales, payments, cash and bank, expenses, partners, reports | yes | yes | yes | yes |
| Sales returns | yes | yes | yes | yes |
| Purchases on credit (vendors, bills, vendor payments) | yes | no | yes | yes |
| Custom roles | no | no | no | yes |
| 2-step sign-in | optional | optional | required for the Owner | required for the Owner |
| Own farm address (`yourfarm.example.com`) | yes | yes | yes | yes |
| Own domain (`books.yourfarm.com`) | no | no | no | yes |
| Export of the farm's data | yes | yes | yes | yes |

### 7.2 States

```mermaid
stateDiagram-v2
    [*] --> Trial
    Trial --> Active: plan chosen and first invoice paid
    Trial --> Suspended: trial ended with no plan
    Active --> PastDue: invoice not paid by its due date
    PastDue --> Active: paid
    PastDue --> Suspended: grace period over
    Suspended --> Active: paid
    Active --> Cancelled: Owner cancels
    PastDue --> Cancelled: Owner cancels
    Suspended --> Cancelled: Owner cancels or very long unpaid
    Cancelled --> Active: farm comes back and pays
```

| State | Who can sign in | View, print, export | Create and edit entries | Approve and reverse | Banner |
|---|---|---|---|---|---|
| Trial | everyone | yes | yes | yes | days left |
| Active | everyone | yes | yes | yes | none |
| Past due | everyone | yes | yes | yes | Owner: "Payment overdue, pay by (date)" |
| Suspended | Owner and Admins | yes | no | no | "Read-only until payment is received" |
| Cancelled | Owner | yes | no | no | "Cancelled. Export your data or come back" |

- **Nothing is lost when a farm is suspended.** Pending entries wait. Approving posts to the ledger, so it stops too.
- **The guard runs at the start of a write, never in the middle.** A posting already running finishes.
- **Past due keeps full access for a grace period** (suggested 14 days, decision 10), so a late payment does not stop a farm in the middle of the month.
- **Export works in every state.**

### 7.3 Billing records

- `SubscriptionInvoice` is the platform's bill to a farm. `SubscriptionPayment` is what the farm paid. The names are chosen so they cannot be confused with the sales `Invoice` and the customer `Payment`. These tables belong to the platform and never touch a farm's ledger.
- The Owner sees the plan, the people count, the invoices and the payments on a Subscription page.
- Invoices are never edited. A mistake is fixed with a credit note, the same idea as rule 4.
- **How the money is collected is an open decision (10).** First version: the operator marks an invoice paid after a bank transfer or a mobile-wallet payment. Later: a payment gateway. No provider is chosen here. Check which ones accept businesses in your country.
- Tax on the platform's own fees depends on how you are registered. That is for your accountant and does not touch the farms' books (rule 14, no sales tax, is about farm sales).

### 7.4 Cancelling, and keeping the data

- The Owner can cancel at any time. It takes effect at the end of the paid period (at once during the trial).
- **Data is not deleted automatically**, in line with "posted records are never deleted". A cancelled farm stays read-only and can export or come back.
- Permanent deletion happens only if the Owner asks in writing, after a waiting period (decision 11). The operator does it, and it is recorded on the platform side.

### 7.5 Where limits are checked

`services.py` is the only place that changes state, so each limit has exactly one guard:

- `require_writable(farm)` at the start of every posting service. It stops writes when the farm is suspended or cancelled.
- `require_seat(farm)` when adding or reactivating a person.
- `has_feature(farm, "purchases")` in the module's routes and in the menu.
- Counters (people, entries per month) are kept by the farm's own transactions, so the platform never reads farm tables to count.

---

## 8. How a farm feels: name, logo, address

The goal is that a farm's people never think of the system as shared.

**Its own address.** `yourfarm.example.com`. The sign-in page on that address shows only that farm's logo and name. The top plan can use the farm's own domain.

**What comes from the farm's own profile:**

| Where it shows | Comes from |
|---|---|
| Browser tab title, sign-in page, the brand in the top-left corner | Farm name and logo |
| Invoice, receipt, statement, day summary and report print headers | Name, address, phone, logo |
| Colours | One of a few tested palettes (light and dark both checked for contrast). Free colour pickers are left out because they break contrast |
| "Today" and every date | The farm's time zone |
| Amount label | The farm's currency label (one per farm, no conversion) |
| Document numbers | The farm's own counters |
| E-mails, if used | Sent in the farm's name |

**What a farm never sees:** other farms; platform words such as "tenant" or "multi-farm" (screens say "your farm"); the platform console; whole-database tools; counts of farms or users; plan details of other farms. The platform's own name stays off the farm's screens unless you decide otherwise (decision 17).

---

## 9. Onboarding a new farm

Version 1 is **invitation-only**: the operator creates the farm and its Owner, and hands over the sign-in. Self-service sign-up with an e-mail check comes later (decision 14).

```mermaid
flowchart TD
    S["Operator creates the farm, or the farm signs up"] --> P["Provision the farm in ONE transaction"]
    P --> P1["Farm, address, profile, trial subscription"]
    P --> P2["Owner membership with farm username"]
    P --> P3["Starter template: accounts, Farm Cash, expense heads, units, egg categories, Feed Bags, walk-in customer"]
    P1 --> G["Go-live checklist in the app"]
    P2 --> G
    P3 --> G
    G --> G1["1 Cash and bank opening balances"]
    G1 --> G2["2 Partners, shares, custody"]
    G2 --> G3["3 Customers and vendors with opening balances"]
    G3 --> G4["4 Trial balance says Balanced"]
```

**Provisioning** is one service, `provision_farm()`. If any step fails nothing is created:

1. The farm, its address, its profile and a trial subscription.
2. The Owner's membership, with a farm username and a first password (or an invitation link once e-mail exists).
3. The starter template (section 3.3).
4. An audit event "farm created", in the new farm's log and in the platform log.

Reserved addresses (`www`, `api`, `admin`, `platform`, `app`, `static`, `mail` and similar) cannot be taken.

**Go-live checklist.** It is step 4 of `docs/DEPLOYMENT.md`, turned into a screen:

1. Cash and bank: add the bank accounts, then an opening balance for Farm Cash and each bank.
2. Partners: add the partners, set their shares, enter custody opening balances.
3. Customers: add them, then an opening balance for what each owes. Vendors: add them, then an opening balance for what the farm owes.
4. Check that the trial balance says **Balanced**.

All of these go through approval. The Owner's own entries are approved in one step.

A CSV import for customers, vendors and items is useful here (phase S4).

---

## 10. Moving Friends Poultry Farm to Farm #1

Friends Poultry Farm becomes Farm #1 on the live system. **The rules for the move:** back up first, no document number changes, no posted entry is edited, and the journal gets one new column and nothing else.

Steps:

1. **Approval.** You approve this design and the open decisions.
2. **Backup.** `backup_db`, as before any live change.
3. **Rehearsal.** The move should be tried on a copy of the live data first. A copy means restoring a backup into a scratch database, or (if your Neon plan allows it) a Neon branch of the live database. **You asked that no backup is ever restored unless you say so**, so the rehearsal happens only when you say yes. Without it the first run is on live, which is not recommended.
4. **Release it in three parts**, so the old and the new code both work at every moment. Vercel deploys the code and never changes the database (the header of `migrate.yml` says so), so the database steps and the code step are separate and can be put in the right order. The owner enters data while this happens, so no part may break the code that is running:
   - **Part A: Expand (migrations only).** Create the farm tables. Create Farm #1 from the current `FarmSettings` row, and a membership (person, farm, role) for every existing user, with usernames unchanged. The farm's address is the current Vercel address until you have a domain. Add the `farm` column to every farm table **with a default of Farm #1, and keep the default.** On PostgreSQL 16 adding a column with a constant default does not rewrite the table and does not fire UPDATE triggers, so the append-only triggers on the journal, audit and cash count tables never fire and nothing is "edited". Swap the global unique constraints for per-farm ones (sections 4.1 and 4.2). The new ones are looser, so no existing row can break them. The old code keeps working: it never sends a farm, so every new row gets Farm #1.
   - **Part B: Code.** Deploy the farm-aware code. It sets the farm itself. Row-level security is still off, so nothing can show up empty. The Owner is asked not to add users or change roles between Part A and Part C, because the old code knows nothing about memberships.
   - **Part C: Contract (migrations), in a quiet moment.** First a catch-up that gives a membership to any user who has none, and a check that every user has exactly one membership and that its role matches the user's role. Then drop the defaults, add the composite keys (section 4.4), turn on row-level security and add the policies (section 5.3), then run `setup_db_roles`. From here only the farm-aware code is running.
   - **Later clean-up, in another release.** Columns that only the old code used (`User.role`, the old single-Super-Admin index, the `FarmSettings` table) are removed only after the farm-aware code has run for a while.
5. **Reconcile.** A script prints, before and after: the trial balance by account; the balance of every customer, vendor, partner and financial account; the number of documents by type and status; the highest document number per type per day; the number of journal entries and audit events. **Every figure must be identical.** Keep both outputs.
6. **Rolling back.** Until Part C is committed, the move can be undone: deploy the old code, then drop the columns and restore the old constraints. After Part C, and certainly once a second farm exists, there is only fixing forward. The backup is for disaster only.
7. **After the move.** One-off corrections on live carry on as today, with the farm helper from section 5.3.

---

## 11. Backups and exports

What exists today: `backup_db` (pg_dump, keeps 14 daily and 12 month-end dumps), `restore_db` (restores into a **new** database and checks that the journal balances), the nightly `.github/workflows/backup.yml` (dumps kept as workflow artifacts for 90 days; it needs a private repository), and the app's own whole-database JSON export. All of them work on the **whole database**.

| Need | How |
|---|---|
| Disaster recovery of the whole platform | The same nightly whole-database dump. Platform operator only. The private-repository rule stays |
| A farm wants its data | **Per-farm export** (new). One farm's rows as CSV files, one per table, plus a JSON copy of everything and the printable trial balance and balances. It runs inside a transaction with the farm set, so it cannot contain another farm. It works in every subscription state. It replaces the whole-database export for farms |
| Restore one farm after a mistake | **New tooling is needed.** `restore_db` restores the whole database into a new one. First version: restore the dump into a scratch database, pull out that one farm's rows, check that farm's trial balance, and give the Owner the result as an export. Replacing a farm's live rows is a planned operation with the operator, never a button |
| "Last backup" on the dashboard | Becomes a platform status ("backed up in the last 24 hours") with no detail |

As today, any restore, even into a scratch database, happens only when you ask for it.

---

## 12. The platform console

A separate area on the platform address. It has its own sign-in for platform people and is not reachable on a farm's address.

| Screen | What it does |
|---|---|
| Farms | Name, address, plan, state, created, last activity, people count |
| Farm actions | Create a farm, extend a trial, suspend, reactivate, cancel |
| Plans | Edit limits and features |
| Billing | Create subscription invoices, mark paid, credit notes, reminders |
| Support access | Requests and active grants. What the operator does is visible to the farm's Owner (6.6) |
| Announcements | A banner for all farms or one farm, for example a maintenance notice |
| Platform audit log | Every platform action, kept apart from the farms' logs |
| Health | Last backup, last migration, error counts |

**It never shows farm records, amounts, customer names or partner names.** Usage numbers come from counters that each farm's own transactions keep (5.5).

Platform roles in version 1: one (you). Later: Billing (invoices only) and Support (grants only).

---

## 13. Phases

The phases follow `CLAUDE.md`: one branch per phase named `phase-N-name` (N is the next free number; the phases are called S1 to S6 here), a plan approved before coding, tests first for ledger and posting code, the front end built beside the back end, `frontend/src/modules/registry.ts` updated as each phase lands, and no next phase until the current one's acceptance tests pass.

**New apps.** Each follows the existing layout: `models.py`, `services.py`, `selectors.py`, `api/`. Names are to be confirmed in the S1 plan.

| App | Holds |
|---|---|
| `apps/farms` | Farm, FarmDomain, FarmProfile, the farm context, the scoped manager, the middleware, `provision_farm`, the starter template, the per-farm export |
| `apps/subscriptions` | Plan, Subscription, SubscriptionInvoice, SubscriptionPayment, and the guards `require_writable`, `require_seat`, `has_feature` |
| `apps/accounts` (extended) | The person (today's `User`), Membership (first version in S1), roles, the permission catalogue, `HasPermission` |
| `apps/platform` | The console API, support grants, the platform audit log |

### S1: Farms and isolation

The biggest and riskiest phase, because it touches every app. Do it alone, with no features mixed in.

- Farm model, `farm` column on every farm table, scoped manager, middleware (transaction, setting, time zone), row-level security, composite keys, per-farm unique constraints and counters.
- **A first, small `Membership`** (person, farm, role Owner or Admin) so that a request knows which farm a signed-in person belongs to, and the one-Owner-per-farm index (4.2). The isolation tests need it. Usernames stay as they are, unique across the system, until S2. The existing `IsSuperAdmin` and `IsStaffUser` checks stay and read the role from the membership.
- The whole-database tools closed to farms (4.7).
- Friends Poultry Farm becomes Farm #1 (section 10), released in three parts (expand, code, contract) so the old and new code both work at every moment.
- Nothing visible changes for Friends' people.

**Acceptance:** every existing test passes under a default farm. The 14 isolation tests (5.6) pass, none skipped. The reconciliation (section 10) is identical before and after.

### S2: People and permissions

- Farm usernames (unique inside a farm, with the internal login name behind them), a person in more than one farm, invitations and `PersonFarm`, the permission catalogue, `HasPermission`, the built-in roles.
- Users screen: add, role, reset password, deactivate. Custom roles behind a plan flag. Sign-in lock. Two-step sign-in if approved.

**Acceptance:** the role-by-route matrix test passes. The same username can exist in two farms. Only the Owner can approve.

### S3: Subscriptions

- Plans, the state machine, `require_writable`, `require_seat`, `has_feature`.
- SubscriptionInvoice and SubscriptionPayment, entered by the operator.
- The Subscription page and the banners.

**Acceptance:** the state table (7.2) is tested row by row. A suspended farm is read-only. Export works in every state.

### S4: The farm's own look, and onboarding

- Farm profile and branding (logo, palette). The sign-in page by address. The farm's name everywhere (4.6).
- The starter template and `provision_farm`. Subdomain routing. The go-live checklist screen. CSV import.

**Acceptance:** the template equals Friends' starter data. Two farms look clearly different. A new farm reaches "Balanced" after its opening balances.

### S5: Platform console

- Farms, plans, billing operations, support grants, announcements, platform audit log.

**Acceptance:** the console never shows farm records. A support session shows up in the farm's own audit log.

### S6: Launch

- Per-farm export finished, first restore tool, sign-in throttling, monitoring, an isolation attack checklist, terms and privacy pages, a load test with about 20 generated farms, `DEPLOYMENT.md` updated, hosting plan checked.

**Acceptance:** a checklist you sign off.

**Suggestion.** After S1 and S2 are live you could create one friendly pilot farm by hand and keep building S3 to S5 while it runs. The pilot teaches more than any test, and it costs nothing in billing code.

**Decisions needed before each phase.** S1: 1, 2, 8, 9, 16. S2: 4, 5, 6, 7, 12. S3: 3, 10, 11. S4: 13, 14, 15, 17.

---

## 14. What changes in CLAUDE.md if you approve

This document does not edit `CLAUDE.md`. These are the lines that would change, so you can approve them in one go.

| `CLAUDE.md` | Change |
|---|---|
| Title and first paragraph | The system serves many farms. Friends Poultry Farm is Farm #1 |
| Stack, "Database rules" | Every farm table has `farm_id`. Row-level security. Composite keys. Every farm request runs in one transaction |
| Layout | Add `apps/farms`, `apps/subscriptions`, `apps/platform` (names to confirm) |
| Money rule 5 | "The Super Admin" becomes "the farm's Owner". One Owner per farm |
| Money rule 6 | Add: the farm is set before any lock is taken |
| Money rule 15 | The daily counter is per farm |
| Money rule 16 | "All partners see all data" holds for the Owner and the Admins inside a farm. **A custom role may see less. That is new and needs your approval.** "One Super Admin, four Admins" becomes one Owner per farm, with the number of Admins and other users set by the plan |
| Release plan | Add phases S1 to S6 |
| Commands | Add provisioning a farm and the per-farm export |
| New rules | Nothing reads or writes a farm's rows without the farm set. Whole-database tools are platform-only. A skipped isolation test is a failed test. Every change to the starter data updates the template and ships a data migration for every existing farm |

---

## 15. Open decisions

Each has a recommendation. They are yours to decide.

1. **How farms are kept apart.** Recommend A: shared tables with a farm column and row-level security (section 2). No new package.
2. **The farm's address.** Recommend one subdomain per farm on a domain you own. It needs a domain and wildcard DNS. Check Vercel's current limits for wildcard domains. The alternative, `/farm-a/` paths, shares cookies between farms and is not recommended.
3. **Hosting terms and cost.** Check the current terms of the Vercel and Neon plans you use before you charge farms. Free tiers are usually meant for personal or small use and have limits. Budget for paid plans.
4. **Sign-in name.** Recommend farm usernames, unique inside a farm, so staff without e-mail can join and nothing leaks. The alternative is e-mail-only sign-in.
5. **A second approver.** Recommend keeping exactly one Owner who approves (rule 5). A named deputy on higher plans would change the core control rule, so it is your call.
6. **Custom roles.** Recommend yes, on the top plan only.
7. **Two-step sign-in.** Recommend required for Owners on paid plans. It needs a package (an authenticator-code library), so it needs your approval.
8. **Time zone.** Recommend one per farm (4.5).
9. **Ids in URLs.** Recommend keeping integer ids, with 404 for other farms, in version 1. Opaque ids would change every route and every front-end type.
10. **Money.** How subscriptions are paid (recommend manual first), the prices, the trial length (suggested 30 days) and the grace period for a late payment (suggested 14 days).
11. **After a farm cancels.** How long the data stays read-only, and when a deletion on request may happen.
12. **E-mail.** Which sender to use for resets, invitations and reminders. It is a new service and probably a package. Version 1 can start without it.
13. **Which farms.** Recommend egg-selling poultry farms first, with the Box, Tray and Egg chain as it is. Other kinds of farm later, as other starter templates. Also the product's name.
14. **Sign-up.** Recommend invitation-only at first, to keep support and abuse manageable.
15. **Legal.** Terms of service, privacy policy, where the data is stored and who owns it (the farm). Have a lawyer look before you charge anyone.
16. **Rehearsal for the Friends move.** A copy of the live data, as a restore into a scratch database or a Neon branch. It needs your explicit yes (section 10).
17. **The platform's name on farm screens.** Recommend none: each farm sees only its own name, in line with the first promise in section 1. A small "powered by" line on the lower plans is possible, but it works against that promise, so it is your call.

---

## 16. Risks

| Risk | What we do |
|---|---|
| A missed query shows another farm's data | Three layers (code, row-level security, composite keys) and the 14 isolation tests. No skipped tests |
| S1 touches every table | S1 runs alone. Before and after totals must be identical. The move is released in three parts and is reversible until the last one, the policies |
| The pooled connection loses the farm setting | One transaction per request, the setting made inside it, fail closed, and test 4 |
| One big farm slows the others | Farm-first indexes, a statement time limit, slow-query watching. A big farm can move to its own database later because every row has its farm |
| Support access is misused | The Owner grants it, it ends by itself, it is read-only, and every request is in the farm's own log |
| Late payments and disputes | A grace period, no automatic deletion, invoices that are never edited |
| Free hosting tiers do not allow paid use | Decision 3, checked before S3 |
| One operator, many farms | Nightly backups stay, a written runbook, monitoring in S6 |
| Legal and data-protection duties | Decision 15 |
| A whole-database tool is left open to farms | 4.7 is the first job of S1 and test 11 guards it |

---

## Appendix A: every table and its scope

### New tables

```mermaid
erDiagram
    FARM ||--o{ FARM_DOMAIN : "has addresses"
    FARM ||--|| FARM_PROFILE : "has one"
    FARM ||--o{ MEMBERSHIP : "has people"
    PERSON ||--o{ MEMBERSHIP : "belongs to farms"
    PERSON ||--o{ PERSON_FARM : "listed in"
    FARM ||--o{ PERSON_FARM : "lists people"
    FARM ||--o{ ROLE : "defines custom roles"
    ROLE ||--o{ ROLE_PERMISSION : "lists"
    ROLE ||--o{ MEMBERSHIP : "given to"
    PLAN ||--o{ SUBSCRIPTION : "chosen in"
    FARM ||--|| SUBSCRIPTION : "pays through"
    SUBSCRIPTION ||--o{ SUBSCRIPTION_INVOICE : "billed by"
    SUBSCRIPTION_INVOICE ||--o{ SUBSCRIPTION_PAYMENT : "settled by"
    FARM ||--o{ SUPPORT_ACCESS_GRANT : "allows"
    FARM {
        bigint id
        string name
        string status
        string time_zone
    }
    MEMBERSHIP {
        bigint person_id
        bigint farm_id
        string role
        string farm_username
        boolean is_active
    }
    SUBSCRIPTION {
        bigint farm_id
        bigint plan_id
        string state
        date current_period_end
    }
```

`Membership.role` is Owner, Admin or Custom. A role row is only used for Custom.

| Table | Holds | Scope |
|---|---|---|
| Farm | One row per farm: name, state, time zone | Platform |
| FarmDomain | The address or addresses of a farm | Platform |
| FarmProfile | Name, address, phone, logo, palette, currency label. Replaces `FarmSettings` | Farm |
| Person (today's `User`) | The login identity | Platform |
| Membership | A person in a farm: role, farm username, active | Farm |
| PersonFarm | Two ids, person and farm, so the farm switcher can list a person's farms. Nothing else | Platform |
| Role, RolePermission | Custom roles and their permission codes | Farm |
| Plan, PlanFeature | Plans, limits, features | Platform |
| Subscription | A farm's plan and state | Platform |
| SubscriptionInvoice, SubscriptionPayment | What the platform bills and what a farm paid | Platform |
| SupportAccessGrant | An Owner's time-limited permission for the operator | Platform, shown to the farm |
| PlatformAuditEvent | Every platform action | Platform |
| FarmUsage | Counters written by each farm's own transactions | Platform |
| BackupRecord (exists) | One row per whole-database backup | Platform |

### Existing tables that get a `farm` column

| App | Tables |
|---|---|
| `ledger` | Account, JournalEntry, JournalLine |
| `masters` | Unit, ItemCategory, Item, Customer, LeftoverStock (FarmSettings becomes FarmProfile) |
| `cash` | FinancialAccount, CashOpeningBalance, Transfer, CashCount, CashAdjustment |
| `sales` | Invoice, InvoiceLine, InvoiceLinePart, CustomerOpeningBalance |
| `payments` | Payment, CustomerRefund |
| `returns` | SalesReturn, ReturnLine, ReturnLinePart |
| `expenses` | ExpenseHead, Expense, Reimbursement, MoneyIn |
| `partners` | Partner, PartnerShare, ProfitAllocation, ProfitAllocationLine, Withdrawal |
| `purchases` | Vendor, PurchaseItem, PurchaseBill, PurchaseBillLine, VendorPayment, VendorOpeningBalance, VendorCreditNote, VendorCreditNoteLine |
| `audit` | AuditEvent, IdempotencyKey |
| `core` | DocumentSequence |

`approvals.FinancialDocument` is abstract, so it adds no table. Every document type above carries the farm.

---

## Appendix B: permission codes

The catalogue is written in code, one list, covered by the matrix test (6.5). A role is a list of these codes.

| Module | View | Create (includes editing while pending) |
|---|---|---|
| Sales invoices | `sales.view` | `sales.create` |
| Customer payments and refunds | `payments.view` | `payments.create` |
| Sales returns | `returns.view` | `returns.create` |
| Purchases (vendors, bills, vendor payments, credit notes) | `purchases.view` | `purchases.create` |
| Cash and bank | `cash.view` | `cash.create` |
| Expenses, reimbursements, money in | `expenses.view` | `expenses.create` |
| Partners | `partners.view` | `partners.create` |
| Lists (customers, items, expense heads, financial accounts) | `masters.view` | `masters.change` |
| Reports and day summary | `reports.view` | none |
| Ledger | `ledger.view` | none |
| Audit log | `audit.view` | none |

Codes only the Owner holds. A custom role can never be given these:

- `approvals.decide` (approve, reject, cancel, reverse)
- `partners.allocate_profit` (rule 17)
- `reports.carry_over_edit` (the month-end leftover stock)
- `users.manage`
- `subscription.manage`
- `settings.branding` (logo, colours, time zone, currency label)

Grantable to a custom role on the Owner's decision: `data.export`.

Platform only, never in a farm: `platform.*`.
