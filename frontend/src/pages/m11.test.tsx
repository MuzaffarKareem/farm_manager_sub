import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import type { Me } from "../api";
import Subscription from "./Subscription";
import SubscriptionInvoice from "./SubscriptionInvoice";

afterEach(() => vi.restoreAllMocks());

const data = {
  state: "trial", plan: "Trial", plan_code: "trial", days_left: 5, paid_until: null, pay_by: null, cancel_pending: false,
  people: 1, people_limit: 2, waiting_invitations: 0, features: {}, payments: [], currency: "Rs",
  pay_instructions: "Bank X", seller: { name: "Seller Co", details: "" },
  plans: [{ code: "basic", name: "Basic", price: "10.00", max_people: 3, period_days: 30 }],
  open_bill: { number: "SINV-000001", amount: "10.00", due_date: "2026-04-01" },
  invoices: [{ number: "SINV-000001", kind: "invoice", plan: "Basic", amount: "10.00", due_date: "2026-04-01", for: null, outstanding: "10.00", date: "2026-03-01" }],
};

function wrap(path: string, sent: { url: string; body?: string }[] = []) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    sent.push({ url, body: init?.body as string | undefined });
    return new Response(JSON.stringify(data));
  }));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/subscription" element={<Subscription />} />
          <Route path="/subscription/invoices/:number" element={<SubscriptionInvoice me={{ farm: "Alpha", address: "" } as Me} />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return sent;
}

test("choosing a plan names the effect, then sends the plan", async () => {
  const sent = wrap("/subscription");
  await userEvent.click(await screen.findByRole("button", { name: "Choose Basic" }));
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).getByText(/A bill for Rs 10.00 is made now/)).toBeInTheDocument();
  expect(sent.some((s) => s.url === "/api/subscription/plan/")).toBe(false);
  await userEvent.click(within(dialog).getByRole("button", { name: "Choose Basic" }));
  await waitFor(() => expect(sent.some((s) => s.url === "/api/subscription/plan/")).toBe(true));
  expect(screen.getByText(/Quote SINV-000001/)).toBeInTheDocument();
});

test("the printable bill carries the seller, the farm and how to pay", async () => {
  wrap("/subscription/invoices/SINV-000001");
  expect(await screen.findByRole("heading", { name: "Invoice SINV-000001" })).toBeInTheDocument();
  expect(screen.getByText("Seller Co")).toBeInTheDocument();
  expect(screen.getByText("To: Alpha")).toBeInTheDocument();
  expect(screen.getByText("Bank X")).toBeInTheDocument();
});
