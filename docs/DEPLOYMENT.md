# Deployment guide

Written for the person who runs the service. It lists what must be set, what must be scheduled and what must be checked before a farm is told "go". Nothing here has been run on a real host yet: hosting is chosen by the owner (SRS 19.4), so every step below is a checklist, not a record.

## 1. What runs

| Part | How |
|---|---|
| Database | PostgreSQL 16, two logins: `fl_owner` (migrations only) and `fl_app` (the web app; restricted, owns nothing) |
| Web app | `gunicorn config.wsgi` (or `waitress` on Windows) behind a reverse proxy that ends HTTPS |
| Front end | `npm run build` in `frontend/`, served as files by the proxy; `/api/` goes to the web app |
| Scheduler | one daily job (section 4) |

## 2. Settings (environment, never committed)

| Name | Meaning |
|---|---|
| `DJANGO_SECRET_KEY` | long random value, different per environment |
| `DJANGO_ALLOWED_HOSTS` | the platform address and the wildcard of farm addresses; own domains are added from the database after the operator approves them |
| `DATABASE_URL`, `OWNER_DATABASE_URL` | app login and owner login |
| `FARM_DOMAIN_SUFFIX` | the shared suffix of farm addresses, for example `farms.example.com` |
| `VITE_PLATFORM_HOSTS` | build-time list of platform addresses |
| `TRUSTED_PROXY_COUNT` | number of proxies in front of the app (`1` behind one nginx); `0` makes the app ignore `X-Forwarded-For` |
| `THROTTLE_USER_RATE`, `THROTTLE_ADDRESS_RATE` | defaults `600/min`, `1200/min` |
| `CACHE_URL` | **required with more than one worker**: a shared cache (for example `redis://...`) so throttle counts are shared; without it each worker counts alone |
| `LEGAL_DIR` | folder with `terms.txt` and `privacy.txt` (default `backend/legal`) |

HTTPS only: secure cookies are on when `DEBUG` is off. Set the proxy to send `Strict-Transport-Security`.

## 3. First deployment

1. Create the database and both logins (`setup_db_roles`), then `migrate` as `fl_owner`, then `setup_db_roles --grants-only`.
2. `check_rls` must print "Every farm table has RLS and a policy".
3. `manage.py create_operator <login>` asks for the operator's password on the terminal (not on the command line).
4. `provision_farm` for the first farm; the generated password is shown once.
5. Put the real texts in `backend/legal/terms.txt` and `privacy.txt` (they must come from the operator and a lawyer, not from the developer).

## 4. Scheduled jobs

| Job | Command | When |
|---|---|---|
| Subscription states and renewal bills | `python manage.py evaluate_subscriptions` | daily |
| Backup | `pg_dump -Fc farm_ledger > dump`, then `python manage.py record_backup --file dump --note "<where copied>"` | daily |

The health page of the console shows the last backup and warns after 36 hours.

## 5. Backups and restore (SRS 19.5)

- Keep daily dumps for 14 days and weekly dumps for 8 weeks, in a second place that is not on the database host.
- **Restore test** (do it before launch and every quarter): restore the newest dump into a scratch database, run `check_rls` and `check_template` against it, and compare one farm's trial balance with that farm's export (`/api/export/`). Never restore over live data without the owner's yes and a fresh dump taken first.
- Restoring one farm: restore to a scratch database, take that farm's per-farm export, hand it to the Owner. Replacing live rows is a planned operation, never a button.

## 6. Monitoring

- Health check URL `/health/` (no farm, no data): point the uptime monitor at it.
- Console "Health" page: server errors in the last 24 hours (stored without request bodies or passwords), failed operator sign-ins, last backup, farms by state, open support grants.
- Alert on: uptime check failing, a backup older than 36 hours, server errors above the usual.

## 7. Attack checklist (tick each before launch; all are tested unless marked)

| Check | Where it is covered |
|---|---|
| A signed-in person of farm A cannot read or write any row of farm B, by URL, id or body | `tests/isolation/` (all of SRS 22.3) |
| Row-level security holds even if application code forgets the farm | `tests/isolation/test_rls*`; `check_rls` |
| Forged `X-Forwarded-For` cannot dodge a lock or a throttle | `tests/onboarding/test_m9f.py`, `test_throttle.py` |
| Sign-in guessing is locked per name and per address, same answer for unknown names | `tests/accounts`, `tests/console` |
| Throttle returns 429 over the ceiling, health check never throttled | `tests/onboarding/test_throttle.py` |
| Spreadsheet formulas in exported or imported text are defused | `tests/onboarding/test_export.py`, `test_golive_import.py` |
| Export holds only the farm's rows and never a password hash | `tests/onboarding/test_export.py` |
| Uploaded logo is checked by its bytes, size-limited, served `nosniff` with a sandbox CSP | `tests/branding` |
| Terms and privacy text is served as plain JSON text and shown as text | `tests/onboarding/test_export.py` |
| Operator console shares no code path with farm data | `tests/console` (FR-PL1 scan) |
| `/admin/` is on the platform address only | `tests/isolation/test_http.py` |
| Secrets not in git | `git ls-files` shows only `backend/.env.example` |
| Two-step sign-in: code needed after password, replay refused, Owner forced on required plans | `tests/twostep/` |
| HTTPS, HSTS, cookie flags, proxy headers | **manual**: check on the real host |
| Load test with 20 farms | **not yet run**: `backend/scripts/load_test.py` is written (reads only; needs 20 disposable test farms with one test user); run it against the real host and record the numbers |
| Dependency audit (`pip-audit`, `npm audit`) | **manual before launch** |
