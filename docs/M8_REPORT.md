# M8 report: subscriptions

Status (2026-12-24): **M8 complete** (two-step sign-in not built: it needs a package and is waiting for a decision, see PLAN 12 item 12). Phases M8a to M8f are in one commit because their changes share files.

Acceptance (SRS section 23): "State table tested row by row." Met: `tests/subscriptions/test_states.py` runs every state against every event (25 rows, hand typed) and `test_guards.py` runs every state against Owner, Admin and a custom role for sign-in, view, print, create, approve and add person.

## Final gate (M8f)

| Check | Result |
|---|---|
| Full backend run, restricted login | 657 passed, 2 test-only failures (a helper that reused a paid period; a cached `.json()` in an old test), both fixed and re-run with their files: **659 tests green** (41 min 2 s for the full run) |
| `ruff check`, `ruff format --check`, `mypy` | clean (235 files) |
| `makemigrations --check`, `setup_db_roles --grants-only`, `check_rls` | clean |
| Front end: `tsc`, `vitest`, `vite build` | clean, 77 tests passed, build OK |
| Secrets | none committed |

## What M8 built

- **M8a state machine:** plans and plan features as rows (SRS 18.1 numbers), `Subscription`, `FarmUsage`, append-only `PlatformAuditEvent`. State is computed from dates (`effective_state`), so a farm is read-only the moment it must be; `evaluate` writes it back. Every farm starts a 30-day Trial in the transaction that creates it. `Farm.status` has one writer.
- **M8b write guard and sign-in:** every write route's `HasPermission` also checks the subscription; `require_member` and `require_owner` check it in the service. Suspended: Owner and Admin sign in; Cancelled: Owner only. Reading, printing, trial balance stay open. A build test fails for any write route or writing service with no guard. Only the Owner's support switch and cancel and keep work in every state.
- **M8c seats and features:** people limit (Owner counted, waiting invitations hold a seat, reactivation needs a seat, a smaller plan removes nobody); purchases and custom roles switched by plan rows; `/me` tells the screens what the plan includes.
- **M8d billing:** append-only invoices, credit notes, payments and reversals; amount paid added up from rows; a full payment moves Suspended or Past due to Active once per invoice; operator pages in Django admin; overdue list.
- **M8e Owner page and banner:** Subscription page (plan, people, invoices, payments), cancel with confirm and keep, banner on every screen per state and role, greyed "New" links when read-only.

## Open items

- Two-step sign-in: waiting for your decision on the `pyotp` package.
- The daily state update (`evaluate_all`) needs a scheduler: M10. Until then the guard is still right because it reads dates, only the stored column and `Farm.status` lag.
- Export in every state (22.4) needs per-farm export itself: M10; the write guard never applies to reads.
- Operator console screens: M9.
- M1/M2 deviations remain open in `docs/DECISIONS.md`; the subscription tables with a farm column (`subscriptions_subscription`, `farmusage`, `platformauditevent`, invoice, payment) are on the explicit platform list without RLS by design.
