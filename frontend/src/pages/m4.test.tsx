import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import { MENU } from "../App";
import type { Me } from "../api";
import ApprovalQueue from "./ApprovalQueue";
import CashBank from "./CashBank";
import CashCount, { countedCents } from "./CashCount";
import Expenses from "./Expenses";
import InvoiceEdit from "./InvoiceEdit";
import MoneyIn from "./MoneyIn";
import PartnerDetail from "./PartnerDetail";
import Partners from "./Partners";
import Payments from "./Payments";
import ProfitShares, { sumCents } from "./ProfitShares";

afterEach(() => vi.restoreAllMocks());

const owner: Me = { farm_username: "boss", role: "owner", farm: "Farm A", address: "", phone: "" };
const admin: Me = { ...owner, role: "admin" };

const acct = (id: number, name: string, kind: string, balance: string, partner_id: number | null = null) => ({
  id, name, kind, partner_id, holds_cash: kind !== "custody", is_active: true, balance, negative: Number(balance) < 0,
});
const PARTNER = {
  id: 7, name: "Bilal", phone: "", is_active: true, custody_account_id: 3,
  balances: { custody: "-250.00", payable: "40.00", profit: "-10.00" },
  flags: { custody_negative: true, payable_negative: false, profit_negative: true },
};
const DATA: Record<string, unknown> = {
  "/api/cash/accounts/": [
    acct(1, "Farm Cash", "farm_cash", "1000.00"), acct(2, "HBL", "bank", "500.00"),
    acct(3, "Custody: Bilal", "custody", "-250.00", 7),
  ],
  "/api/cash/transfers/": { rows: [{ id: 1, number: "TRF-1", doc_date: "2026-11-05", status: "pending", memo: "", summary: "10.00 from Farm Cash to HBL", amount: "10.00" }], count: 1, total: "10.00" },
  "/api/cash/counts/": [],
  "/api/expenses/heads/": [{ id: 1, name: "Feed", code: "5010", is_active: true }, { id: 2, name: "Repairs", code: "5060", is_active: false }],
  "/api/expenses/expenses/": { rows: [], count: 0, total: "0.00" },
  "/api/expenses/money-in/": { rows: [], count: 0, total: "0.00" },
  "/api/expenses/totals/": { rows: [{ head_id: 1, head: "Feed", total: "75.50" }], total: "75.50" },
  "/api/partners/": { rows: [PARTNER], flagged: 1 },
  "/api/partners/7/": PARTNER,
  "/api/partners/withdrawals/": { rows: [], count: 0, total: "0.00" },
  "/api/partners/allocations/": { rows: [], count: 0, total: "0.00" },
  "/api/partners/shares/": { schedule: [] },
  "/api/expenses/reimbursements/": { rows: [], count: 0, total: "0.00" },
  "/api/masters/customers/": [],
  "/api/payments/": { rows: [{ id: 4, number: "PAY-4", doc_date: "2026-11-05", status: "pending", customer: "Ali", financial_account: "Farm Cash", amount: "5.00" }], count: 1, total: "5.00" },
  "/api/approvals/queue/": [{ doc_type: "EXP", id: 3, number: "EXP-3", doc_date: "2026-11-05", memo: "", summary: "Feed: 75.50 from Farm Cash", created_by: "adm" }],
  "/api/sales/invoices/5/": {
    id: 5, number: "INV-5", doc_date: "2026-11-05", status: "pending", memo: "", customer_id: 1, discount: "0.00",
    lines: [{ item_id: 10, rate: "4000.00", parts: { box: 1, tray: 6 } }],
    payments: [
      { id: 8, number: "PAY-8", status: "pending", amount: "100.00", financial_account_id: 1, financial_account: "Farm Cash" },
      { id: 9, number: "PAY-9", status: "approved", amount: "50.00", financial_account_id: 1, financial_account: "Farm Cash" },
    ],
  },
};
DATA["/api/masters/customers/"] = [{ id: 1, name: "Ali", phone: "", is_active: true, is_walk_in: false, balance: "0.00", credit: "0.00", over_limit: false }];
DATA["/api/masters/items/"] = [{ id: 10, name: "L1", kind: "egg", default_box_rate: "4000.00", is_active: true }];
DATA["/api/sales/last-rates/"] = {};

interface Sent { url: string; method: string; headers: Record<string, string>; body: Record<string, unknown> }
function mockFetch(sent: Sent[] = [], answer: unknown = { number: "X-1", status: "pending" }) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method && init.method !== "GET") {
      sent.push({ url, method: init.method, headers: init.headers as Record<string, string>, body: JSON.parse((init.body as string) ?? "{}") });
      return new Response(JSON.stringify(answer), { status: 201 });
    }
    const path = url.split("?")[0];
    return new Response(JSON.stringify(DATA[path] ?? {}), { status: path in DATA ? 200 : 404 });
  }));
  return sent;
}

function wrap(ui: React.ReactElement, at = "/") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[at]}>{ui}</MemoryRouter></QueryClientProvider>);
}

test("the menu has every M4 page", () => {
  const labels = MENU.map((m) => m.label);
  for (const l of ["Cash & bank", "Expenses", "Money in", "Partners", "Profit & shares"]) expect(labels).toContain(l);
});

test("cash and bank shows balances, flags a negative custody, and a transfer posts with a key and approve_now for the Owner", async () => {
  const sent = mockFetch();
  wrap(<CashBank me={owner} />);
  expect(await screen.findByText("Farm owes partner")).toBeInTheDocument();
  expect(screen.getAllByText("1,000.00").length).toBeGreaterThan(0);
  expect(screen.getByText(/10.00 from Farm Cash to HBL/)).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText("From"), "1");
  await userEvent.selectOptions(screen.getByLabelText("To"), "2");
  const save = screen.getByRole("button", { name: "Save transfer" });
  expect(save).toBeDisabled(); // no amount yet
  await userEvent.type(screen.getByLabelText("Amount"), "40");
  await userEvent.click(save);
  await screen.findByRole("status");
  expect(sent[0].url).toBe("/api/cash/transfers/");
  expect(sent[0].headers["Idempotency-Key"]).toBeTruthy();
  expect(sent[0].body).toMatchObject({ from_account_id: 1, to_account_id: 2, amount: "40", approve_now: true });
});

test("an Admin never sends approve_now and has no Approve-now box", async () => {
  const sent = mockFetch();
  wrap(<CashBank me={admin} />);
  await screen.findByText("Farm owes partner");
  expect(screen.queryByLabelText("Approve now")).toBeNull();
  await userEvent.selectOptions(screen.getByLabelText("From"), "1");
  await userEvent.selectOptions(screen.getByLabelText("To"), "2");
  await userEvent.type(screen.getByLabelText("Amount"), "1");
  await userEvent.click(screen.getByRole("button", { name: "Save transfer" }));
  await waitFor(() => expect(sent.length).toBe(1));
  expect(sent[0].body.approve_now).toBeUndefined();
});

test("the server's overdraft message is shown", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") return new Response(JSON.stringify({ detail: "Farm Cash holds 0.00" }), { status: 409 });
    return new Response(JSON.stringify(DATA[url.split("?")[0]] ?? {}), { status: 200 });
  }));
  wrap(<CashBank me={owner} />);
  await screen.findByText("Farm owes partner");
  await userEvent.selectOptions(screen.getByLabelText("From"), "1");
  await userEvent.selectOptions(screen.getByLabelText("To"), "2");
  await userEvent.type(screen.getByLabelText("Amount"), "9999");
  await userEvent.click(screen.getByRole("button", { name: "Save transfer" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Farm Cash holds 0.00");
});

test("cash count totals are exact and the difference against the books is shown", async () => {
  expect(countedCents({ 5000: "2", 1000: "1", 10: "3" }, "45.50")).toBe(1107550);
  expect(countedCents({ 100: "x" }, "")).toBeNull();
  expect(countedCents({}, "1.234")).toBeNull();
  mockFetch();
  wrap(<CashCount me={owner} />);
  await screen.findByText("1,000.00"); // the books figure
  await userEvent.type(screen.getByLabelText("500 notes"), "2");
  await userEvent.type(screen.getByLabelText("Coins (amount)"), "10.50");
  expect(screen.getByText("1,010.50")).toBeInTheDocument(); // counted
  expect(screen.getByText("10.50", { selector: "strong" })).toBeInTheDocument(); // difference
});

test("an expense has the three paid-from choices and a partner who paid personally is sent as such", async () => {
  const sent = mockFetch();
  wrap(<Expenses me={owner} />);
  const paid = await screen.findByLabelText("Paid from");
  await waitFor(() => expect(within(paid).getAllByRole("option").length).toBeGreaterThan(4));
  const names = within(paid).getAllByRole("option").map((o) => o.textContent);
  expect(names).toEqual(expect.arrayContaining(["Farm Cash", "HBL", "Custody: Bilal", "Paid personally by Bilal"]));
  await userEvent.selectOptions(screen.getByLabelText("Head"), "1");
  await userEvent.selectOptions(paid, "p:7");
  await userEvent.type(screen.getAllByLabelText("Amount")[0], "75.50");
  await userEvent.click(screen.getByRole("button", { name: "Save expense" }));
  await waitFor(() => expect(sent.length).toBe(1));
  expect(sent[0].body).toMatchObject({ paid_by_partner_id: 7, amount: "75.50", head_id: 1 });
  expect(sent[0].body.financial_account_id).toBeUndefined();
  expect(screen.getByLabelText("Totals by head")).toHaveTextContent("75.50");
});

test("money in needs a note before it can be saved", async () => {
  mockFetch();
  wrap(<MoneyIn me={owner} />);
  await screen.findByRole("option", { name: "Feed" });
  await userEvent.selectOptions(screen.getByLabelText("Into"), "1");
  await userEvent.type(screen.getByLabelText("Amount"), "5");
  const save = screen.getByRole("button", { name: "Save money in" });
  expect(save).toBeDisabled();
  await userEvent.type(screen.getByLabelText("Where from (required)"), "sold sacks");
  expect(save).toBeEnabled();
});

test("partners shows three separate balances with red flags", async () => {
  mockFetch();
  wrap(<Partners me={owner} />);
  expect(await screen.findByText("1 partner(s) have a red flag below.")).toBeInTheDocument();
  expect(screen.getByText("Farm owes partner")).toBeInTheDocument();
  expect(screen.getByText("Over-drawn")).toBeInTheDocument();
  expect(screen.queryByText("Overpaid")).toBeNull(); // payable is positive: no flag
});

test("settle custody appears only for a negative custody and posts the chosen source", async () => {
  const sent = mockFetch([], { number: "TRF-2", status: "approved" });
  wrap(
    <Routes><Route path="/partners/:id" element={<PartnerDetail me={owner} />} /></Routes>, "/partners/7");
  await screen.findByText(/the farm owes Bilal 250.00/);
  await waitFor(() => expect(within(screen.getByLabelText("Pay from")).getAllByRole("option").length).toBeGreaterThan(1));
  await userEvent.selectOptions(screen.getByLabelText("Pay from"), "1");
  await userEvent.click(screen.getByRole("button", { name: "Settle custody" }));
  await screen.findByText(/custody settled/);
  expect(sent[0].url).toBe("/api/partners/7/settle-custody/");
  expect(sent[0].body).toMatchObject({ from_account_id: 1, approve_now: true });
});

test("only the Owner gets the profit allocation form, and share percents must total 100", async () => {
  expect(sumCents(["60", "40"])).toBe(10000);
  expect(sumCents(["60.5", "x"])).toBeNull();
  mockFetch();
  const first = wrap(<ProfitShares me={admin} />);
  expect(await screen.findByText("Only the Owner enters a profit allocation.")).toBeInTheDocument();
  first.unmount();
  wrap(<ProfitShares me={owner} />);
  await screen.findByRole("button", { name: "Suggest split" });
  const save = screen.getByRole("button", { name: "Save shares" });
  expect(save).toBeDisabled();
  await userEvent.type(await screen.findByLabelText("Bilal %"), "100");
  expect(save).toBeEnabled();
});

test("the approval queue shows what each document is", async () => {
  mockFetch();
  wrap(<ApprovalQueue me={owner} />);
  expect(await screen.findByText("Feed: 75.50 from Farm Cash")).toBeInTheDocument();
});

test("the payment picker offers a partner's custody account", async () => {
  mockFetch();
  wrap(<Payments />);
  expect(await screen.findByRole("option", { name: "Custody: Bilal (partner holds it)" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Edit" })).toBeInTheDocument(); // the pending payment can be edited
});

test("editing a pending invoice fills the form, keeps approved payments read-only, and saves with PATCH", async () => {
  const sent = mockFetch([], { id: 5, number: "INV-5", status: "pending" });
  wrap(<Routes><Route path="/invoices/:id/edit" element={<InvoiceEdit me={admin} />} /></Routes>, "/invoices/5/edit");
  expect(await screen.findByRole("heading", { name: "Edit INV-5" })).toBeInTheDocument();
  await waitFor(() => expect(screen.getByLabelText("Customer")).toHaveValue("Ali"));
  expect(screen.getByLabelText("Boxes")).toHaveValue("1");
  expect(screen.getByLabelText("Trays")).toHaveValue("6");
  expect(screen.getByText(/PAY-9: 50.00 into Farm Cash \(approved, cannot be changed here\)/)).toBeInTheDocument();
  await userEvent.clear(screen.getByLabelText("Trays"));
  await userEvent.type(screen.getByLabelText("Trays"), "3");
  await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
  await screen.findByText("Changes saved");
  expect(sent[0].method).toBe("PATCH");
  expect(sent[0].url).toBe("/api/sales/invoices/5/");
  expect(sent[0].body.payments).toEqual([{ id: 8, financial_account_id: 1, amount: "100.00" }]); // pending only
  expect((sent[0].body.lines as { parts: unknown }[])[0].parts).toEqual({ box: "1", tray: "3", egg: "0" });
});
