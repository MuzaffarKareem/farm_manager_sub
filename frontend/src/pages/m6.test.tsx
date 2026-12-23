import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import { MENU } from "../App";
import ReportPage, { ReportsIndex } from "./ReportPage";

afterEach(() => vi.restoreAllMocks());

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
function wrap(at: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[at]}>
        <Routes>
          <Route path="/reports" element={<ReportsIndex />} />
          <Route path="/reports/:key" element={<ReportPage />} />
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
