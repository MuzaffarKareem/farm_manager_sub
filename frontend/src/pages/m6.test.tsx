import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import { MENU } from "../App";
import type { Me } from "../api";
import Dashboard from "./Dashboard";
import ReportPage, { ReportsIndex } from "./ReportPage";

afterEach(() => vi.restoreAllMocks());
const boss: Me = { farm_username: "boss", role: "owner", farm: "Farm A", address: "", phone: "" };
const adminMe: Me = { ...boss, role: "admin" };

const DAILY = {
  key: "daily-sales", title: "Daily sales", basis: "Approved invoices by invoice date.", farm: "Farm A", printed: "2026-11-30",
  period: { from: "2026-11-01", to: "2026-11-30" }, as_of: null,
  columns: [
    { key: "date", label: "Date", kind: "date" }, { key: "eggs_sold", label: "Eggs sold", kind: "int" },
    { key: "net", label: "Net sales", kind: "money" },
  ],
  rows: [{ date: "2026-11-05", eggs_sold: 12345, net: "12000.00" }],
  totals: { date: "Total", eggs_sold: 12345, net: "12000.00" },
};

const CHECK = {
  ...DAILY, key: "money-check", title: "Money check", period: null, as_of: "2026-11-06",
  columns: [{ key: "line", label: "Line", kind: "text" }, { key: "amount", label: "Amount", kind: "money" }],
  rows: [
    { line: "Collected from customers", amount: "2800.00", _drill: "PAY" },
    { line: "Difference (must be 0.00)", amount: "0.00", _strong: true },
  ],
  totals: null, ok: true, difference: "0.00",
  sections: [{
    title: "By account", totals: null,
    columns: [{ key: "account", label: "Account", kind: "text" }, { key: "holds", label: "Holds", kind: "money" }],
    rows: [{ account: "Farm Cash", holds: "10250.00" }],
  }],
};
const BOOK = { ...CHECK, key: "cash-book", title: "Cash book: Farm Cash", ok: undefined, sections: [] };
const ACCOUNTS = [
  { id: 7, name: "Farm Cash", kind: "farm_cash" }, { id: 8, name: "Bank", kind: "bank" },
];

function mock(urls: string[] = []) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    urls.push(url);
    const path = url.split("?")[0];
    const data = path === "/api/cash/accounts/" ? ACCOUNTS
      : path === "/api/reports/money-check/" || path === "/api/reports/day-summary/" ? CHECK
      : path === "/api/reports/cash-book/" ? BOOK : DAILY;
    return new Response(JSON.stringify(data), { status: 200 });
  }));
  return urls;
}
function wrap(at: string, me?: Me) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[at]}>
        <Routes>
          <Route path="/reports" element={<ReportsIndex />} />
          <Route path="/reports/:key" element={<ReportPage me={me} />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

test("the menu has Reports and the index groups them by topic", () => {
  expect(MENU.map((m) => m.label)).toContain("Reports");
  wrap("/reports");
  expect(screen.getByRole("heading", { name: "Sales" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Daily sales" })).toHaveAttribute("href", "/reports/daily-sales");
  expect(screen.getByRole("link", { name: "Sales by customer" })).toBeInTheDocument();
});

test("a report shows farm, title, period, print date, basis, rows and totals", async () => {
  mock();
  wrap("/reports/daily-sales");
  expect(await screen.findByText("12,345", { selector: "td" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Farm A" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Daily sales" })).toBeInTheDocument();
  expect(screen.getByText(/Period: 2026-11-01 to 2026-11-30/)).toBeInTheDocument();
  expect(screen.getByText(/Printed 2026-11-30/)).toBeInTheDocument();
  expect(screen.getByText(/Approved invoices by invoice date/)).toBeInTheDocument();
  expect(screen.getAllByText("12,000.00")).toHaveLength(2); // the row and the totals line
  expect(screen.getByText("Total")).toBeInTheDocument();
});

test("changing the dates asks for that period and the CSV link carries it", async () => {
  const urls = mock();
  wrap("/reports/daily-sales");
  await screen.findByText("Total");
  const from = screen.getByLabelText("From");
  await userEvent.clear(from);
  await userEvent.type(from, "2026-10-01");
  await screen.findByText("Total");
  expect(urls.some((u) => u.includes("from=2026-10-01"))).toBe(true);
  const csv = screen.getByRole("link", { name: "Download CSV" });
  expect(csv.getAttribute("href")).toContain("/api/reports/daily-sales/?");
  expect(csv.getAttribute("href")).toContain("from=2026-10-01");
  expect(csv.getAttribute("href")).toContain("as=csv");
});

test("the payments report has a group choice that is sent", async () => {
  const urls = mock();
  wrap("/reports/payments-received");
  await screen.findByText("Total");
  await userEvent.selectOptions(screen.getByLabelText("Group by"), "account");
  await screen.findByText("Total");
  expect(urls.some((u) => u.includes("group=account"))).toBe(true);
});

test("an unknown report says so", () => {
  mock();
  wrap("/reports/nonsense");
  expect(screen.getByText("Report not found.")).toBeInTheDocument();
});

test("the money check says the money agrees, links each line to its documents, and shows sections", async () => {
  mock();
  wrap("/reports/money-check");
  expect(await screen.findByText("Money agrees: difference 0.00")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Collected from customers" })).toHaveAttribute("href", "/payments");
  expect(screen.getByRole("heading", { name: "By account" })).toBeInTheDocument();
  expect(screen.getByText("10,250.00")).toBeInTheDocument();
  expect(screen.getByLabelText("As of")).toBeInTheDocument();
});

test("a disagreeing money check is called out", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const data = url.startsWith("/api/cash/accounts/") ? ACCOUNTS : { ...CHECK, ok: false, difference: "1.00" };
    return new Response(JSON.stringify(data), { status: 200 });
  }));
  wrap("/reports/money-check");
  expect(await screen.findByText("Money does not agree: difference 1.00")).toBeInTheDocument();
});

test("the day summary moves a day at a time", async () => {
  const urls = mock();
  wrap("/reports/day-summary");
  await screen.findByText("Money agrees: difference 0.00");
  const day = screen.getByLabelText("Day") as HTMLInputElement;
  const before = day.value;
  await userEvent.click(screen.getByRole("button", { name: "Previous day" }));
  await screen.findByText("Money agrees: difference 0.00");
  expect(day.value < before).toBe(true);
  expect(urls.some((u) => u.includes(`day=${day.value}`))).toBe(true);
  await userEvent.click(screen.getByRole("button", { name: "Next day" }));
  expect(day.value).toBe(before);
});

test("the cash book asks which account and sends it", async () => {
  const urls = mock();
  wrap("/reports/cash-book");
  await screen.findByRole("option", { name: "Bank" });
  await screen.findByText("Cash book: Farm Cash", { selector: "h2" });
  expect(urls.some((u) => u.startsWith("/api/reports/cash-book/") && u.includes("account=7"))).toBe(true);
  await userEvent.selectOptions(screen.getByLabelText("Account"), "8");
  await waitFor(() => expect(urls.some((u) => u.includes("account=8"))).toBe(true));
});

const AGING = {
  ...CHECK, key: "receivables-aging", title: "Receivables aging", ok: undefined, sections: [],
  columns: [{ key: "name", label: "Customer", kind: "text" }, { key: "due", label: "Total due", kind: "money" }],
  rows: [{ name: "Ali", due: "4500.00", _flag: true }, { name: "Bina", due: "0.00" }], totals: null,
};

test("an over-limit customer's row is highlighted", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) =>
    new Response(JSON.stringify(url.startsWith("/api/cash/accounts/") ? ACCOUNTS : AGING), { status: 200 })));
  wrap("/reports/receivables-aging");
  const ali = (await screen.findByText("Ali")).closest("tr");
  expect(ali).toHaveClass("flagged");
  expect(screen.getByText("Bina").closest("tr")).not.toHaveClass("flagged");
});

test("expense detail can be limited to one head", async () => {
  const urls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    urls.push(url);
    const data = url.startsWith("/api/expenses/heads/") ? [{ id: 3, name: "Feed" }, { id: 4, name: "Medicine" }]
      : url.startsWith("/api/cash/accounts/") ? ACCOUNTS : DAILY;
    return new Response(JSON.stringify(data), { status: 200 });
  }));
  wrap("/reports/expense-detail");
  await screen.findByRole("option", { name: "Medicine" });
  await userEvent.selectOptions(screen.getByLabelText("Head"), "4");
  await waitFor(() => expect(urls.some((u) => u.startsWith("/api/reports/expense-detail/") && u.includes("head=4"))).toBe(true));
});

test("the monthly summary starts twelve months back", async () => {
  const urls = mock();
  wrap("/reports/monthly-summary");
  await screen.findByText("Total");
  const from = (screen.getByLabelText("From") as HTMLInputElement).value;
  const now = new Date();
  const back = new Date(now.getFullYear(), now.getMonth() - 11, 1).toLocaleDateString("en-CA");
  expect(from).toBe(back);
  expect(urls.some((u) => u.includes(`from=${back}`))).toBe(true);
});

test("every new report is in the index", () => {
  wrap("/reports");
  for (const t of ["Receivables aging", "Payables by age", "Partner balances", "Expense detail", "Monthly summary"])
    expect(screen.getByRole("link", { name: t })).toBeInTheDocument();
});

const CARRY = {
  ...CHECK, key: "carry-over", title: "Month-end carry-over: 2026-10", ok: undefined, sections: [],
  rows: [{ line: "Adjusted sales", amount: "62444.44", _strong: true }],
  stock: [
    { item_id: 5, name: "L1", kind: "egg", quantity: 2000, unit_cost: null, suggested_unit_cost: null },
    { item_id: 9, name: "Feed Bags", kind: "feed", quantity: 60, unit_cost: "116.67", suggested_unit_cost: "116.67" },
  ],
};
function mockCarry(sent: { url: string; method: string; body: Record<string, unknown> }[]) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method && init.method !== "GET") {
      sent.push({ url, method: init.method, body: JSON.parse(init.body as string) });
      return new Response(JSON.stringify({ saved: true }), { status: 200 });
    }
    return new Response(JSON.stringify(url.startsWith("/api/cash/accounts/") ? ACCOUNTS : CARRY), { status: 200 });
  }));
}

test("the Owner types the stock left as Boxes, Trays and Eggs and it is sent as eggs", async () => {
  const sent: { url: string; method: string; body: Record<string, unknown> }[] = [];
  mockCarry(sent);
  wrap("/reports/carry-over", boss);
  expect(await screen.findByText("Stock left on the last day of " + (screen.getByLabelText("Month") as HTMLInputElement).value)).toBeInTheDocument();
  // 2,000 eggs shows as 5 Boxes 6 Trays 20 Eggs
  expect(screen.getByDisplayValue("5")).toBeInTheDocument();
  const boxes = screen.getAllByLabelText("Boxes")[0];
  await userEvent.clear(boxes);
  await userEvent.type(boxes, "6");
  expect(screen.getByText("2,360 eggs")).toBeInTheDocument(); // 6 Boxes + 6 Trays + 20 Eggs
  await userEvent.click(screen.getByRole("button", { name: "Save stock" }));
  await screen.findByText("Saved.");
  expect(sent).toHaveLength(1);
  expect(sent[0].method).toBe("PUT");
  expect(sent[0].body.eggs).toEqual({ "5": 2360 });
  expect(sent[0].body.feed).toEqual({ bags: 60, cost_per_bag: "116.67" });
});

test("a stock entry with something other than digits cannot be saved", async () => {
  mockCarry([]);
  wrap("/reports/carry-over", boss);
  await screen.findByText(/Stock left on the last day/);
  await userEvent.type(screen.getAllByLabelText("Eggs")[0], "x");
  expect(screen.getByRole("button", { name: "Save stock" })).toBeDisabled();
});

test("an Admin can read the carry-over but has no entry form", async () => {
  mockCarry([]);
  wrap("/reports/carry-over", adminMe);
  expect(await screen.findByText("62,444.44", { selector: "td" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Save stock" })).not.toBeInTheDocument();
});

test("income and cost reports are in the index", () => {
  wrap("/reports");
  for (const t of ["Month-end carry-over", "Income and expenses", "Cost per Box"])
    expect(screen.getByRole("link", { name: t })).toBeInTheDocument();
});

const DASH = {
  period: { key: "month", from: "2026-11-01", to: "2026-11-30" }, compared_with: { from: "2026-10-01", to: "2026-10-30" },
  tiles: {
    sales: { value: "12000.00", last_month: "8000.00", change_percent: "50.0" },
    collected: { value: "5000.00", last_month: "0.00", change_percent: null },
    expenses: { value: "3000.00", last_month: "2000.00", change_percent: "50.0" },
    result: { value: "9000.00", last_month: "6000.00", change_percent: "50.0" },
  },
  daily: [{ date: "2026-11-01", sales: "12000.00", expenses: "0.00" }, { date: "2026-11-02", sales: "0.00", expenses: "3000.00" }],
  accounts: [{ id: 1, name: "Farm Cash", kind: "farm_cash", balance: "10250.00", _negative: false }, { id: 2, name: "Amir custody", kind: "custody", balance: "-5.00", _negative: true }],
  per_box: { cost: "933.33", rate: "4122.22", margin: "3188.89", boxes: "18.00", expenses: "16800.00", eggs: 6480 },
  categories: [{ item: "L1", boxes: 3, trays: 2, eggs: 5, amount: "12000.00" }],
  attention: [
    { key: "waiting", count: 2, text: "Entries waiting approval", to: "/approvals" },
    { key: "over_limit", count: 1, text: "Customers over their credit limit", names: ["Ali"], to: "/reports/receivables-aging" },
    { key: "owing_old", count: 0, text: "Customers owing for more than 60 days", to: "/reports/receivables-aging" },
  ],
  latest: [{ doc_type: "INV", id: 7, number: "INV-7", doc_date: "2026-11-01", summary: "Ali: 12,000.00" }],
};

function dashWrap() {
  const seen: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => { seen.push(url); return new Response(JSON.stringify(DASH), { status: 200 }); }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/dashboard"]}><Routes><Route path="/dashboard" element={<Dashboard />} /></Routes></MemoryRouter></QueryClientProvider>);
  return seen;
}

test("the dashboard shows the tiles, change, bars with a table twin and what needs attention", async () => {
  const seen = dashWrap();
  const sales = await screen.findByTestId("tile-sales");
  expect(sales).toHaveTextContent("12,000.00");
  expect(sales).toHaveTextContent("+50.0% on the same days last month (8,000.00)");
  expect(screen.getByTestId("tile-collected")).toHaveTextContent("No figure for the same days last month");
  expect(screen.getByText("Show as a table")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /2 · Entries waiting approval/ })).toHaveAttribute("href", "/approvals");
  expect(screen.getByText(/Customers owing for more than 60 days: none/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "INV-7" })).toHaveAttribute("href", "/invoices/7");
  expect(screen.getByText("-5.00").closest("tr")).toHaveClass("flagged");
  expect(seen).toEqual(["/api/reports/dashboard/?period=month"]);
});

test("period buttons ask again and Custom adds dates", async () => {
  const seen = dashWrap();
  await screen.findByTestId("tile-sales");
  await userEvent.click(screen.getByRole("button", { name: "Last month" }));
  await waitFor(() => expect(seen).toContain("/api/reports/dashboard/?period=last_month"));
  expect(screen.queryByLabelText("From")).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Custom" }));
  expect(await screen.findByLabelText("From")).toBeInTheDocument();
  await waitFor(() => expect(seen.some((u) => u.startsWith("/api/reports/dashboard/?period=custom&from="))).toBe(true));
});
