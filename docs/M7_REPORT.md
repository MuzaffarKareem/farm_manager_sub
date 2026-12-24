# M7 report: users and permissions

Status (2026-12-24): **M7 complete.** Committed and pushed phase by phase (M7a to M7f) on `phase-1-foundation-tenancy`.

Acceptance (SRS section 23): "Matrix test and tests of 22.4 pass." Met for the M7 part of 22.4 (role-by-route matrix, only the Owner approves, one Owner per farm, custom role can never hold Owner permissions, Owner cannot reset a multi-farm person's password, invitation flow, support grant read-only, time-limited and logged in the farm's log). The subscription rows of 22.4 (state table, suspended farm read-only, seat limit, feature flags) belong to M8.

## Final gate (M7f)

| Check | Result |
|---|---|
| Full backend run, restricted login | **543 passed** (26 min 23 s) |
| `ruff check`, `ruff format --check`, `mypy` | clean (216 files) |
| `makemigrations --check`, `setup_db_roles --grants-only`, `check_rls` | clean |
| Front end: `tsc`, `vitest`, `vite build` | clean, 72 tests passed (8 files), build OK |
| Secrets | `.env`, `.localdb`, `.venv` git-ignored; nothing secret committed |

## What M7 built

- **M7a roles and codes:** permission codes by module, the closed Owner-only list, custom roles, `HasPermission` on every route (101), matrix test over about 15 roles.
- **M7b people:** farm usernames, `PersonFarm`, add, change role, deactivate (ends sessions), reset password (single-farm people only), transfer ownership, partner link, pickers so a clerk can fill forms without seeing master lists. People and Roles screens.
- **M7c invitations:** hashed one-use codes with 7-day expiry, join page, join a second farm, farm switcher, change my password.
- **M7d sign-in lock:** five wrong tries in 15 minutes lock a name and an address; one audit event per lock; invitation codes are locked the same way.
- **M7e support and audit:** Owner allows read-only support for 1 to 72 hours; the operator's request is signed, one minute, one farm; every operator request is written to the farm's own audit log; banner on every screen. Audit-log browser with date, user and text filters and paging.
- **M7f:** isolation sweep gains the people, roles, invitations, support, audit and picker routes (with a control that Farm A does see them); one-Owner-per-farm database test (ORM and raw SQL); this report.

## Open items

- Two-step sign-in is not built (decision: deferred to M8 with the package question).
- Operator sign-in and "enter a farm" screens are M9; the token exchange is tested at API level.
- M1/M2 deviations remain open in `docs/DECISIONS.md`: `farms_farmdomain`, `accounts_personfarm` and `accounts_supportaccessgrant` have no RLS by design; TRUNCATE allowed for the table owner on audit and journal tables; SECURITY DEFINER trigger functions; composite-FK check; lock order in `locking.py`.
