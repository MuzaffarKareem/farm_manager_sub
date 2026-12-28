# M9 report: onboarding, platform console, import, branding, go-live

Status (2026-12-28): **M9 complete, including M9g (two-step sign-in)**, added after the owner approved the `pyotp` package. Phases M9a to M9f are in commits `0a9b40a`, `dde5930`, `597676a`; M9g follows in its own commit.

Acceptance (SRS section 23): "Template equals seeded data; a new farm reaches Balanced; two farms look different." Met:

- **Template equals seeded data:** `tests/onboarding/test_provisioning.py` compares a newly provisioned farm with `apps/farms/golden_template.json` exactly and every existing farm at-least (`manage.py check_template` does the same over all farms).
- **A new farm reaches Balanced:** `tests/onboarding/test_golive_import.py::test_a_new_farm_reaches_balanced_using_only_the_checklist_steps` provisions a farm, changes the first password, and uses only the checklist steps (opening balances for Farm Cash and a bank, a partner, customers and vendors by CSV with opening balances, approved by the Owner); all four steps turn green and the trial balance is Balanced with real postings.
- **Two farms look different:** `tests/branding/test_branding.py::test_two_farms_look_different_and_never_show_each_others` (name, logo, palette, currency label on the sign-in data, `/me`, report header and logo; neither farm's data contains a word of the other's).

## Final gate

| Check | Result |
|---|---|
| Full backend run, restricted login (taken after the M10a to M10e code was in) | **836 passed** (1 h 52 min on a busy machine); the operator-command test added afterwards also passes |
| `ruff check`, `ruff format`, `mypy` | clean (285 files) |
| `makemigrations --check`, `setup_db_roles --grants-only`, `check_rls`, `check_template` | clean |
| Front end: `tsc`, `vitest`, `vite build` | clean, 96 tests passed, build OK |
| Secrets | none committed |

## What M9 built

- **M9a provisioning:** `provision_farm()` in one transaction (farm, address, Trial, starter template and profile, Owner with a first password they must replace, audit in the farm's log and the platform log); address rules and reserved names; `manage.py provision_farm` (generated password shown once); golden template and `check_template`; the first-password block is in the middleware so no route can forget it.
- **M9b operator sign-in and console API:** `/api/platform/` on the platform address only; own lock table, same answer for wrong and unknown names, 8-hour host-only session, CSRF; farms (list, search, create, extend trial, suspend, reactivate, cancel), plans editor, billing (invoices, payments, credit notes, reversals, overdue), support requests, announcements, platform log (filters, paging), health, server-error counter. FR-PL1: a scan test shows the console imports no business app and every route works with no farm set.
- **M9c console screens:** a separate lazy chunk loaded only on a platform address; farm screens never import it (test).
- **M9d branding:** display name, six palettes (contrast checked at 4.5:1 for every text pair, light and dark), PNG or JPEG logo up to 200 KB, currency label on amounts, the Owner's "Name, logo and colours" screen; scan tests for FR-BR3 (no platform words on farm screens) and FR-BR4 (nothing hard-coded).
- **M9e go-live checklist and CSV import:** four steps worked out from the farm's data (the Owner may mark the first three "not needed"); import of customers, vendors and purchase items, check first then all or nothing, through the existing services, formula characters stripped from text cells, opening balances as ordinary pending documents.
- **M9f:** `TRUSTED_PROXY_COUNT` (forged `X-Forwarded-For` ignored); own-domain request by the Owner and approval by the operator, with `ALLOWED_HOSTS` that follows the farm addresses in the database; announcements as lines on the farm's screens; console tabs for domains and announcements.
- **Front end:** a new look (green design system, mobile menu, tables that scroll, dark theme) made by a second session.

- **M9g two-step sign-in (FR-U-11):** `pyotp` 2.12.5 added with the owner's yes. Authenticator app (6-digit time codes, one step of drift, a used code is never accepted twice) or one of eight single-use backup codes (stored only as hashes); set-up is confirmed with one valid code before it switches on; turning it off needs the password and a code. Asked for only after the password is right and a wrong code counts toward the same sign-in lock. Required for the Owner when the plan's `two_step` feature is `required_owner` (Standard, Business): until set up, every route but `me`, set-up and sign-out answers 403 `two_step_required`, and the Owner cannot turn it off. Operators can set it up under "My sign-in" in the console and then need it to sign in. A person who loses phone and backup codes: `manage.py reset_two_step` (farm address and username, or `--operator`), written to the platform log. The secret is stored in the database as text (not encrypted); protect the database and its backups. No QR code is drawn (no image library added): the person types the key. Tests: `tests/twostep/` (9), `pages/m9g.test.tsx` (3).

## Open items

- The daily state update (`evaluate_all`), per-farm export, backups, throttling and monitoring are M10.
- A reversal of a subscription payment does not shorten the paid period (the operator edits by hand).
- Logo files are not re-encoded (no image library); they are served with `nosniff` and a sandbox CSP.
- A new farm's own domain still needs DNS and a certificate set up by the operator outside the app.
- M1/M2 deviations remain open in `docs/DECISIONS.md`; `console_announcement`, `console_domainrequest` and the M8 subscription tables with a farm column are on the explicit platform list without RLS by design.
