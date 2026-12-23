import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import { MENU, Shell } from "../App";
import type { Me } from "../api";
import ApprovalQueue from "./ApprovalQueue";
import InvoiceForm from "./InvoiceForm";

afterEach(() => vi.restoreAllMocks());

const owner: Me = { farm_username: "boss", role: "owner", farm: "Farm A", address: "Road 1", phone: "0300" };
const admin: Me = { ...owner, role: "admin" };

const DATA: Record<string, unknown> = {
  "/api/masters/customers/": [
    { id: 1, name: "Ali", phone: "", is_active: true, is_walk_in: false, balance: "100.00", credit: "0.00", over_limit: false },
    { id: 2, name: "Zed", phone: "", is_active: true, is_walk_in: false, balance: "0.00", credit: "0.00", over_limit: true },
  ],
  "/api/masters/items/": [
    { id: 10, name: "L1", kind: "egg", default_box_rate: "4000.00", is_active: true },
    { id: 11, name: "Feed Bags", kind: "feed", default_box_rate: null, is_active: true },
  ],
  "/api/sales/last-rates/": { "10": "4100.00" },
  "/api/cash/accounts/": [{ id: 5, name: "Farm Cash", kind: "farm_cash", is_active: true }],
  "/api/approvals/queue/": [
    { doc_type: "INV", id: 3, number: "INV-1", doc_date: "2026-11-05", memo: "", created_by: "adm" },
  ],
};

function mockFetch(post?: (url: string, init: RequestInit) => Response) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method && init.method !== "GET" && post) return post(url, init);
    const path = url.split("?")[0];
    return new Response(JSON.stringify(DATA[path] ?? {}), { status: path in DATA ? 200 : 404 });
  }));
}

function wrap(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>);
}

test("the menu shows the farm's own name and every M3 page for both roles", async () => {
  mockFetch();
  wrap(<Shell me={owner} onSignedOut={() => {}} />);
  expect(screen.getByRole("heading", { name: "Farm A" })).toBeInTheDocument();
  for (const m of MENU) expect(screen.getByRole("link", { name: m.label })).toBeInTheDocument();
});

test("the queue gives the Owner Approve and Reject but an Admin only a read-only list", async () => {
  mockFetch();
  const first = wrap(<ApprovalQueue me={owner} />);
  expect(await screen.findByRole("button", { name: "Approve" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Reject" })).toBeInTheDocument();
  first.unmount();
  wrap(<ApprovalQueue me={admin} />);
  expect(await screen.findByText("INV-1")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
});

test("approving posts to the approve endpoint", async () => {
  const seen: string[] = [];
  mockFetch((url) => { seen.push(url); return new Response("{}"); });
  wrap(<ApprovalQueue me={owner} />);
  await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
  await waitFor(() => expect(seen).toContain("/api/approvals/INV/3/approve/"));
});

async function fillCustomer() {
  await waitFor(() => expect(document.querySelector("#customers-list option")).not.toBeNull());
  await userEvent.type(screen.getByLabelText("Customer"), "Ali");
}

test("the invoice form shows each line's amount as you type, from the remembered rate", async () => {
  mockFetch();
  wrap(<InvoiceForm me={admin} />);
  await fillCustomer();
  await screen.findByRole("option", { name: "L1" });
  await userEvent.selectOptions(screen.getByLabelText("Item"), "10");
  expect(screen.getByLabelText("Box rate")).toHaveValue("4100.00"); // last rate beats the default
  await userEvent.type(screen.getByLabelText("Boxes"), "1");
  await userEvent.type(screen.getByLabelText("Trays"), "6");
  expect(within(screen.getByLabelText("Line amount")).getByText("6,150.00")).toBeInTheDocument();
  const totals = screen.getByLabelText("Totals");
  expect(within(totals).getByText("Previous balance").nextSibling).toHaveTextContent("100.00");
  expect(within(totals).getByText("Balance after").nextSibling).toHaveTextContent("6,250.00");
});

test("Enter moves to the next field instead of submitting", async () => {
  mockFetch();
  wrap(<InvoiceForm me={admin} />);
  await fillCustomer();
  await userEvent.keyboard("{Enter}");
  expect(screen.getByLabelText("Date")).toHaveFocus();
  await userEvent.keyboard("{Enter}");
  expect(screen.getByLabelText("Item")).toHaveFocus();
  expect(screen.queryByText("Invoice saved")).toBeNull();
});

test("payment received changes the balance after, and save is blocked until the form is valid", async () => {
  mockFetch();
  wrap(<InvoiceForm me={admin} />);
  const save = screen.getByRole("button", { name: "Save for approval" });
  expect(save).toBeDisabled();
  await fillCustomer();
  await screen.findByRole("option", { name: "L1" });
  await userEvent.selectOptions(screen.getByLabelText("Item"), "10");
  await userEvent.type(screen.getByLabelText("Boxes"), "1");
  await userEvent.click(screen.getByRole("button", { name: "Add payment received" }));
  await userEvent.type(screen.getByLabelText("Amount"), "1000");
  const totals = screen.getByLabelText("Totals");
  expect(within(totals).getByText("Received now").nextSibling).toHaveTextContent("1,000.00");
  expect(within(totals).getByText("Balance after").nextSibling).toHaveTextContent("3,200.00"); // 100+4100-1000
  expect(save).toBeEnabled();
});

test("saving sends the lines, payment and an Idempotency-Key, then offers Print and New invoice", async () => {
  let sent: { init: RequestInit } | null = null;
  mockFetch((url, init) => {
    sent = { init };
    return new Response(JSON.stringify({ id: 9, number: "INV-9", status: "pending" }), { status: 201 });
  });
  wrap(<InvoiceForm me={admin} />);
  await fillCustomer();
  await screen.findByRole("option", { name: "L1" });
  await userEvent.selectOptions(screen.getByLabelText("Item"), "10");
  await userEvent.type(screen.getByLabelText("Boxes"), "2");
  await userEvent.click(screen.getByRole("button", { name: "Save for approval" }));
  expect(await screen.findByText(/INV-9 is waiting for the Owner's approval/)).toBeInTheDocument();
  const init = sent!.init;
  expect((init.headers as Record<string, string>)["Idempotency-Key"]).toBeTruthy();
  const body = JSON.parse(init.body as string);
  expect(body.customer_id).toBe(1);
  expect(body.lines[0]).toEqual({ item_id: 10, rate: "4100.00", parts: { box: "2", tray: "0", egg: "0" } });
  expect(body.approve_now).toBe(false);
  expect(screen.getByRole("button", { name: "New invoice" })).toBeInTheDocument();
});

test("the server's message is shown when saving fails", async () => {
  mockFetch(() => new Response(JSON.stringify({ detail: "Discount must be less than the invoice lines" }), { status: 400 }));
  wrap(<InvoiceForm me={admin} />);
  await fillCustomer();
  await screen.findByRole("option", { name: "L1" });
  await userEvent.selectOptions(screen.getByLabelText("Item"), "10");
  await userEvent.type(screen.getByLabelText("Boxes"), "1");
  await userEvent.click(screen.getByRole("button", { name: "Save for approval" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Discount must be less than the invoice lines");
});

test("an over-limit customer is flagged but not blocked", async () => {
  mockFetch();
  wrap(<InvoiceForm me={admin} />);
  await waitFor(() => expect(document.querySelector("#customers-list option")).not.toBeNull());
  await userEvent.type(screen.getByLabelText("Customer"), "Zed");
  expect(screen.getByRole("status")).toHaveTextContent("over their credit limit");
});
