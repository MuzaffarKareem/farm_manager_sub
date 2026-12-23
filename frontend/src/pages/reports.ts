/** The report catalogue: one list drives the index, the menu dropdown and the routes. */
export interface ReportDef {
  key: string;            // /reports/<key> and /api/reports/<key>/
  title: string;
  topic: "Sales" | "Money" | "Partners & accounts" | "Month & year";
  mode?: "period" | "asof" | "day" | "month";   // which date the report asks for (default: a period)
  account?: boolean;                   // asks which Farm Cash / bank / custody account
  monthly?: boolean;                   // starts from twelve months back
  head?: boolean;                      // optional expense-head filter
  extra?: { name: string; label: string; options: { value: string; label: string }[] };
}

export const REPORTS: ReportDef[] = [
  { key: "daily-sales", title: "Daily sales", topic: "Sales" },
  { key: "eggs-by-category", title: "Eggs by category", topic: "Sales" },
  { key: "average-rate", title: "Average rate per Box", topic: "Sales" },
  { key: "sales-by-customer", title: "Sales by customer", topic: "Sales" },
  {
    key: "payments-received", title: "Payments received", topic: "Sales",
    extra: { name: "group", label: "Group by", options: [{ value: "customer", label: "Customer" }, { value: "account", label: "Account" }] },
  },
  { key: "cash-book", title: "Cash book", topic: "Money", account: true },
  { key: "trial-balance", title: "Trial balance", topic: "Money", mode: "asof" },
  { key: "money-check", title: "Money check", topic: "Money", mode: "asof" },
  { key: "day-summary", title: "Day summary", topic: "Money", mode: "day" },
  { key: "expense-detail", title: "Expense detail", topic: "Money", head: true },
  { key: "receivables-aging", title: "Receivables aging", topic: "Sales", mode: "asof" },
  { key: "payables-aging", title: "Payables by age", topic: "Money", mode: "asof" },
  { key: "partner-balances", title: "Partner balances", topic: "Partners & accounts", mode: "asof" },
  { key: "monthly-summary", title: "Monthly summary", topic: "Month & year", monthly: true },
  { key: "carry-over", title: "Month-end carry-over", topic: "Month & year", mode: "month" },
  { key: "income-expenses", title: "Income and expenses", topic: "Month & year" },
  { key: "cost-per-box", title: "Cost per Box", topic: "Month & year" },
];

/** Where each document type is listed, for the money check's drill-down. */
export const DRILL: Record<string, string> = {
  COB: "/cash", TRF: "/cash", ADJ: "/cash", PAY: "/payments", RFD: "/payments", MIN: "/money-in",
  EXP: "/expenses", VPAY: "/vendor-payments", WDR: "/partners", RMB: "/partners",
};

export const TOPICS = ["Sales", "Money", "Partners & accounts", "Month & year"] as const;
