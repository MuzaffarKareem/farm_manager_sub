# M11: the billing cycle (plan)

The SRS ends at M10. The owner started M11 as the back-end work the front-end design needs (2026-12-30).
It stays inside SRS 18: invoices are never edited, billing never touches a farm ledger, payments are
still entered by hand (FR-B6).

| Step | What | Safe default |
|---|---|---|
| M11a | A price per plan; one platform settings row (lead days, currency, how to pay, seller); the daily job issues the renewal invoice `lead days` before the paid period ends | No price, no automatic invoice |
| M11b | The Owner chooses or changes the plan. A paid farm gets it on its next bill; a trial, lapsed or cancelled farm is billed at once. A plan too small for the people in the farm is refused | Nothing is charged; a bill is only a record |
| M11c | Printable subscription invoice and "How to pay" on the Subscription page; price and settings screens in the console | Empty until the operator fills them |
| M11d | The Owner's banner names an open bill and its due date; refusals carry a `code` | |

Rules
- The daily job skips a farm that has any open bill, a pending cancellation, an operator hold, no
  price, or is cancelled. Running it twice issues one bill.
- A plan change with an unpaid, never-paid-on open bill credits that bill in full and issues a new one.
  With money already paid on it, the change is refused and the operator handles it.
- The plan switches when its bill is paid (existing `record_payment`). No automatic proration.

Left out, needing the owner
- Deleting a farm on request (FR-B4): needs the waiting period (D11) and a script that switches off the
  append-only protection. Not built until both are agreed.
- E-mail reminders (D12: no sender yet) and a payment gateway (D10).
