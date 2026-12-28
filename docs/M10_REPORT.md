# M10 report: launch

Status (2026-12-28): **built and tested in the code; not launched.** Items that need a real host or the owner's decisions are listed as open. Full backend run: 836 passed (see `docs/M9_REPORT.md` for the combined gate).

| SRS 23 item | State |
|---|---|
| Per-farm export | Done. `GET /api/export/` (`data.export`: Owner, grantable): zip with one CSV per farm table, `data.json`, trial balance, balances, logo, README. Works in every subscription state; only the farm's rows; no password hashes, locks or keys; spreadsheet formulas defused; audited (`export.created`). `tests/onboarding/test_export.py` |
| Restore tool | Procedure in `docs/DEPLOYMENT.md` section 5 (restore to scratch, check RLS and template, compare a farm's export). No "restore" button by design. Not rehearsed on a real dump yet |
| Throttling | Done. Per signed-in person (default 600/min) and per address (1200/min), real address behind proxies, shared cache setting for several workers, health check exempt. `tests/onboarding/test_throttle.py` |
| Monitoring | Health page shows server errors, failed operator sign-ins, last backup (`record_backup` command, warns after 36 h), farms by state. `/health/` for the uptime monitor. Alerts themselves must be set up on the host |
| Daily subscription update | `manage.py evaluate_subscriptions`, to be scheduled daily |
| Attack checklist | `docs/DEPLOYMENT.md` section 7, each row tied to a test or marked manual |
| Terms and privacy pages | Mechanism done: files in `backend/legal/` shown on the sign-in page as plain text. **The texts themselves are not written**: they must come from the owner and a lawyer |
| 20-farm load test | Script written (`backend/scripts/load_test.py`, reads only). **Not run**: needs a real host and 20 disposable farms |
| Deployment guide | `docs/DEPLOYMENT.md` |
| Hosting plan checked | **Open**: hosting is the owner's decision |
| Operator account | `manage.py create_operator <login>` (password asked on the terminal) |

## Needs the owner

1. Hosting choice, then run the deployment checklist, the load test and a restore rehearsal there.
2. Write the terms and privacy texts.
3. Tell farms and operators how to use two-step sign-in, and keep the lost-phone procedure (`reset_two_step`) behind a real identity check.
4. A shared cache (for example Redis) if more than one worker runs.
5. Dependency audit (`pip-audit`, `npm audit`) before launch.
