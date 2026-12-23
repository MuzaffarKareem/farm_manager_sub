import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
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

function mock(urls: string[] = []) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    urls.push(url);
    return new Response(JSON.stringify(DAILY), { status: 200 });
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
