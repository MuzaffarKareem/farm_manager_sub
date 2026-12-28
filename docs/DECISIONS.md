# Decision log (SRS section 20)

Defaults are assumed and may be changed by the owner. Last updated 2026-12-21.

| # | Decision | Current choice | Status |
|---|---|---|---|
| D1 | Isolation approach | Shared tables + `farm_id` + RLS | assumed |
| D2 | Farm address | Subdomain per farm on an owned domain. Local dev: `*.localhost` | assumed |
| D3 | Hosting terms and cost | Verify before charging farms | open, before M8 |
| D4 | Sign-in name | Farm usernames, unique inside a farm | assumed |
| D5 | Second approver | None: one Owner approves | assumed |
| D6 | Custom roles | Top plan only | assumed |
| D7 | Two-step sign-in | Required for Owners on paid plans; needs package approval | open, before M7 |
| D8 | Time zone | One per farm | assumed |
| D9 | Ids in URLs | Integer ids; 404 for other farms | assumed |
| D10 | Billing | Manual first; prices, 30-day trial, 14-day grace set by owner | open, before M8 |
| D11 | After cancel | Read-only period and deletion-on-request timing | open, before M8 |
| D12 | E-mail | Undecided; version 1 without | open |
| D13 | Farm types / product name | Egg farms first; product name not chosen | open |
| D14 | Sign-up | Invitation-only | assumed |
| D15 | Legal | Terms, privacy, data location; lawyer before charging | open, before M10 |
| D16 | Migrating the original Friends system | Out of scope for this project | assumed |
| D17 | Platform name on farm screens | None | assumed |

## Working decisions made while planning (not in the SRS)

| Date | Decision | Why |
|---|---|---|
| 2026-12-21 | `MULTI_FARM_DESIGN.md` is background only; the SRS governs | The design is about retrofitting the old system; the SRS is for the new project |
| 2026-12-21 | DB roles `fl_owner` (owns tables, CREATEDB) and `fl_app` (restricted); throwaway `fl_test_*` roles for isolation tests | FR-T5, FR-T21; roles are cluster-wide so names are project-specific |
| 2026-12-21 | Scoped manager has `use_in_migrations = False` | Django follows FKs through `_base_manager`; migrations must not raise |
| 2026-12-21 | Test T4 proves transaction-local setting instead of running a pooler | No pooler available locally |
| 2026-12-21 | **Deviation (FR-T20 / T10):** `farms_farmdomain` is excluded from the "every table with `farm_id` has RLS" check via `PLATFORM_TABLES_WITH_FARM_ID` in `apps/core/db_constraints.py` | FR-T2 and FR-T7 make FarmDomain a platform table that must be readable before a farm is set. The list is explicit and grows deliberately (PersonFarm in M7, subscriptions in M8). Owner to confirm |
| 2026-12-21 | **Deviation (rule 21 / FR-U-18):** the audit table blocks UPDATE and DELETE with a trigger for everyone, but **not TRUNCATE** (the same now holds for the journal tables `ledger_journalentry` and `ledger_journalline`). TRUNCATE is revoked only from the app login | pytest-django empties tables with TRUNCATE between tests. A table owner could still empty the audit table. Owner to confirm or ask for a different test cleanup |
| 2026-12-21 | Runtime database login is `fl_app` (owns nothing); migrations use `config.settings.owner` (`fl_owner`); tests use the owner and the `restricted_login` fixture switches Django itself to a throwaway restricted role for isolation tests | FR-T5, FR-T21 |
| 2026-12-21 | Local development database: a project-local PostgreSQL 16 cluster in `.localdb/` on port 5433, with generated passwords in the gitignored `backend/.env`. The machine's own server on 5432 is untouched | No superuser password was available; the owner may point `.env` at their own server instead |
| 2026-12-21 | Ledger trigger functions (`ledger_check_entry_balanced`, `ledger_forbid_reversing_a_reversal`) are `SECURITY DEFINER` with a fixed `search_path` | They read rows as the table owner and skip RLS on purpose: `farm_context` clears `app.farm_id` before COMMIT, so the deferred balance trigger would otherwise see no lines. They are trigger functions and cannot be called directly |
| 2026-12-21 | Lock order of rule 6 is implemented once in `apps/approvals/locking.py` and used by approve, reverse, cancel, reject and edit. Document types declare what they touch via `lock_targets()` | Prevents deadlocks between, for example, approving an invoice and approving a return against it (M3) |
| 2026-12-21 | `post_migrate` and `check_rls` now also fail on any farm-to-farm link without a `(farm_id, column)` composite key (`links_without_composite_fk`) | FR-T6 cannot be forgotten by a later milestone |
| 2026-12-21 | M2 approval queue and trial-balance **screens** are deferred (SRS 3.3 rule 6 asks for screens with each backend step): only the APIs exist | The queue is empty until a real document type exists (M3); the trial balance screen belongs to reports (M6). Owner to confirm |

## M3 working notes (a/b)

- **Categories vs items**: `ItemCategory` is a product group ("Eggs", "Feed"); egg grades (L1, L4, Starter, Dirty, Broken) and "Feed Bags" are **Items**. The plan text called the grades categories; the model above is simpler and gives each grade its own rate and last-rate memory.
- **Body helper**: `apps/core/api.body()` keeps JSON lists intact (an earlier draft flattened one-line invoices).
- **Idempotency**: `@idempotent` claims the key inside the request's transaction; failed attempts release the key, so a corrected retry with the same key works; a different body with the same key answers 422.
- Open deviations from M1/M2 are unchanged (see above).

## M3c working notes

- **FIFO** lives in `apps/payments/fifo.py` (pure) and `selectors.py`; nothing is stored. Receipts are applied oldest first to the oldest debit that still owes; a payment dated before an invoice still pays the oldest open debit, so advance payments become credit that later covers invoices.
- **Payment lines on invoices**: `apps/payments/services.py` orchestrates (sales never imports payments). In an edit, pending linked payments left out of the list are cancelled by the editor with a reason via `approvals.cancel_by_creator`, the single non-Owner cancel (FR-A8). Approved linked payments can't be named in an edit; leaving them out keeps them. A linked payment follows the invoice's date and customer; changing the customer is refused once a linked payment is approved.
- Payment destinations are Farm Cash and bank accounts only; partner custody arrives in M4.

## M4a working notes

- **Custody** is a `FinancialAccount` of kind `custody`, one per partner, made in `create_partner`. Lines on 1300 carry the partner and that account; 2200 and 3100 carry the partner only. The ledger service enforces this and the database enforces same-farm links.
- **Overdraft guard** (`apps/cash/guard.py`) is the default `lock_for_posting` / `check_can_reverse` of every document, read from its own journal lines. It raises `Overdraft` (HTTP 409) and fails loudly if a document touches a financial account it did not declare in `lock_targets()`. This also closes an M3 gap: reversing a payment could overdraw cash.
- **Balances are checked on the current balance** under the lock, not per past date (decision 2 of the M4 plan).
- **Data migration risk:** `expenses/0002_starter_heads` calls the real template code for every existing farm (FR-L1). If a later milestone adds columns before that migration runs on an old database, the real models would query columns that do not exist yet. The migration only touches ledger, expenses, cash and masters; later template changes must ship their own migration and not edit this one.
- Partner/expense-head accounts: `ExpenseHead.is_active` is kept in step with its ledger `Account.is_active`.

## M4b working notes

- **Handled API errors roll back the whole view** (`apps/core/api.handled` wraps the view in `transaction.atomic()`): a create-and-approve that ends in an error (for example an overdraft) leaves no half-created pending document. The farm-request transaction itself still commits on 4xx, so this is what keeps those answers clean.
- **Overdraft is HTTP 409** on every cash-moving endpoint (create-and-approve, approve, reverse).
- **Cash counts** are not approval documents: saved directly, append-only (privilege revoked from the app login plus a trigger for the owner role), Farm Cash only, with the books figure captured at count time. Denominations: 5000, 1000, 500, 100, 50, 20, 10 plus a coins amount.
- **Settle custody** lives in `apps/partners/services.py` (it needs both apps) and creates an ordinary pending transfer for the full negative balance; the Owner approves it like any other.

## M4c working notes

- **Expense payer** is exactly one of: an account (Farm Cash, bank or a partner's custody) or "paid personally by partner X" (Cr 2200). A database check enforces it; editing a pending expense switches the payer and clears the other.
- **Reimbursement** pays from Farm Cash or a bank only, is never an expense, and overpaying is allowed but flagged (`overpaid` in the response) because the farm then owes nothing to that partner.
- **Money in** needs a memo (also checked in the database). With an expense head it is "returned on that head" (Dr money / Cr head, so the head's total falls); without one it is Other Income 4900. It may go into custody.
- **Totals by head** are read from journal lines (debits less credits), so reversals net out and pending documents never count.
- Every document type now has `describe()`; the approval queue shows it as `summary`.

## M4d working notes

- **Owner-only documents:** `FinancialDocument.owner_only` (set on PRF). `approvals.create_document` and `edit_pending` then require the Owner in the service; the API answers 403 (the shared `handled` wrapper maps `NotOwner` to 403).
- **Profit allocation** keeps no stored total: the total is the sum of its lines, so lines and total cannot disagree. One Dr 3200 line for the total, one Cr 3100 line per partner carrying that partner. No cash account is touched, so no cash lock is taken.
- **Withdrawal** may come from Farm Cash, a bank, or the partner's OWN custody (another partner's custody is refused, also when editing). Cash overdraft is refused at approval; negative drawings are allowed and flagged.
- **Suggested split** is `split_cents`, largest remainder in whole cents (ties to the lower partner id), property-tested to add up exactly and stay within one cent of the exact share.
- **Partner list** returns balances (custody, payable, profit) and three flags per partner plus a `flagged` count for the dashboard tile later.

## M4e working notes

- **Property test across two farms** (`tests/cash/test_money_properties.py`): random mixes of opening balances, customer payments, expenses (all payers), transfers, money in, withdrawals, reimbursements, profit allocations, adjustments and reversals on Farm A and Farm B interleaved. After every step: the farm's journal debits equal credits; Farm Cash and every bank are never negative; account balances add up to 1010, 1020 and 1300; every 1300/2200/3100 line names a partner and every cash line its account; per-partner balances equal their lines recomputed independently. For transfers, expenses, withdrawals, reimbursements and short adjustments it also predicts whether the overdraft guard must refuse and fails if the system disagrees in either direction. Mutation-checked: with the guard disabled the test fails.
- **Two farms at once with real threads:** both farms run four simultaneous 40 transfers out of 100; each farm approves exactly two and refuses two, independently.
- **Document-type guard:** every registered type must declare what it locks, post lines, and keep the default overdraft and reversal guards.
- The template and data-migration checks (`tests/expenses/test_heads.py`) already cover item 8; the migration itself ran on the dev database in M4a.

## M4f working notes

- **One form for money documents** (`frontend/src/pages/kit.tsx` `DocForm`): required fields and money checked as typed, one Idempotency-Key per attempt (renewed after a save), and for the Owner an "Approve now" box (default on) that sends `approve_now`; an Admin never sends it. The server's message (for example an overdraft) is shown as is.
- **Expense "paid from"** is one list: Farm Cash, banks, each partner's custody, and "Paid personally by <partner>".
- **Pending edits:** lists offer Edit (amount and note, audited by the server) on pending cash, expense, money-in, reimbursement, withdrawal and payment rows. Pending invoices get the full invoice form in edit mode (`/invoices/:id/edit`): lines, discount, date and pending payment lines are saved together; approved payment lines are shown read-only and never sent. Profit allocations edit the note only; to change the lines the Owner rejects and re-enters.
- **Count to adjustment:** a count with a difference offers "Adjust the books", which saves a pending adjustment linked to that count for the Owner to approve.
- **Not built:** reports and dashboard tiles (M6); partner login link screen (M7).

## M5a/M5b notes (purchases)

- `JournalLine.vendor` added; `PARTY_RULES["2100"] = "vendor"`. `_check_parties` now compares the set of parties given with the set the account expects, so any stray party is refused.
- Purchase items carry a free-text `unit_label` (plan decision 1); no conversion, no stock.
- Vendor FIFO reuses `payments/fifo.py`: debts are approved bills and VOBs; receipts are approved vendor payments and credit notes.
- Credit notes are goods (priced lines, credited to each item's expense account) or discount (5800). They are not tied to a bill and have no quantity limit (decision 7).
- A duplicate vendor bill number only warns (`duplicate_of` in the bill answer).
- `purchases_enabled()` is the single switch point for the plan (always true until M8).
- Vendor statement is credit-positive (what the farm owes), via the shared `_statement`.

## M5c notes (refunds and returns)

- Return limits are per **item** (finest grain; each item belongs to a category), as in the approved plan decision 4: eggs (Box 360, Tray 30, Egg 1) or Bags per item, plus money up to the invoice net total. Checked when typed (pending returns count) and at approval under the customer then invoice locks (only approved returns count). A return cannot be dated before its invoice; an inactive item may still be returned.
- A return is a FIFO `direct_credit` on its own invoice; anything beyond the invoice's open amount becomes customer credit through the receipts that had paid it.
- A refund is a FIFO debt (`RFD<id>`), so the credit it takes comes out of the receipts' leftover and every invoice status stays consistent. Limit: credit at typing (other pending refunds count) and at approval (approved only). A later payment reversal can leave a refund approved while the customer owes again (plan decision 3).
- FR-A10: `Invoice.check_can_reverse` refuses while approved returns exist; a pending return on a reversed invoice cannot be approved.
- `sales.build_lines(..., for_return=True)` is reused for return lines.

## M6a notes (sales reports)

- Sales reports are **document-based**: approved invoices by invoice date, approved returns by return date. A reversed document is left out completely (it nets to nothing), so a report for an old period does not change when something is reversed later; all-time totals still equal the ledger.
- Item line amounts are before the invoice discount; discount is its own column. A Tray is 30 eggs (1 Box = 12 Trays = 360 Eggs).
- CSV download is `?as=csv` (`format` is reserved by Django REST framework). Text cells starting with `=`, `+`, `-`, `@`, tab or CR get a leading quote.
- Reports are read-only GET endpoints for Owner and Admin; the carry-over entry (M6d) will be Owner only.

## M6b notes (money reports)

- A reversal entry carries the date of the entry it undoes, so a reversed document nets to nothing on its own date. Reports therefore count only **approved** documents (`apps/reports/live.py`); the day summary lists the reversals dated that day apart. (My plan sentence about "reversed after the date" turned out to be unnecessary.)
- **Money check** builds "money we should have" per account from documents (opening balances, receipts, money in, transfers, cash over/short, vendor payments, cash expenses, withdrawals, reimbursements, refunds) and compares it with the journal balance. A test damages a payment's amount behind the ledger's back and confirms the check shows the difference. Expenses paid personally by a partner are not cash and are left out of the cash lines.
- "Customers owe us" is the net balance of account 1200, so a customer's credit reduces it.
- The day summary takes `?day=`; the money check and trial balance take `?as_of=`; the cash book takes `?account=` and a period.

## M6c notes (aging and account reports)

- `customer_allocation` and `vendor_allocation` take an optional `as_of` date (leaves out later documents) and each FIFO debit state now carries its own date. Defaults change nothing for existing callers.
- Aging buckets are 0-30, 31-60, 61-90 and over 90 days, counted from the debt's own date to the report date. Credit (customer) and advance (vendor) are shown beside the buckets, never subtracted from them, so the buckets add up to the total due and total due less credit equals the 1200 (2100) balance, which a test checks on three dates.
- Over-limit uses the customer's net balance (due less credit) against the credit limit, the same rule as the customer list; highlight only, nothing is blocked.
- Monthly summary expenses are the journal's accounts whose code starts with 5 (heads, 5800 vendor discounts, 5900 cash short/over); the column is called "Sales less expenses", not profit. Default range is the last twelve months, at most sixty.
- Aging runs the FIFO per customer/vendor (a few queries each); fine at farm size, to be revisited only if a farm has thousands of parties.

## M6d notes (carry-over, income and expenses, cost per Box)
- `LeftoverStock` (app `reports`) is the one table reports own: one row per farm, month and item (eggs for egg grades, Bags plus cost per Bag for feed). Owner-only PUT, not a financial document, posts nothing; a re-entry replaces the row and writes a `leftover_stock.set` audit event with before and after. RLS and a same-farm composite key to the item.
- Eggs: stock left at month end is used oldest first by the next month's approved invoice lines of that item (invoice date, number, line order); value = line amount x share used x the invoice's discount share, rounded half-up once. Sales returns are not netted against it.
- Feed: adjusted feed expense = booked feed (the "Feed" head's account) - cost of Bags left + cost of Bags left last month. Suggested cost per Bag comes from the newest approved feed bills first.
- Income and expenses and cost per Box apply carry-over only for calendar months wholly inside the period; a part-month is taken as booked. Expenses shown gross of money returned on a head (the return is listed as income); cost per Box uses expenses net of it, as in the ledger.
- The M1/M2 open deviations remain open (farms_farmdomain RLS exemption; TRUNCATE for table owner on audit and journal tables; SECURITY DEFINER trigger functions; composite-FK check; lock order).

## M7a notes (roles, codes, HasPermission)
- Codes are in `apps/accounts/codes.py`. Owner holds every code; Admin holds every grantable code (today's rights, unchanged); a custom role holds what the Owner ticks, `codes & ASSIGNABLE` so an Owner-only code can never reach a person even if one were stored.
- **One addition to Appendix A: `users.view`** (grantable). 17.4 says Admin may list users but only the Owner changes them; Appendix A has no code for the list. Admin gets it, a custom role may be given it. `users.manage` stays Owner-only.
- `data.export` is held by the Owner only until M9 (17.4 "Export this farm's data: Owner"); the Owner may grant it to a custom role.
- `HasPermission(read_code, write=...)`: reads (GET, HEAD, OPTIONS) need the first code, any other method the second (the first when none is given). `HasAnyPermission` is used only for the approval queue. Codes are loaded once per request, so a role change shows on the person's next request; an inactive membership or an inactive custom role holds nothing.
- Route mapping choices the SRS leaves open: vendors, purchase items, customers, items, categories, expense heads and financial accounts are the "Lists" (`masters.view` / `masters.change`); customer, vendor statements are "statements" (`reports.view`); a financial account's statement is `cash.view`; form helpers (payment preview, returnable lines, last rates) need the create code; `partners/shares`, settle custody, partner statement are under the partners codes; profit allocation create/edit needs `partners.allocate_profit` (Owner only) so an Admin now gets 403 at the guard (before: the service refused).
- Carry-over entry: guard is `reports.carry_over_edit`; the service's `require_owner` stays as the second check.
- Approval queue (decision 4): lists pending documents of the types the person may view (`DOC_TYPE_VIEW_CODE`); a type with no listed code (the test-only probe) needs every view code. A test fails when a real document type has no code.
- `/api/auth/me/` returns `role_name` and `permissions`. The menu still follows the role for Owner and Admin; it follows codes from M7b, when custom roles can be created.
- Tables: `Role` and `RolePermission` are farm tables (RLS, `unique_farm_id` on `Role`, same-farm composite keys `RolePermission.role` and `Membership.custom_role`). Database checks: an Owner-only code cannot be stored; `custom_role` is set exactly when the role is `custom`.
- The M1/M2 open deviations remain open (farms_farmdomain RLS exemption; TRUNCATE for table owner on audit and journal tables; SECURITY DEFINER trigger functions; composite-FK check; lock order).

## M7b notes (people, roles, pickers)
- `PersonFarm` (platform table, on the explicit platform list beside `farms_farmdomain`) was pulled forward from M7c because the password-reset rule needs it: "does this person use another farm?" cannot be read from farm tables under row-level security. `Membership.save` is the only writer (active memberships only); migration 0004 backfills existing rows.
- Services live in `apps/accounts/services.py` and re-check `require_owner`; every change writes an audit event (`user.add`, `user.role_change`, `user.deactivate`, `user.reactivate`, `user.reset_password`, `user.transfer_ownership`, `user.partner_link`, `role.create`, `role.update`) with before and after; passwords never reach the audit log.
- Rules: usernames are 3 to 50 of `a-z 0-9 . _ -`, lower-cased, unique per farm. The Owner cannot be deactivated or reset here (ownership moves by transfer; own password by "Change my password", M7c). A role in use cannot be switched off. Deactivating or resetting a password ends that person's sessions for this farm (sessions carry `farm_id`; the scan is linear in live sessions, fine at this scale).
- `/api/auth/me/` answers 403 for a membership that is no longer active (before: a crash).
- Pickers (decision 3) are `/api/pickers/<kind>/`, table in `apps/core/pickers.py`, names and ids only (plus `kind` / `is_walk_in`), active rows only. The front end falls back to them when a full list answers 403 (`get` in `src/api.ts`); screens still show nothing the person has no right to see. A form needing a figure (customer balance) shows it blank for such a role.
- Menu: each item names the view or create code it needs; the approvals item shows for anyone holding any view code. `People` and `Roles` need `users.view`.
- The M1/M2 open deviations remain open (farms_farmdomain and now accounts_personfarm have no RLS by design; TRUNCATE for table owner on audit and journal tables; SECURITY DEFINER trigger functions; composite-FK check; lock order).

## M7c notes (invitations, join, switcher, change password)
- Invitation code: 16 characters from an alphabet without 0/O/1/I/L, shown as `XXXX-XXXX-XXXX-XXXX` (about 79 bits), hashed with SHA-256 (the code is random, so a plain hash is enough). Typed codes are forgiving about case, spaces and dashes. Shown once; the list shows state only (waiting, used, expired, revoked). An invitation never makes an Owner (database check).
- One answer for every bad code: wrong, used, revoked, expired, inactive custom role, unknown farm address, and the person's own farm all return "This invitation code is not valid." The only other messages come after a valid code (username taken, weak password, "You already have a login in that farm").
- New person: `POST /api/auth/join/` on the farm's own address (public, CSRF protected). Existing person: `POST /api/auth/accept-invitation/` while signed in; the farm is found from `FarmDomain`, the code is checked under THAT farm's context (`activated`), the membership and audit event are written there, and the code row is locked with `select_for_update` so two people cannot use it twice.
- Switcher `GET /api/auth/farms/` lists the person's farms from `PersonFarm`, current farm first, with each farm's first address; the page links to the other address (sessions are host-only) and shows only with two or more farms.
- Change my password revokes the person's other sessions in every farm (Django ties a session to the password hash) and keeps the current one.
- The sign-in lock (decision 5) and the unlimited guess rate on the join endpoint: the join and login endpoints get the failure counter in M7d.
- The M1/M2 open deviations remain open (farms_farmdomain and accounts_personfarm have no RLS by design; TRUNCATE for table owner on audit and journal tables; SECURITY DEFINER trigger functions; composite-FK check; lock order).

## M7d notes (sign-in lock)
- `SignInFailure` is a farm table (RLS), so a lock in Farm A never touches Farm B. Limits are settings (`SIGNIN_MAX_FAILURES` 5, `SIGNIN_WINDOW_MINUTES` 15); the lock is simply "the count in the window is at the limit", so it lifts by itself as failures age out (up to 15 minutes after the fifth failure).
- Counted per farm username (unknown names too, so a lock reveals nothing) and per address. While locked the password is not checked, the answer equals the wrong-password answer, and further attempts add no rows (a lock is not extended). A good sign-in clears that name's failures. Rows older than the window are deleted on the next failure.
- Address is `REMOTE_ADDR` only. Behind a proxy the proxy must supply the real client address as `REMOTE_ADDR`; reading `X-Forwarded-For` would let a caller choose the address that is counted. To be settled with deployment (M9).
- The lock start is audited once per cause (`signin.lockout`, by username or address, no secrets). Invitation codes use the same counter by address (`invitation.lockout`); only a wrong code counts, not a weak password or taken username.
- The M1/M2 open deviations remain open (farms_farmdomain and accounts_personfarm have no RLS by design; TRUNCATE for table owner on audit and journal tables; SECURITY DEFINER trigger functions; composite-FK check; lock order).

## M7e notes (support access, audit-log browser)
- `SupportAccessGrant` (platform table, on the explicit platform list with `farms_farmdomain` and `accounts_personfarm`) holds farm, granted by, start, end and early end. The Owner's switch (`/api/support/`, `users.manage`) allows 1 to 72 hours (default 24), one grant at a time; allow and end are audited in the farm's log. No new Owner-only code was added (Appendix A is closed); `users.manage` guards it.
- The operator holds no membership. Way in: on the platform address `POST /api/platform/support-token/` (operator session, farm must have an active grant) returns a signed 60-second token for one operator and one farm; on the farm's address `POST /api/auth/support-enter/` exchanges it for a session that carries `support_grant_id`. The operator's sign-in and "enter farm" screens are M9; the token exchange is tested at API level.
- While the grant is active (checked on every request, so ending it or its running out ends the session at once) the operator gets only the view codes and `users.view`, every request, including refused ones, is written to THIS farm's audit log (`support.request`, with operator, method and path), and every method but GET, HEAD and OPTIONS is refused with 403 (logout excepted). `/api/auth/me/` returns `role: "support"` and a `support` object, which the front end shows as a banner on every screen.
- Audit browser `GET /api/audit/` (`audit.view`, Owner and Admin by default): filters `from`, `to` (farm's time zone), `user` (farm username or operator login, or "system"), `q` (action, record, and the before and after text), `page`, `page_size` (at most 200). Operators show as "Support: <login>".
- The M1/M2 open deviations remain open (farms_farmdomain, accounts_personfarm and accounts_supportaccessgrant have no RLS by design; TRUNCATE for table owner on audit and journal tables; SECURITY DEFINER trigger functions; composite-FK check; lock order).

## M8a to M8c notes (subscription state, write guard, seats and features)
- Platform tables `subscriptions_subscription`, `subscriptions_farmusage` and `subscriptions_platformauditevent` carry a farm column and have no RLS, by design (added to the explicit list in `db_constraints.py` with `farms_farmdomain`, `accounts_personfarm`, `accounts_supportaccessgrant`). The platform audit log is append-only by trigger. M1/M2 open deviations stay open.
- State is computed from dates (`effective_state`); the stored column and `Farm.status` are written only by `apps/subscriptions/services.py`. An operator hold (`on_hold`) is not lifted by a payment: the operator lifts it.
- Write guard: every write route's `HasPermission` also checks the subscription (`guards_writes`); `require_member` and `require_owner` check it in the service. The Owner's support switch is the only open-when-read-only write route, so a suspended farm can still ask for help. A build test fails for a write route or a writing service with no guard.
- Sign-in: Suspended lets in Owner and Admin, Cancelled only the Owner, checked at sign-in and on every request. Joining a farm that is read-only is refused after the code is accepted (an invalid code gets the usual generic answer).
- Seats: active members (Owner included) plus waiting invitations; checked when adding, inviting, using an invitation and reactivating, under a lock on the farm's usage row. A smaller plan removes nobody. `FarmUsage.people` is refreshed by `Membership.save`.
- Features: `has_feature` reads the plan rows; no subscription means no features. Purchases off blocks writes only, so old records stay readable; custom roles off blocks creating or assigning roles, so existing roles keep working. Tests of M1 to M7 run on a roomier Trial (a test fixture, `generous_plans`); `tests/subscriptions` uses the SRS numbers as written.

## M8d and M8e notes (billing records, the Owner's page)
- Billing rows (`SubscriptionInvoice`, `SubscriptionPayment`) are append-only and have a farm column without RLS (on the explicit platform list). Because they cannot be `SELECT ... FOR UPDATE`d, the services take an advisory lock on the row id instead. Invoice numbers are `SINV-nnnnnn`, credit notes `SCN-nnnnnn`, from one sequence guarded by an advisory lock.
- A payment that settles an invoice in full applies it to the subscription once (a platform audit event `billing.invoice_applied` is the flag). A reversal does not shorten the paid period; the operator suspends or edits by hand. A credit note that settles an invoice does not extend the farm.
- The operator works in Django admin on the platform address in M8; the console screens stay M9. Subscription rows are read-only there; only actions (extend trial 14 or 30 days, suspend, lift a hold, cancel, update to today) change them, through the services.
- Owner page: `GET /api/subscription/`, `POST cancel/` (needs `confirm: true`) and `keep/`, guarded by the Owner-only code `subscription.manage` and open in every state. Cancel and keep are written to the farm's own audit log. `/api/auth/me/` carries `subscription: {state, banner}`; the banner follows SRS 18.2 (Trial days left; Past due money line for the Owner only; Suspended and Cancelled for everybody; a pending cancel for the Owner).

## M9a notes (provisioning)
- `provision_farm()` (apps/onboarding) is the only way a farm is created in production. One transaction: farm, address, Trial (signal), starter template and profile, Owner, and one audit line in the new farm's log and one in the platform log; any failure leaves nothing. A typed first password goes through the same validators as any password; a generated one is 16 characters without look-alikes and is shown once by the command (never stored in clear, never in a log).
- The Owner is created with `must_change_password`: sign-in works, but every route except `me`, change password, logout, csrf and farm info answers 403 `must_change_password` until a new password is set (the middleware, so no route can forget it). The screen shows only the change form until then.
- Addresses: one subdomain label, 3 to 40 characters, no leading or trailing dash, no double dash, not reserved (list in `apps/onboarding/addresses.py`, plus the platform host's own name). The suffix is `FARM_DOMAIN_SUFFIX` (default `localhost`); no farm domain is written anywhere else.
- Golden template: `apps/farms/golden_template.json` is generated from the starter data and reviewed; `template_problems(exact=...)` compares a farm to it (exact for a new farm, at-least for old ones); `manage.py check_template` runs it over every farm. Any later change to the starter data must change that file and ship a data migration (FR-L1).
- M1/M2 open deviations stay open.

## M9b/M9c notes (operator console)
- Console API is `/api/platform/` on the platform address only; sign-in has its own lock table (`PlatformSignInFailure`), same wrong-password answer for unknown names and locked names, 8-hour host-only session, CSRF required. Console code imports no business app (scan test) and every route works with no farm selected.
- The console screens are a separate lazy chunk (`frontend/src/console`) loaded only when the browser address is a platform host (`VITE_PLATFORM_HOSTS`, default `platform.localhost`). Farm screens never import it (test).
- Server errors (5xx) are counted by middleware (time, route, status only) for the health page until M10 monitoring.

## M9d-M9f notes (branding, go-live, import, domains, announcements, proxy)
- Branding lives on `FarmProfile` (display name, palette key, logo bytes + type + version) and `Farm.currency_label` (the Owner may change it; `fl_app` holds UPDATE on `farms_farm` through the general grant). The logo is PNG or JPEG only, checked by its first bytes, at most 200 KB; no image library was added (no re-encoding), so it is served with `nosniff`, a `sandbox` CSP and a version in the URL. SVG is refused.
- Six palettes (green, blue, teal, clay, purple, slate), each with light and dark tokens; `apps/farms/branding.py` computes WCAG contrast and a test holds every text pair of every palette to 4.5:1. No free colour pickers.
- `/me` and `/api/auth/farm/` carry the farm's branding; `farm` in `/me` and the report header are the display name when set. Amounts show the currency label (frontend `money()`); empty label = no prefix.
- Go-live checklist (`apps/onboarding/golive.py`): money (every active Farm Cash and bank account has an approved opening balance), partners, customers and vendors, trial balance Balanced. The Owner can mark the first three "not needed" (stored on `FarmProfile.golive_skipped`, audited); Balanced is always a fact. An empty ledger counts as Balanced and says so.
- CSV import (`csv_import.py`): check saves nothing (runs the real services in a rolled-back transaction), import is all or none; existing names are reported and left alone; opening balances become ordinary pending documents.
- Own domain: the Owner asks (plans with `own_domain`), the operator approves after checking DNS; approval adds a second `FarmDomain`. `DomainRequest` is a platform table with a farm column (listed as exempt from RLS). A plan without the feature answers 400, not 403, so the role matrix keeps one meaning for 403.
- `TRUSTED_PROXY_COUNT` (default 0): Nth address from the right of `X-Forwarded-For`; fewer entries or a bad address fall back to `REMOTE_ADDR`.
- Two-step sign-in (M9g) is NOT built: it needs a new package (`pyotp`) and no go-ahead was given. Recorded as not built.
- M1/M2 open deviations remain open.

## M9g: two-step sign-in (2026-12-28)

- Package `pyotp` 2.12.5 approved by the owner and pinned in `backend/requirements.txt` (D7).
- Table `accounts_twostep` is a platform table (one row per person, no farm column), so a person uses the same authenticator on every farm. The secret is stored as text; backup codes only as SHA-256 hashes. Not encrypted at rest: database access equals loss of the second factor. Revisit if the hosting plan needs it.
- Required for the Owner when `PlanFeature(two_step) = required_owner`. Enforced in `FarmMiddleware` (allowlist `TWO_STEP_ALLOWED`), not in each view, so no route can forget it.
- Lost device: operator runs `manage.py reset_two_step`; there is no self-service reset by design.
