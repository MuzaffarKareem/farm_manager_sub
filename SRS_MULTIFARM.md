# Farm Ledger Platform: Software Requirements Specification (SRS)

**Version:** 1.0 draft, 2026-12-21
**Audience:** the coding agent (and owner) of a **new, empty project**. This document is self-contained: nothing outside it is needed to start.
**Product in one line:** a multi-farm, subscription-based system for egg-selling poultry farms. Each farm keeps its sales, payments, cash and bank, expenses, purchases on credit, partners and reports in one trusted ledger. Farms never see each other. The platform owner sells subscriptions.

The requirements below were distilled from a working single-farm system (Friends Poultry Farm) that has run live since late 2026, plus a multi-farm design study. Where a rule is written "shall", it is a requirement. Where a choice is marked **(assumed)**, it is a default the owner may change; do not stop work for it, record the choice in the decision log (section 20).

---

## Contents

1. [Purpose and scope](#1-purpose-and-scope)
2. [Users and roles](#2-users-and-roles)
3. [Technology and working rules](#3-technology-and-working-rules)
4. [Multi-farm model and isolation](#4-multi-farm-model-and-isolation)
5. [Money and ledger rules](#5-money-and-ledger-rules-never-break)
6. [Chart of accounts and document types](#6-chart-of-accounts-and-document-types)
7. [Approvals](#7-approvals)
8. [Customers, items and units](#8-customers-items-and-units)
9. [Sales invoices](#9-sales-invoices)
10. [Customer payments, FIFO and refunds](#10-customer-payments-fifo-and-refunds)
11. [Sales returns](#11-sales-returns)
12. [Cash and bank](#12-cash-and-bank)
13. [Expenses, money in and reimbursements](#13-expenses-money-in-and-reimbursements)
14. [Partners](#14-partners)
15. [Purchases on credit](#15-purchases-on-credit)
16. [Reports and dashboard](#16-reports-and-dashboard)
17. [Users, roles and permissions](#17-users-roles-and-permissions)
18. [Subscriptions and billing](#18-subscriptions-and-billing)
19. [Platform console, onboarding, branding, backups](#19-platform-console-onboarding-branding-backups)
20. [Decision log](#20-decision-log)
21. [Non-functional requirements](#21-non-functional-requirements)
22. [Test requirements](#22-test-requirements)
23. [Delivery plan and acceptance](#23-delivery-plan-and-acceptance)
24. [Out of scope](#24-out-of-scope)
25. [Glossary](#25-glossary)

---

## 1. Purpose and scope

### 1.1 Problem

Egg farms in this market sell on credit by the Box, Tray and loose Egg, receive money in cash, bank and partners' pockets, buy feed and medicine on credit, and are owned by several partners who must trust one set of numbers. Paper books and spreadsheets break on partner disputes, edits after the fact and hidden cash.

### 1.2 Goals

| ID | Goal |
|---|---|
| G1 | One ledger per farm is the single source of truth. Every balance is computed from it. |
| G2 | Nothing posted is ever edited or deleted. Corrections are reversals. |
| G3 | One person (the farm's Owner) approves every financial entry. Staff enter, the Owner decides. |
| G4 | Many farms use the same deployment and each feels the system is built only for them. |
| G5 | Farms subscribe. A farm that stops paying becomes read-only; its data is never deleted automatically and can always be exported. |
| G6 | A farm can be set up by its Owner in an afternoon, from opening balances to a balanced trial balance. |

### 1.3 Scope of version 1

In: everything in sections 4 to 19. **Egg farms only (assumed):** the product chain is Box, Tray, Egg (section 8.3); other kinds of farm come later as other starter templates.

Out: section 24.

---

## 2. Users and roles

| Actor | Description |
|---|---|
| **Platform operator** | The company running the service. Not a farm user. Signs in on the platform address. Sees farms, plans, billing and health, never farm records unless an Owner grants time-limited read-only support access (17.7). |
| **Owner** | One per farm. The only person who approves, rejects, cancels or reverses financial entries. Manages users, roles, subscription, branding and exports. Their own entries are created and approved in one step. |
| **Admin** | Enters and edits pending entries and the lists. Sees all of the farm's data. Cannot approve, reverse, allocate profit or manage users. |
| **Custom-role user** | Plan-gated. A role built by the Owner from permission codes (Appendix A). Never holds approval, profit allocation, user management, subscription or branding permissions. May see less than an Admin. |
| **Partner** | A business person with a share of the farm. May also be a user (linked login). Partners are data, not a role: a partner's login has a normal role. |

Customers and vendors do not sign in (no portal).

---

## 3. Technology and working rules

### 3.1 Stack **(assumed; ask before changing)**

- Python 3.12, Django 5, Django REST Framework.
- **PostgreSQL 16**, via the Django ORM. Raw SQL only in one `db_constraints` module (triggers, row-level security, grants).
- React + TypeScript (Vite) front end in `frontend/`, English only, light and dark themes, phone-friendly.
- pytest, pytest-django, factory_boy, Hypothesis (ledger invariants).
- Modular monolith: one Django project, one database, one deployment. Docker for packaging.
- Hosting: any provider with managed PostgreSQL. If a serverless/pooled connection is used, section 4.4 applies. **Check the provider's terms allow paid commercial use before charging farms.**

### 3.2 Code layout

```
backend/apps/
  core         document numbering, idempotency, db_constraints, shared helpers
  farms        Farm, domains, profile, farm context, scoped manager, middleware, provisioning, starter template, export
  accounts     persons, memberships, roles, permission catalogue
  subscriptions plans, subscriptions, subscription invoices and payments, guards
  platform     operator console API, support grants, platform audit log
  masters      customers, units, items, categories, leftover stock
  sales        invoices and customer opening balances
  payments     customer payments and refunds
  returns      sales returns
  ledger       chart of accounts and journal (the ONLY writer of journal rows)
  cash         financial accounts, opening balances, transfers, counts, adjustments
  partners     partners, shares, custody, payables, profit, withdrawals
  expenses     expense heads, expenses, money in, reimbursements
  purchases    vendors, purchase items, bills, vendor payments, credit notes, vendor opening balances
  approvals    the document base, approval service
  reports      read-only reports and dashboard
  audit        audit log
frontend/
docs/
```

Each app: `models.py`, `services.py` (all business rules; the only place state changes), `selectors.py` (reads), `api/` (serializers, views, permissions). **Views contain no business logic.**

### 3.3 Rules for the agent

1. Plan before coding each milestone (section 23); wait for owner approval of the plan.
2. Small steps. Run the tests after each step and report the result.
3. **Tests first** for ledger, posting, permission and isolation code.
4. Ask before adding a dependency, changing this schema design, or deviating from this SRS.
5. Keep functions typed. `ruff` and `mypy` must pass before every commit. Never commit secrets (`.env` is gitignored).
6. Build each screen with its backend step. Keep an in-app requirements checklist (`frontend/src/modules/registry.ts`) in step with what is built.
7. Commit and push only when the owner asks. Never change live data without a backup and the owner's yes.
8. Never restore a backup, not even into a scratch database, unless the owner asks.
9. If anything here conflicts with itself, stop and ask.

---

## 4. Multi-farm model and isolation

### 4.1 Concept

- A **Farm** is a tenant: name, state, time zone, currency label, address(es), profile, subscription, people, and all business data.
- **FR-T1** Every row of farm business data shall carry a non-null `farm` reference. Line tables copy the farm from their parent, so database policies are plain `farm_id = …` with no joins.
- **FR-T2** Platform tables (Farm, FarmDomain, Plan, Subscription, subscription billing, platform audit, support grants, backup records, `PersonFarm`) belong to the platform, not a farm.
- **FR-T3** Django's own shared tables (sessions, content types) stay shared.

### 4.2 Three layers of isolation (all required)

| Layer | Requirement |
|---|---|
| **1. Code** | **FR-T4** Farm models use a scoped manager that **raises** when no farm is set. A separate `all_farms` manager exists for platform code and tests only. Services take the farm from context, never from request data. |
| **2. Row-level security** | **FR-T5** Every farm table has `ENABLE ROW LEVEL SECURITY` and one policy (`USING` and `WITH CHECK`): `farm_id = (SELECT NULLIF(current_setting('app.farm_id', true), '')::bigint)`. With no setting the comparison is NULL and no row matches: it **fails closed**. The application's database login shall not own the tables and shall not be a superuser or have `BYPASSRLS`; if the owner and app login are the same role, use `FORCE ROW LEVEL SECURITY`. Verify with `pg_roles` and `pg_tables` in the first milestone. |
| **3. Composite foreign keys** | **FR-T6** Every money-carrying link crosses no farm: each referenced table has `UNIQUE (farm_id, id)` and the referring row uses `FOREIGN KEY (farm_id, x_id) REFERENCES … (farm_id, id)` (journal line to account, customer, vendor, partner, financial account, entry; invoice line to invoice; payment to customer; and so on). |

### 4.3 Request flow

1. **FR-T7** The farm is determined from the request address (subdomain or custom domain) via `FarmDomain`, a platform table readable before any farm is set. Unknown address: a neutral 404.
2. **FR-T8** Middleware opens one `transaction.atomic()` per farm request whose **first statement** is `set_config('app.farm_id', '<id>', true)` (transaction-local), activates the farm's time zone, and sets the farm context for the scoped manager. Only the health check and the platform console run without a farm.
3. **FR-T9** Sign-in on a farm's address is itself a farm request: the farm is set before the username (`Membership`) and profile (logo) are read.
4. **FR-T10** A signed-in person needs an **active membership** in the request's farm. The farm id is stored in the session and compared on every request; a mismatch signs the person out of that session.
5. **FR-T11** Sessions and cookies are host-only. Each farm address has its own session.
6. **FR-T12** Any access to another farm's record, by any route, answers **404**. No message, count or id may hint that other farms exist (including "name already taken": names are unique per farm only).

### 4.4 Pooled connections and one transaction per request

- **FR-T13** The system shall work behind a connection pooler that can hand each statement a different connection. Therefore the farm setting is made **inside** the request's transaction, transaction-local. Never use a session-level setting.
- Consequence to design for: one transaction per request is the same as `ATOMIC_REQUESTS=True` for farm requests. Posting's own `atomic()` blocks become savepoints; the row locks of 5.6 live until the response ends; code that catches a database error must wrap the risky statement in its own `atomic()`.

### 4.5 Per-farm uniqueness and counters

- **FR-T14** All of these are unique **per farm**, not globally: document numbers, journal entry numbers, cash count numbers, account codes, names of units, categories, items, financial accounts, expense heads, partners, vendors and purchase items, the document counter `(farm, doc_type, day)`, idempotency keys `(farm, user, key)`, and the farm username (17.1).
- **FR-T15** "Exactly one" rules become "one per farm": one Owner, one Farm Cash account, one Walk-in customer, one profile, one leftover-stock row per item and one for feed.
- **FR-T16** The farm's own time zone decides "today" and document-number dates.

### 4.6 Whole-database tools

- **FR-T17** No farm-facing screen or API may expose a whole-database backup, export, restore, Django `/admin/`, or counts of farms or users. These are platform-operator only.
- **FR-T18** A farm export (19.5) runs inside a transaction with the farm set and contains only that farm's rows. Users and password hashes of other farms can never appear.

### 4.7 Developer and operations rules

- **FR-T19** One-off correction scripts use a helper that sets the farm and refuses to run without one.
- **FR-T20** After every migrate, a check confirms that every table with a `farm_id` column has row-level security on and a policy; a migration that adds a farm table without it fails the build.
- **FR-T21** Tests and local development may run as the table owner (policies do not apply); the isolation tests (section 22.3) must run as the restricted application login, and a **skipped isolation test counts as a failed test**.

---

## 5. Money and ledger rules (never break)

1. **Money** is `DecimalField(max_digits=14, decimal_places=2)`. Never floats. Rounding is **half-up**.
2. **One journal per farm is the single source of truth.** Balances are computed from journal lines. Only `apps/ledger` writes `JournalEntry` and `JournalLine`.
3. **Every journal entry balances** (debits equal credits), enforced in code inside the transaction **and** by a deferred constraint trigger.
4. **Posted records are never edited or deleted.** Corrections are reversal entries with a reason. An entry can be reversed once; a reversal cannot be reversed.
5. **Every financial entry is created Pending Approval.** Staff may edit while pending (audited). Only the Owner approves, rejects, cancels or reverses. **Approval is what posts to the ledger.** The Owner's own entries are created and approved in one step. No amount thresholds; pending entries never expire.
6. **Posting runs in `transaction.atomic()` with `select_for_update` in this order:** customer (or vendor), invoices by id, financial accounts by id. Rules are re-checked under the lock. (The farm is set before any lock is taken.)
7. POSTs that create financial documents require an `Idempotency-Key` header; retries never duplicate.
8. **Transfers never create revenue or expense. Reimbursements never create an expense. Profit allocation moves no cash. Partner profit withdrawals and vendor payments are not expenses.**
9. Three separate partner concepts, never merged: **custody** (1300), **payable** (2200), **profit/drawings** (3100).
10. Partner **custody** may go negative (the business owes that partner); **drawings** may go negative. Both are flagged, never blocked. Negative custody clears through ordinary inflows.
11. **Farm Cash and every bank account never go negative.** An entry (or reversal) that would overdraw one is refused at approval.
12. Reimbursement is a running balance: paying more than owed leaves the payable negative and flagged.
13. Customer credit limit is per customer; blank is unlimited; it never blocks a sale, it highlights the customer.
14. No sales tax. (Platform subscription fees are separate, section 18.)
15. Document numbers: `TYPE-YYYYMMDD-NNN`, a daily counter per type **per farm**, gap-free (for example `INV-20261105-001`).
16. All users who may see data see all of the farm's data (Owner and Admin); only custom roles may see less.
17. Profit allocation is a manual entry by the Owner. The system does not calculate profit.
18. Withdrawals may be paid from Farm Cash, a bank account, or the partner's custody.
19. Customer payments are entered on the Payments page or at the end of an invoice and are never matched to invoices by hand (section 10).
20. Purchases on credit follow section 15.
21. Database protection: UPDATE and DELETE on journal, audit and cash-count tables are blocked for the application login (revoked grants plus triggers). Isolation level is READ COMMITTED, set in settings and tested.

---

## 6. Chart of accounts and document types

### 6.1 Starter chart of accounts (the farm template, section 19.2)

| Code | Name | Notes |
|---|---|---|
| 1010 | Farm Cash | one per farm |
| 1020 | Bank | general bank control; each bank account is a financial account on it |
| 1200 | Accounts Receivable | one customer per line |
| 1300 | Partner Custody | one partner per line |
| 2100 | Accounts Payable | one vendor per line |
| 2200 | Partner Payable | one partner per line |
| 3100 | Partner Profit / Drawings | one partner per line |
| 3200 | Profit Allocation (clearing) | |
| 3900 | Opening Balance Equity | |
| 4000 | Sales | egg sales |
| 4010 | Feed Sales | |
| 4100 | Sales Returns | |
| 4200 | Sales Discounts | |
| 4900 | Other Income | |
| 5000 | Expenses (general) | |
| 5010, 5020, … | One account per expense head (Feed, Medicine & Vaccines, Labour & Salaries, …) | created when a head is created |
| 5800 | Purchase Discounts | |
| 5900 | Cash Short / Over | |

**FR-L1** Account codes are unique per farm. The template is the single source: **every later change to the starter data updates the template and ships a data migration that applies it to every existing farm**; the template test runs against every farm.

### 6.2 Document types

| Prefix | Document | Posts (Dr / Cr) |
|---|---|---|
| INV | Sales invoice | Dr 1200 customer / Cr 4000 (or 4010 for feed lines); discount Dr 4200 |
| OB | Customer opening balance | Dr 1200 / Cr 3900 |
| RET | Sales return | Dr 4100 / Cr 1200 |
| PAY | Customer payment | Dr cash, bank or custody / Cr 1200 |
| RFD | Customer refund | Dr 1200 / Cr cash, bank or custody |
| COB | Cash or bank opening balance | Dr account / Cr 3900 |
| TRF | Transfer between accounts | Dr destination / Cr source |
| ADJ | Cash adjustment | against 5900 |
| EXP | Expense | Dr expense head account / Cr cash, bank, custody (1300) or 2200 payable |
| RMB | Reimbursement to a partner | Dr 2200 / Cr cash or bank |
| MIN | Money in | Dr cash, bank or custody / Cr the expense head (money returned) or 4900 |
| PRF | Profit allocation | Dr 3200 / Cr 3100 per partner |
| WDR | Partner withdrawal | Dr 3100 / Cr cash, bank or custody |
| BILL | Purchase bill | Dr each line's expense account / Cr 2100 vendor; discount Cr 5800 |
| VPAY | Vendor payment | Dr 2100 vendor / Cr cash, bank or custody |
| VOB | Vendor opening balance | Dr 3900 / Cr 2100 |
| VCN | Vendor credit note | Dr 2100 / Cr items' expense accounts or 5800 |
| CNT | Cash count | posts nothing |
| JE | Journal entry (internal) | |

---

## 7. Approvals

- **FR-A1** Every financial document is created with status **Pending Approval** and its document number.
- **FR-A2** While pending, Owner and Admin (with permission) may edit; every edit is audited with before and after (lines included).
- **FR-A3** Only the Owner approves, rejects, cancels or reverses. Rejecting, cancelling and reversing need a reason. The service checks this again at posting, whatever the screen allowed.
- **FR-A4** Approval posts the journal entry on the document's date, inside the transaction of section 5.6.
- **FR-A5** An entry that would overdraw Farm Cash or a bank account is refused at approval; so is a reversal that would. Two simultaneous approvals cannot both spend the same cash (row locks).
- **FR-A6** The Owner's own documents are created and approved in one step.
- **FR-A7** Approval queue screen: Approve / Reject / Cancel / Reverse for the Owner, read-only for Admin. Pending entries of every type can be edited from the queue (date, amount, memo) where the type allows it.
- **FR-A8** One exception to "only the Owner cancels": while editing a **pending** invoice, removing a payment line cancels that pending payment with a reason (it was never posted).
- **FR-A9** Statuses: Pending, Approved, Rejected, Cancelled, Reversed. Approved documents are never edited.
- **FR-A10** An invoice with approved returns cannot be reversed until those returns are reversed.
- **FR-A11** While a farm is suspended or cancelled (section 18) approval and posting are stopped; pending entries wait.

---

## 8. Customers, items and units

### 8.1 Customers

- **FR-C1** Add and edit customers: name, phone, address, notes, active or inactive, credit limit (blank = unlimited). Never deleted, only deactivated; every change audited.
- **FR-C2** One "Walk-in customer" per farm for anonymous sales; cannot be deactivated.
- **FR-C3** Balance (what the customer owes) is computed from journal lines on 1200. A customer over the limit is highlighted; never blocks a sale.
- **FR-C4** Customer statement for any date range: opening balance, invoices, payments, reversals, running and closing balance; printable.
- **FR-C5** Opening balance at go-live (Dr 1200 / Cr 3900), approved like any entry.
- **FR-C6** Inactive customers cannot be used on new documents.

### 8.2 Items and categories

- **FR-I1** Egg categories (starter template): L1, L4, Starter, Dirty, Broken. More can be added, each with an optional default Box rate that only pre-fills new invoice lines.
- **FR-I2** **Feed Bags** is an item sold in whole Bags at a rate per Bag; credited to 4010; left out of egg counts and average Box rates.
- **FR-I3** Items and categories are deactivated, never deleted; changes audited.

### 8.3 Units (fixed, shared by every farm)

- **FR-U1** Units are stored in a table (not an enum) but are not added to or resized by users: **1 Box = 12 Trays, 1 Tray = 30 Eggs**, the same for every egg category (so 1 Box = 360 Eggs).
- **FR-U2** No other unit conversion exists. Tray rate = Box rate / 12 and Egg rate = Tray rate / 30 are shown for information only (rounded).

---

## 9. Sales invoices

- **FR-S1** Number `INV-YYYYMMDD-NNN`. Creation requires an Idempotency-Key.
- **FR-S2** Each line: one category and a **Box rate typed on the line**, with any mix of Boxes, Trays and Eggs, kept as typed.
- **FR-S3** **Line amount = Box rate × (Boxes + Trays/12 + Eggs/360), rounded half-up once, at the end**, to 2 places. Example: 1 Box + 6 Trays at 4000 = 6,000.00. Feed Bags lines: amount = rate × Bags.
- **FR-S4** No tax: total = sum of lines less one discount amount off the whole invoice (less than the lines). Approval posts Dr 1200 (customer) / Cr 4000 (4010 for feed), and the discount Dr 4200, so Sales keep the full line value.
- **FR-S5** Pending until approved; editable (lines included) while pending; edit audited with old and new lines.
- **FR-S6** Over-credit-limit warning on the form and in the queue; never blocks.
- **FR-S7** Inactive customers, items and units are refused on new invoices.
- **FR-S8** Paid / part-paid / unpaid and the amount still owed are **computed** by FIFO (section 10), never stored.
- **FR-S9** **Payment received** at the end of the invoice: lines of Farm Cash, bank or partner custody, each saved as an ordinary payment dated the invoice date and linked to it; shows previous balance, this invoice, received now, balance after; printed too. Payments clear the oldest debt first, then this invoice.
- **FR-S10** Edit Invoice (pending): payment lines can be changed, added or removed (removal per FR-A8); approved payments are only listed.
- **FR-S11** Printable A5 invoice with the farm's name, address, phone and logo, Boxes/Trays/Eggs, subtotal, discount, total and the customer balance; printable payment receipt.
- **FR-S12** List filters: period (Today, This week, This month, Last month, From/To), customer, paid status (multi-select); shows count, total and amount still owed of what is listed.
- **FR-S13** Quick entry: type-to-search customer, Enter moves to the next field, last rate per category remembered, after saving offers Print and New invoice; lines stack as cards on a phone.

---

## 10. Customer payments, FIFO and refunds

- **FR-P1** Payment `PAY-…`: customer, account received into (Farm Cash, bank or partner custody), date, amount; needs an Idempotency-Key. Approval posts Dr that account / Cr 1200 (customer).
- **FR-P2** **No manual matching.** A customer's approved payments settle their approved debts **FIFO**: oldest first by document date; the opening balance comes before invoices of the same day. Reversing a payment or invoice simply re-runs FIFO.
- **FR-P3** Overpayment is **customer credit** that automatically covers the next invoice approved for that customer.
- **FR-P4** The form previews which invoices the amount will settle; anything left is credit.
- **FR-P5** Customer refund `RFD-…` pays back credit from cash, bank or custody; never more than the credit.
- **FR-P6** List filters: period, customer, account received into; shows count and total.
- **FR-P7** Printable receipt.

---

## 11. Sales returns

- **FR-R1** A return `RET-…` is made against one approved invoice, by category, in Boxes/Trays/Eggs at the invoice's Box rate (editable). Feed Bags can be returned.
- **FR-R2** Never more of a category than the invoice sold less earlier returns; never more money than the invoice.
- **FR-R3** Approval posts Dr 4100 / Cr 1200 (customer); credited to its own invoice first.
- **FR-R4** See FR-A10.

---

## 12. Cash and bank

- **FR-K1** Farm Cash plus any number of bank accounts (financial accounts), each with its own balance computed from journal lines. They always sum to 1010 and 1020.
- **FR-K2** Farm Cash and every bank account never go negative, each on its own, checked at approval. An account still holding money cannot be deactivated; Farm Cash never can.
- **FR-K3** Opening balance per account at go-live (`COB`, Dr account / Cr 3900), approved like any entry.
- **FR-K4** Transfers (`TRF`) between Farm Cash and banks; never revenue or expense; cannot overdraw the source; concurrent approvals cannot both spend the same money.
- **FR-K5** Cash counts (`CNT`): notes 5000 to 10 plus coins compared with the books; a count posts nothing.
- **FR-K6** A difference is corrected with an approved cash adjustment (`ADJ`) posting to 5900.
- **FR-K7** Money in (`MIN`): money not from a customer goes into Farm Cash, a bank or partner custody with a **required memo**. Money returned on an expense lowers that expense head on the day it came back (Dr money / Cr head); other income posts to 4900 and is shown apart from sales.

---

## 13. Expenses, money in and reimbursements

- **FR-E1** Expense heads (Feed, Medicine & Vaccines, Labour & Salaries, …), each with its own ledger account (5010, 5020, …). Heads are deactivated, never deleted.
- **FR-E2** Expense `EXP-…` paid from Farm Cash or a bank: Dr head / Cr that account; cannot overdraw it. Paid from a partner's custody: Cr 1300 for that partner. Paid personally by a partner: Cr 2200 payable to that partner.
- **FR-E3** Reimbursement `RMB-…` pays a partner back: Dr 2200 / Cr cash or bank; **never an expense**. It is a running balance: overpaying leaves the payable negative and flagged, never blocked.
- **FR-E4** Totals by head for any dates from approved entries; the expenses list filters by head.

---

## 14. Partners

- **FR-PT1** Partner list; every line on 1300, 2200 and 3100 names its partner. Partners are never deleted. A partner may be linked to one login.
- **FR-PT2** Three balances per partner, never merged: custody (1300), owed to partner (2200), profit/drawings (3100).
- **FR-PT3** Shares in %, from a date (history kept), must add up to 100%. Used only to suggest a profit split.
- **FR-PT4** Each partner has a custody account: customer payments can be received into it; transfers, expenses, vendor payments and withdrawals can use it. Negative custody (the farm owes the partner) is flagged, never blocked, and clears through ordinary inflows. **Settle custody:** one button pays a negative custody with a transfer from Farm Cash or a bank.
- **FR-PT5** Profit allocation `PRF-…`: a **manual Owner-only** entry; Cr 3100 per partner / Dr 3200. No cash moves; no profit is calculated.
- **FR-PT6** Withdrawals `WDR-…` from Farm Cash, a bank or the partner's custody: Dr 3100 / Cr that account. Never an expense. Drawings may go negative (flagged).
- **FR-PT7** Partner statement per balance with running balance; dashboard tiles and flags.

---

## 15. Purchases on credit

- **FR-V1** Vendors: name (unique per farm), phone, address, notes, active/inactive; never deleted; audited. Balance (owed to them) computed from 2100 (one vendor per line). Overpaying leaves a negative balance shown as an **advance**.
- **FR-V2** Purchase items (feed, medicines, vaccines…) with a unit, optional default rate and an **expense head** that picks the expense account. **No stock is kept**: a purchase is an expense of its item's head.
- **FR-V3** Bill `BILL-…`: vendor, date, the vendor's bill number, memo, numbered lines (item, quantity up to 2 decimals, rate, amount). Line amount = quantity × rate, rounded half-up once; one discount on the whole bill, less than the bill. Posts Dr each line's expense account / Cr 2100 (vendor); discount Cr 5800. Pending Approval; Admins edit while pending; needs an Idempotency-Key.
- **FR-V4** **Paid now** at the end of a bill: any mix of Farm Cash, bank and partner custody lines, each saved as an ordinary vendor payment dated the bill date and linked; all or nothing.
- **FR-V5** Vendor payment `VPAY-…`: Dr 2100 / Cr Farm Cash, bank or custody; never an expense; may not overdraw cash or bank (custody may go negative, flagged).
- **FR-V6** Vendor opening balance `VOB-…`: Dr 3900 / Cr 2100. May be typed while adding a vendor, from the Opening balance button, or from the vendor row.
- **FR-V7** Credit note `VCN-…` for goods returned (item lines; Cr the items' expense accounts) or a discount (an amount; Cr 5800), Dr 2100.
- **FR-V8** A vendor's approved payments and credit notes settle their approved debts **FIFO** (opening balance before bills of the same day); status is computed, never stored.
- **FR-V9** Vendor statement (opening, bills, payments, credit notes, reversals, running and closing balance; printable) and a Payables report by age of unpaid bills (CSV). Filters on bills by period, vendor, paid status.
- **FR-V10** The module can be switched on or off by plan (section 18).

---

## 16. Reports and dashboard

All reports are read-only, farm-scoped, from approved entries, print cleanly on A4 with the farm's name, report title, period and print date, and download as CSV. Reports are grouped by topic (Sales, Money, Partners & accounts, Month & year); a dropdown on phones.

| ID | Report | Content |
|---|---|---|
| FR-RP1 | Dashboard | Period buttons (Today, This week, This month, Last month, Custom, folding behind one line). Sales (after discounts), Collected, Expenses with a daily line and change against the same days of last month, Result with carry-over, daily bar chart (also as a table), money right now per account and partner custody, per-Box rate / cost / margin, sales by category, "needs attention" (waiting approval, over credit limit, customers owing and over 60 days, owed to vendors, leftover stock to enter), latest entries. Light/dark, remembered per device. |
| FR-RP2 | Daily sales | Approved invoices per day, eggs and amount |
| FR-RP3 | Eggs by category | Boxes / Trays / Eggs and amount |
| FR-RP4 | Receivables aging | 0-30 / 31-60 / 61-90 / 90+ days after FIFO; over-limit highlighted |
| FR-RP5 | Cash book | For Farm Cash, any bank or any custody account, with running balance |
| FR-RP6 | Income & expenses | Information only; includes the month-end carry-over result; money returned and other income shown apart from sales |
| FR-RP7 | Trial balance | "As of" date; must balance |
| FR-RP8 | Sales by customer (net of returns), payments received, expense detail, partner balances, monthly summary | |
| FR-RP9 | Month-end carry-over | The Owner enters stock left on the last day (eggs per category, feed in Bags with its cost taken from the latest feed bills, newest first, adjustable); next month's approved invoices use it up oldest first; old-stock part counts toward the earlier month; shows adjusted sales, adjusted feed expense and result. Information only, posts nothing. |
| FR-RP10 | Cost per Box | Approved expenses ÷ Boxes of eggs (all categories together, carry-over included); shown on the dashboard with margin per Box (average rate − cost) |
| FR-RP11 | Money check | Money at the start + collected − paid to vendors, expenses and partners = money we should have; against what the accounts hold, difference must be 0; every line drills into its entries; also shows what customers owe and what we owe vendors |
| FR-RP12 | Day summary | For any day (previous/next), printable on A4 to share with partners: totals, money by account (opening, received, paid out, closing), sales, payments collected and where received, expenses by head and where paid from, vendor bills and payments, other money movements, reversals, partner custody, balances owed to and by the farm, entries waiting approval. Approved entries only. |
| FR-RP13 | Average rate per Box | Line value per 360 eggs before discounts, overall and per category (feed excluded) |

---

## 17. Users, roles and permissions

### 17.1 People and memberships

- **FR-U-1** A **person** is one login identity (password, optional e-mail, optional 2-step code). A **membership** puts a person in a farm: person, farm, role, **farm username**, active flag.
- **FR-U-2** The farm username is unique **inside that farm only**; Django keeps an internal login name nobody sees. The error message is identical for wrong name or wrong password.
- **FR-U-3** One person may have memberships in several farms (accountant, vet); password is the same, roles may differ. A **farm switcher** shows only when a person has more than one farm; it reads the narrow platform table `PersonFarm(person, farm)`.
- **FR-U-4** A platform operator is a person with a platform flag and no membership; signs in on the platform address only.

### 17.2 Who may change what about a person

- **FR-U-5** An Owner manages the **membership** (role, deactivation, sign out of this farm), never the person.
- **FR-U-6** The Owner may set or reset a password **only for a person with no membership in another farm**. A person in several farms resets their own (by e-mail when available, otherwise the operator after an identity check).
- **FR-U-7** A person joins a second farm only by accepting an **invitation** themselves: the Owner makes a one-time code for a role (valid 7 days); the person signs in as themselves and enters it. The Owner can never attach an existing person by typing a name or e-mail.
- **FR-U-8** Removing a person deactivates the membership; history and audit keep their name; nothing is deleted.
- **FR-U-9** Exactly one Owner per farm, enforced by a partial unique index. Ownership moves only when the Owner names another member and confirms with their password; audited. A lost Owner is handled by the operator after identity checks outside the system, logged in both logs.

### 17.3 Sign-in security

- **FR-U-10** Strong passwords (10+ characters, Django validators). Short lock after repeated failures, counted per farm username and per address. Sign in with "Keep me signed in" (30 days) or session-only; Caps Lock warning; clear error messages (wrong password, account off, no internet, server problem).
- **FR-U-11** Two-step sign-in (authenticator code) **(assumed: required for Owners on paid plans; needs a package, ask first)**.
- **FR-U-12** Password reset, invitations and billing reminders need an e-mail sender **(decision D12; version 1 may run without: Owner hands over a first password)**.

### 17.4 Permission matrix

**Admin** means Owner and Admin can. **Owner** means only the Owner.

| Module | View | Create | Edit while pending | Approve | Reject, cancel, reverse |
|---|---|---|---|---|---|
| Sales invoices, payments and refunds, returns | Admin | Admin | Admin | Owner | Owner |
| Purchases (bills, vendor payments, credit notes, vendor opening balances) | Admin | Admin | Admin | Owner | Owner |
| Cash and bank (opening balances, transfers, adjustments) | Admin | Admin | Admin | Owner | Owner |
| Expenses, reimbursements, money in | Admin | Admin | Admin | Owner | Owner |
| Withdrawals | Admin | Admin | Admin | Owner | Owner |
| Profit allocation | Admin | Owner | – | Owner (same step) | Owner |

| Area | View | Change |
|---|---|---|
| Customers, vendors, purchase items, items/categories, expense heads, financial accounts, partners | Admin | Admin (deactivate, never delete) |
| Farm details (name, address, phone) | Admin | Admin |
| Logo, palette, time zone, currency label | Admin | Owner |
| Month-end leftover stock | Admin | Owner |
| Users and roles (add person, change role, deactivate membership, reset password per FR-U-6) | Admin (list) | Owner |
| Reports, day summary, statements, ledger, audit log | Admin | – (read-only) |
| Subscription (plan, invoices, cancel) | Owner | Owner |
| Export this farm's data | Owner | – (grantable to a custom role) |
| Whole-database backup, export, restore | nobody in a farm | operator only |

### 17.5 Custom roles

- **FR-U-13** A custom role is a list of permission codes (Appendix A). It can hold any cell marked Admin, module by module ("Data entry": create invoices and payments, see nothing else). It can **never** hold a cell marked Owner. Plan-gated.

### 17.6 Enforcement

- **FR-U-14** A permission class `HasPermission("sales.create")` guards every route. Services re-check the sensitive ones (approve, reverse, user and subscription changes).
- **FR-U-15** The menu hides what a person cannot use (comfort only; the server is the guard).
- **FR-U-16** A **role-by-route matrix test** runs every role against every route and compares with 17.4.
- **FR-U-17** Every role change, lock-out and user change goes in the farm's audit log.

### 17.7 Support access

1. The Owner presses "Allow support" for a set time (default 24 h, read-only). 2. The operator sees a "Support session" banner on every screen. 3. Every operator request is written to **that farm's own audit log** with the operator's name. 4. The operator cannot post anything; a suggested fix is a normal pending entry. 5. The grant ends by itself or when the Owner ends it.

### 17.8 Audit log

- **FR-U-18** Append-only: who, what, before, after, when, for every change. Rows cannot be changed or deleted, even with raw SQL. Browser: newest first, filter by date, user and text. Each farm sees only its own.

---

## 18. Subscriptions and billing

### 18.1 Plans (placeholders, set by the operator; stored as rows, not code)

| | Trial | Basic | Standard | Business |
|---|---|---|---|---|
| Length / price | 30 days, free | set | set | set |
| People (incl. Owner) | 2 | 3 | 6 | 15 |
| Core modules (sales, payments, cash, expenses, partners, reports, returns) | yes | yes | yes | yes |
| Purchases on credit | yes | no | yes | yes |
| Custom roles | no | no | no | yes |
| 2-step sign-in | optional | optional | required for Owner | required for Owner |
| Own farm address (subdomain) | yes | yes | yes | yes |
| Own domain | no | no | no | yes |
| Export of the farm's data | yes | yes | yes | yes |

- **FR-B1** Limits count **people and optional features, never records**: a farm is never stopped from recording a sale because of volume.

### 18.2 States

`Trial → Active → PastDue → Suspended → Cancelled` (with Active ⇄ PastDue/Suspended on payment, Cancelled → Active when the farm returns and pays; Trial → Suspended when it ends with no plan).

| State | Sign in | View, print, export | Create/edit | Approve/reverse | Banner |
|---|---|---|---|---|---|
| Trial | all | yes | yes | yes | days left |
| Active | all | yes | yes | yes | none |
| Past due | all | yes | yes | yes | Owner: payment overdue, pay by date |
| Suspended | Owner and Admins | yes | **no** | **no** | read-only until payment |
| Cancelled | Owner | yes | no | no | export or come back |

- **FR-B2** Past due keeps full access for a grace period (assumed 14 days). The guard runs at the **start** of a write, never in the middle; a posting already running finishes.
- **FR-B3** **Nothing is lost** on suspension; pending entries wait. **Export works in every state.**
- **FR-B4** The Owner can cancel any time; effect at the end of the paid period (at once in trial). Data is never deleted automatically; permanent deletion only on the Owner's written request after a waiting period, done by the operator, recorded on the platform side.

### 18.3 Billing records

- **FR-B5** `SubscriptionInvoice` (the platform's bill to a farm) and `SubscriptionPayment` are platform tables, named so they cannot be confused with sales `Invoice` and customer `Payment`; they never touch a farm's ledger. Invoices are never edited; mistakes are fixed with a credit note.
- **FR-B6** Version 1: the operator records payments by hand (bank transfer, mobile wallet). A payment gateway is a later decision (D10).
- **FR-B7** The Owner sees plan, people count, invoices and payments on a Subscription page.

### 18.4 Guards (one place each, in `services.py`)

`require_writable(farm)` at the start of every posting service; `require_seat(farm)` when adding or reactivating a person; `has_feature(farm, "purchases")` in routes and menu. Counters are kept by the farm's own transactions so the platform never reads farm tables to count.

---

## 19. Platform console, onboarding, branding, backups

### 19.1 Platform console (separate area, own sign-in, not reachable on a farm address)

| Screen | Function |
|---|---|
| Farms | name, address, plan, state, created, last activity, people count |
| Farm actions | create, extend trial, suspend, reactivate, cancel |
| Plans | edit limits and features |
| Billing | create invoices, mark paid, credit notes, reminders |
| Support access | requests and active grants |
| Announcements | banner for all farms or one |
| Platform audit log | every platform action, apart from farm logs |
| Health | last backup, last migration, error counts |

**FR-PL1** The console never shows farm records, amounts, customer or partner names. Version 1 has one platform role.

### 19.2 Provisioning and starter template

- **FR-O1** `provision_farm()` runs in **one transaction** (all or nothing): farm, address, profile, trial subscription, the Owner's membership with a farm username and first password (or invitation link once e-mail exists), the **starter template** (chart of accounts, Farm Cash, expense heads, units, egg categories, Feed Bags, Walk-in customer), and an audit event in the new farm's log and the platform log.
- **FR-O2** Version 1 is **invitation-only**: the operator creates farms (decision D14). Reserved addresses (`www`, `api`, `admin`, `platform`, `app`, `static`, `mail`…) cannot be taken.
- **FR-O3** Go-live checklist screen: (1) bank accounts and opening balances for Farm Cash and each bank, (2) partners, shares, custody opening balances, (3) customers and vendors with opening balances, (4) trial balance says **Balanced**. CSV import for customers, vendors and items.

### 19.3 Branding and "feels like their own"

- **FR-BR1** Farm name and logo on the tab title, sign-in page, brand corner, and every print header (invoice, receipt, statement, day summary, reports). A few tested palettes (light and dark contrast checked); no free colour pickers.
- **FR-BR2** The farm's time zone drives "today" and every date; its currency label (one per farm, no conversion) shows on amounts; document numbers use its own counters.
- **FR-BR3** A farm never sees: other farms, words like "tenant" or "multi-farm" (screens say "your farm"), the console, whole-database tools, counts of farms or users, other farms' plans. **The platform's name does not appear on farm screens (assumed, D17).**
- **FR-BR4** No hard-coded farm name, logo or currency anywhere in code, templates, tests fixtures or deployment files.

### 19.4 Addresses

Each farm gets its own subdomain on a domain the operator owns (wildcard DNS), and the top plan may use its own domain. Check the host's wildcard-domain limits. Path-based farms (`/farm-a/`) are rejected because they share cookies.

### 19.5 Backups and exports

| Need | Requirement |
|---|---|
| Disaster recovery | Nightly whole-database dump kept 14 daily + 12 month-end, stored in a private location; restore goes into a **new** database and checks the journal balances. Operator only. Restores happen only when the owner asks. |
| Farm wants its data | **Per-farm export**: that farm's rows as CSV (one per table), a JSON copy, the printable trial balance and balances. Works in every subscription state. Replaces any whole-database export for farms. |
| Restore one farm | Restore the dump into a scratch database, extract the farm's rows, check its trial balance, hand the result to the Owner as an export; replacing live rows is a planned operation, never a button. |
| Status | Platform health shows "backed up in the last 24 h" and warns after 26 h; farms see no detail. |

---

## 20. Decision log

Defaults are **assumed** and recorded; the owner may change them.

| # | Decision | Default |
|---|---|---|
| D1 | Isolation approach | Shared tables + `farm_id` + RLS (section 4). Schema/DB per farm rejected (new package / heavy). |
| D2 | Farm address | Subdomain per farm on an owned domain |
| D3 | Hosting terms and cost | Verify before charging; budget for paid plans |
| D4 | Sign-in name | Farm usernames unique inside a farm |
| D5 | Second approver | None: exactly one Owner approves |
| D6 | Custom roles | Top plan only |
| D7 | Two-step sign-in | Required for Owners on paid plans (needs approval for a package) |
| D8 | Time zone | One per farm |
| D9 | Ids in URLs | Integer ids; 404 for other farms |
| D10 | Billing | Manual first; prices, trial (30 d) and grace (14 d) set by the owner |
| D11 | After cancel | How long read-only, when deletion on request may happen: owner to set |
| D12 | E-mail | Sender undecided; version 1 without |
| D13 | Farm types / product name | Egg farms first; the owner names the product |
| D14 | Sign-up | Invitation-only |
| D15 | Legal | Terms, privacy, data location and ownership (the farm owns its data); lawyer before charging |
| D16 | Migrating the original single-farm system | Not part of this project; if wanted later, import as a separate planned task with before/after reconciliation |
| D17 | Platform name on farm screens | None |

---

## 21. Non-functional requirements

| ID | Requirement |
|---|---|
| NF1 | **Correctness first**: every figure traces to journal lines; the trial balance of every farm balances at all times. |
| NF2 | **Performance**: list screens respond in under 1 s for 10,000 documents per farm; farm-first indexes on every farm table; a statement time limit. |
| NF3 | **Scale target** for launch: 20+ generated farms in a load test with no cross-farm slowdown. |
| NF4 | **Security**: HTTPS only, secure host-only cookies, CSRF-protected login, password rules, rate limiting, no secrets in the repo, dependency pinning, security headers. |
| NF5 | **Privacy**: no farm's data in logs shared with another farm; platform logs carry ids not amounts. |
| NF6 | **Availability**: nightly backups verified; a written runbook for the single operator; monitoring in the launch milestone. |
| NF7 | **Usability**: English only; works on a phone; light/dark; large tap targets; Enter moves to the next field; printing is always light. |
| NF8 | **Accessibility**: colour contrast checked in both themes; no information by colour alone. |
| NF9 | **Maintainability**: typed code, ruff and mypy clean, services/selectors/api separation, migrations reversible where practical, starter data kept in the farm template (not scattered across data migrations). |
| NF10 | **Auditability**: every state change recorded with who, when, before and after. |

---

## 22. Test requirements

### 22.1 General

pytest + pytest-django + factory_boy against a real PostgreSQL 16 test database. Hypothesis tests for ledger invariants (random sequences of documents, approvals and reversals): **every farm's trial balance always balances; no entry unbalanced; cash and bank never negative; FIFO statuses consistent**.

### 22.2 Money and ledger tests (write first)

Rounding (half-up once): Box + Tray + Egg example; unbalanced entry refused at COMMIT by the database; UPDATE/DELETE on journal, audit and cash-count tables refused for the app login; reversal once only; overdraft refused at approval and under concurrent approvals; custody and drawings negative flagged not blocked; FIFO for customers and vendors including credit and reversals; discount posting; return limits; reimbursement overpay; transfer neutrality; document-number gap-free under concurrency; idempotency retries.

### 22.3 Isolation tests (all required, none skipped)

1. A user of Farm A requesting any Farm B record by id (every route type) gets 404.
2. Lists, reports, dashboard and exports contain no Farm B row.
3. A raw query as the app login with `app.farm_id` unset returns **zero rows** from every farm table.
4. The farm setting survives a pooled connection (statements may use different connections within a request).
5. A journal line pointing at another farm's account/customer/vendor/partner is refused by the database.
6. Same document number, same account code, same names, same username allowed in two farms; duplicates inside one farm refused.
7. Each farm's counters run independently and gap-free.
8. Sessions: a Farm A session is refused on Farm B's address.
9. An unbalanced entry is still refused at COMMIT under RLS.
10. Every table with a `farm_id` column has RLS on and a policy.
11. Whole-database tools and `/admin/` answer an Owner with 404/403.
12. A farm export contains only its rows and its trial balance balances.
13. The Hypothesis ledger tests run for two farms at once; no line crosses farms.
14. Provisioning is all-or-nothing; the template equals the seeded data in every farm.

### 22.4 Permission and subscription tests

Role-by-route matrix (17.4); only the Owner approves (service-level); one Owner per farm; a custom role can never hold Owner permissions; Owner cannot reset a multi-farm person's password; invitation flow; subscription state table tested row by row; suspended farm is read-only and export still works; seat limit; feature flags; support grant is read-only, time-limited and logged in the farm's log.

---

## 23. Delivery plan and acceptance

Branch per milestone named `phase-N-name`. No next milestone until the current one's acceptance tests pass. **Tenancy comes first because retrofitting it is the riskiest change.**

| M | Milestone | Content | Acceptance |
|---|---|---|---|
| M1 | Foundation and tenancy | Project skeleton, Docker, CI (tests, ruff, mypy), Farm, FarmDomain, minimal Membership (person, farm, role Owner/Admin), farm context, scoped manager, middleware (transaction + `set_config` + time zone), RLS machinery and the catalogue check, `db_constraints`, app login roles, audit log, document numbering and idempotency per farm, sign-in, the isolation harness using the restricted login | Isolation tests 3, 4, 6, 7, 8, 10, 11 pass with a test farm table; role precondition (FR-T5) verified |
| M2 | Ledger and approvals | Chart of accounts, journal, balanced-entry triggers, append-only protection, reversal, approvals service and queue, Hypothesis tests | Section 22.2 ledger and approval tests pass |
| M3 | Masters, sales, payments | Customers, units, items, invoices (all rules of section 9), payments with FIFO, customer opening balances, printing | Sales/FIFO tests pass; screens built |
| M4 | Cash, expenses, partners | Financial accounts, transfers, counts, adjustments, money in, expenses, reimbursements, partners, custody, profit, withdrawals | Overdraft and custody tests pass |
| M5 | Purchases and returns | Vendors, items, bills, vendor payments, credit notes, vendor FIFO, returns, refunds | Vendor FIFO and return-limit tests pass |
| M6 | Reports | Dashboard and all of section 16, CSV, print | Reports reconcile with the ledger; trial balance balances |
| M7 | Users and permissions | Farm usernames, `PersonFarm`, invitations, custom roles, `HasPermission`, matrix test, sign-in lock, support access, (2-step if approved) | Matrix test and tests of 22.4 pass |
| M8 | Subscriptions | Plans, states, guards, billing records entered by the operator, Subscription page, banners | State table tested row by row |
| M9 | Onboarding and platform console | Starter template, `provision_farm`, go-live checklist, CSV import, branding, console | Template equals seeded data; a new farm reaches Balanced; two farms look different |
| M10 | Launch | Per-farm export, first restore tool, throttling, monitoring, attack checklist, terms and privacy pages, 20-farm load test, deployment guide, hosting plan checked | Checklist signed off by the owner |

All 14 isolation tests must be passing, unskipped, before M9 ends.

---

## 24. Out of scope

Inventory and stock keeping; WhatsApp/SMS; customer or vendor portal; sales tax; several currencies inside one farm or conversion; more languages (English only); native mobile apps; automatic profit calculation; farm types other than egg farms; payment gateway (later); self-service sign-up (later).

---

## 25. Glossary

| Term | Meaning |
|---|---|
| Farm | A tenant of the platform |
| Owner | The farm's single approver and administrator |
| Membership | A person's role and farm username inside one farm |
| Posting | Writing the balanced journal entry of an approved document |
| Custody | Money a partner holds for the farm (1300) |
| Payable (partner) | What the farm owes a partner for expenses they paid (2200) |
| Drawings | A partner's profit account (3100) |
| FIFO | Oldest debt settled first by document date |
| RLS | PostgreSQL row-level security |
| Fail closed | With no farm set, no rows are visible |
| Box, Tray, Egg | 1 Box = 12 Trays = 360 Eggs |
| Idempotency-Key | Request header that makes retries safe |

---

## Appendix A: permission codes

| Module | View | Create (includes editing while pending) |
|---|---|---|
| Sales invoices | `sales.view` | `sales.create` |
| Customer payments and refunds | `payments.view` | `payments.create` |
| Sales returns | `returns.view` | `returns.create` |
| Purchases | `purchases.view` | `purchases.create` |
| Cash and bank | `cash.view` | `cash.create` |
| Expenses, reimbursements, money in | `expenses.view` | `expenses.create` |
| Partners | `partners.view` | `partners.create` |
| Lists (customers, items, expense heads, financial accounts) | `masters.view` | `masters.change` |
| Reports and day summary | `reports.view` | none |
| Ledger | `ledger.view` | none |
| Audit log | `audit.view` | none |

Owner-only, never grantable to a custom role: `approvals.decide`, `partners.allocate_profit`, `reports.carry_over_edit`, `users.manage`, `subscription.manage`, `settings.branding`. Grantable on the Owner's decision: `data.export`. Platform only: `platform.*`.

## Appendix B: tables and scope

**Platform:** Farm, FarmDomain, Person, PersonFarm, Plan, PlanFeature, Subscription, SubscriptionInvoice, SubscriptionPayment, SupportAccessGrant, PlatformAuditEvent, FarmUsage, BackupRecord.

**Farm:** FarmProfile, Membership, Role, RolePermission; ledger (Account, JournalEntry, JournalLine); masters (Unit, ItemCategory, Item, Customer, LeftoverStock); cash (FinancialAccount, CashOpeningBalance, Transfer, CashCount, CashAdjustment); sales (Invoice, InvoiceLine, InvoiceLinePart, CustomerOpeningBalance); payments (Payment, CustomerRefund); returns (SalesReturn, ReturnLine, ReturnLinePart); expenses (ExpenseHead, Expense, Reimbursement, MoneyIn); partners (Partner, PartnerShare, ProfitAllocation, ProfitAllocationLine, Withdrawal); purchases (Vendor, PurchaseItem, PurchaseBill, PurchaseBillLine, VendorPayment, VendorOpeningBalance, VendorCreditNote, VendorCreditNoteLine); audit (AuditEvent, IdempotencyKey); core (DocumentSequence). The abstract document base adds no table; every document type carries the farm.
