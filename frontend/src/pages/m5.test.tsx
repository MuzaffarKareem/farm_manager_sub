import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import { MENU } from "../App";
import type { Me } from "../api";
import { purchaseLineCents } from "../lib/money";
import BillForm from "./BillForm";
import Bills from "./Bills";
import CreditNotes from "./CreditNotes";
import Payments from "./Payments";
import ReturnForm from "./ReturnForm";
import Vendors from "./Vendors";

afterEach(() => vi.restoreAllMocks());
const owner: Me = { farm_username: "boss", role: "owner", farm: "Farm A", address: "", phone: "" };
const admin: Me = { ...owner, role: "admin" };

const DATA: Record<string, unknown> = {
  "/api/purchases/vendors/": [
    { id: 1, name: "Mill Co", phone: "", address: "", notes: "", is_active: true, balance: "700.00", advance: false },
    { id: 2, name: "Vet Shop", phone: "", address: "", notes: "", is_active: true, balance: "-50.00", advance: true },
  ],
  "/api/purchases/items/": [{ id: 5, name: "Mash", unit_label: "Bag", default_rate: "120.00", head_id: 1, head: "Feed", is_active: true }],
  "/api/cash/accounts/": [{ id: 1, name: "Farm Cash", kind: "farm_cash", partner_id: null, holds_cash: true, is_active: true, balance: "100.00", negative: false }],
  "/api/purchases/bills/": {
    rows: [{ id: 9, number: "BILL-9", doc_date: "2026-11-05", status: "approved", vendor: "Mill Co", vendor_bill_no: "M-1", net_total: "1000.00", paid: "300.00", due: "700.00", paid_status: "partly_paid", duplicate_of: ["BILL-3"] }],
    count: 1, total: "1000.00", still_owed: "700.00",
  },
  "/api/purchases/credit-notes/": { rows: [], count: 0, total: "0.00" },
  "/api/payments/refunds/": { rows: [], count: 0, total: "0.00" },
  "/api/payments/": { rows: [], count: 0, total: "0.00" },
  "/api/masters/customers/": [
    { id: 1, name: "Ali", phone: "", is_active: true, is_walk_in: false, balance: "-300.00", credit: "300.00", over_limit: false },
    { id: 2, name: "Zed", phone: "", is_active: true, is_walk_in: false, balance: "0.00", credit: "0.00", over_limit: false },
  ],
  "/api/returns/returnable/": {
    items: [
      { item_id: 10, item: "L1", kind: "egg", sold: 360, returned: 100, left: 260, rate: "100.00" },
      { item_id: 11, item: "Feed Bags", kind: "feed", sold: 4, returned: 0, left: 4, rate: "250.00" },
    ],
    money_left: "900.00",
  },
};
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

test("the menu has every M5 page", () => {
  const labels = MENU.map((m) => m.label);
  for (const l of ["Purchase bills", "New bill", "Vendors", "Vendor payments", "Vendor credit notes", "Purchase items", "Returns"]) expect(labels).toContain(l);
});

test("purchase line amount is quantity x rate, half-up once", () => {
  expect(purchaseLineCents("3.33", "1.15")).toBe(383); // 3.8295
  expect(purchaseLineCents("0.50", "0.01")).toBe(1); // 0.005 rounds up
  expect(purchaseLineCents("10", "100.00")).toBe(100000);
  expect(purchaseLineCents("1.234", "1")).toBeNull();
  expect(purchaseLineCents("0", "5")).toBeNull();
});

test("vendors list flags an advance and shows what we owe", async () => {
  mockFetch();
  wrap(<Vendors me={owner} />);
  expect(await screen.findByText("Advance paid")).toBeInTheDocument();
  expect(screen.getByText("700.00")).toBeInTheDocument();
});

test("a bill shows totals live, warns on nothing chosen, and saves with a key, lines and paid-now", async () => {
  const sent = mockFetch();
  wrap(<BillForm me={owner} />);
  const save = await screen.findByRole("button", { name: "Save and approve" });
  expect(save).toBeDisabled();
  await screen.findByRole("option", { name: "Mill Co" });
  await userEvent.selectOptions(screen.getByLabelText("Vendor"), "1");
  await screen.findByRole("option", { name: "Mash" });
  await userEvent.selectOptions(screen.getByLabelText("Item"), "5");
  expect(screen.getByLabelText("Rate")).toHaveValue("120.00"); // usual rate pre-fills
  await userEvent.type(screen.getByLabelText(/Quantity/), "2.5");
  expect(screen.getByLabelText("Line amount")).toHaveTextContent("300.00");
  await userEvent.type(screen.getByLabelText("Discount"), "50");
  await userEvent.click(screen.getByRole("button", { name: "Add payment made now" }));
  await userEvent.type(screen.getAllByLabelText("Amount")[0], "100");
  const totals = screen.getByLabelText("Totals");
  expect(totals).toHaveTextContent("We owed before700.00");
  expect(totals).toHaveTextContent("This bill250.00");
  expect(totals).toHaveTextContent("We owe after850.00");
  await userEvent.click(save);
  await screen.findByText(/waiting for the Owner's approval/);
  expect(sent[0].url).toBe("/api/purchases/bills/");
  expect(sent[0].headers["Idempotency-Key"]).toBeTruthy();
  expect(sent[0].body).toMatchObject({
    vendor_id: 1, discount: "50", approve_now: true,
    lines: [{ item_id: 5, quantity: "2.5", rate: "120.00" }],
    payments: [{ financial_account_id: 1, amount: "100" }],
  });
});

test("an Admin's bill is not sent with approve_now", async () => {
  const sent = mockFetch();
  wrap(<BillForm me={admin} />);
  await screen.findByRole("option", { name: "Mill Co" });
  await userEvent.selectOptions(screen.getByLabelText("Vendor"), "1");
  await screen.findByRole("option", { name: "Mash" });
  await userEvent.selectOptions(screen.getByLabelText("Item"), "5");
  await userEvent.type(screen.getByLabelText(/Quantity/), "1");
  await userEvent.click(screen.getByRole("button", { name: "Save for approval" }));
  await waitFor(() => expect(sent.length).toBe(1));
  expect(sent[0].body.approve_now).toBe(false);
});

test("the bills list shows paid status, still due and a repeated bill number", async () => {
  mockFetch();
  wrap(<Bills />);
  expect(await screen.findByText("BILL-9")).toBeInTheDocument();
  expect(screen.getAllByText("Partly paid").length).toBe(2); // the filter option and the row badge
  expect(screen.getByText(/still owed 700.00/)).toBeInTheDocument();
  expect(screen.getByText("repeated")).toBeInTheDocument();
});

test("a goods credit note needs lines; a discount note needs only an amount", async () => {
  const sent = mockFetch();
  wrap(<CreditNotes me={owner} />);
  await screen.findByRole("option", { name: "Mill Co" });
  await userEvent.selectOptions(screen.getByLabelText("Vendor"), "1");
  const save = screen.getByRole("button", { name: "Save and approve" });
  expect(save).toBeDisabled();
  await userEvent.selectOptions(screen.getByLabelText("Kind"), "discount");
  await userEvent.type(screen.getByLabelText("Amount"), "25");
  await userEvent.click(save);
  await waitFor(() => expect(sent.length).toBe(1));
  expect(sent[0].body).toMatchObject({ vendor_id: 1, kind: "discount", amount: "25", approve_now: true });
  expect(sent[0].body.lines).toBeUndefined();
});

test("refund form lists only customers with credit and sends a keyed request", async () => {
  const sent = mockFetch();
  wrap(<Payments me={owner} />);
  const customer = await screen.findByRole("option", { name: /Ali \(credit 300.00\)/ });
  expect(customer).toBeInTheDocument();
  expect(screen.queryByRole("option", { name: /Zed \(credit/ })).toBeNull();
  const selects = screen.getAllByLabelText("Customer");
  await userEvent.selectOptions(selects[selects.length - 1], "1");
  await userEvent.selectOptions(screen.getAllByLabelText("Paid from")[0], "1");
  await userEvent.type(screen.getAllByLabelText("Amount")[1], "120");
  await userEvent.click(screen.getByRole("button", { name: "Save refund" }));
  await waitFor(() => expect(sent.length).toBe(1));
  expect(sent[0].url).toBe("/api/payments/refunds/");
  expect(sent[0].headers["Idempotency-Key"]).toBeTruthy();
  expect(sent[0].body).toMatchObject({ customer_id: 1, financial_account_id: 1, amount: "120", approve_now: true });
});

test("the return screen shows what is left, blocks more than was sold, and sends parts", async () => {
  const sent = mockFetch();
  wrap(
    <Routes><Route path="/invoices/:id/return" element={<ReturnForm me={owner} />} /></Routes>,
    "/invoices/5/return",
  );
  expect(await screen.findByText(/left 260/)).toBeInTheDocument();
  const save = screen.getByRole("button", { name: "Save and approve" });
  expect(save).toBeDisabled();
  const eggs = screen.getAllByLabelText("Eggs")[0];
  await userEvent.type(eggs, "261");
  expect(screen.getByText(/only 260 left to return/)).toBeInTheDocument();
  expect(save).toBeDisabled();
  await userEvent.clear(eggs);
  await userEvent.type(screen.getAllByLabelText("Boxes")[0], "0");
  await userEvent.type(screen.getAllByLabelText("Trays")[0], "6");
  expect(screen.getAllByLabelText("Line amount")[0]).toHaveTextContent("50.00"); // 180 eggs
  await userEvent.click(save);
  await waitFor(() => expect(sent.length).toBe(1));
  expect(sent[0].url).toBe("/api/returns/");
  expect(sent[0].body).toMatchObject({
    invoice_id: 5, approve_now: true,
    lines: [{ item_id: 10, rate: "100.00", parts: { box: "0", tray: "6", egg: "0" } }],
  });
});
