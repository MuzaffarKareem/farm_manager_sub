# Front-end design (DESIGN_FRONTEND_SUBSCRIPTION.md): what is built and what is not

Compared with the app as it stood at commit 0273f91. Built in this step: gates (`lib/gates.tsx`), banner rules,
state badge, seat meter, empty state, named confirm dialog (`lib/parts.tsx`), write buttons disabled with a reason
on a read-only farm, Subscription page upgrade, context reload after a refused action or tab focus.

## Already matched the design
Farm name/logo/palette from the farm context (server sends tested palettes, contrast tested in the backend),
drawer menu and 44 px targets on phones, themes, permission-filtered menu, plan-feature filtering, two-step
sign-in, support banner, farm switcher links, per-farm export, console on its own address.

## Differences left, for the owner
| Design | Built | Note |
|---|---|---|
| Three builds (farm, console, site) | One bundle; console is a lazy chunk, only used on the platform address | Splitting is packaging work |
| Landing page and self-service sign-up, first-run wizard | None | SRS lists sign-up as "later" |
| Change-plan panel, invoice print page, "How to pay" text | Operator changes plans; invoices listed only | Needs a back-end step |
| People: seat meter, invite panel, role preview | Existing People/Roles screens | Restyle later |
| Settings tabs (Security: sessions, sign out everywhere) | Branding page only | No session list on the server |
| Locked menu items for the Owner ("Not in your plan") | Items hidden | |
| Bottom bar on phones, `/api/context/` name, error `code` field | Drawer menu; `/api/auth/me/`; text only | Client already reads `code` when sent |
| Playwright end-to-end, axe checks, 250 KB budget | vitest only; main chunk 124 KB gzipped (inside budget) | |
