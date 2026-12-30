# M11 report: the billing cycle

Plan: `M11_PLAN.md`. Front-end design gaps before this step: `M11_FRONTEND_REPORT.md`.

## Built
- A price per plan and one settings row (lead days, currency label, how to pay, name and details on bills),
  edited in the console.
- `evaluate_subscriptions` also issues renewal bills (default 7 days before the paid period ends).
- The Owner chooses a plan (`POST /api/subscription/plan/`); "How to pay" and a printable bill.
- The Owner's banner names an open bill; a read-only refusal carries `code: farm_read_only`.
- Migration `subscriptions.0004_billing_cycle` (additive columns and one table).

## To switch it on
Set a price on each paid plan and fill in the billing settings. Until then no bill is made and the
Owner sees no plan cards. The daily scheduled task is the same command as before (DEPLOYMENT.md).

## Not built
Deleting a farm on request (needs the waiting period, D11, and a script that switches off the
append-only protection), e-mail reminders (D12), payment gateway (D10), automatic proration.
