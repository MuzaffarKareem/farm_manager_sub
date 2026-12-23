/** The report catalogue: one list drives the index, the menu dropdown and the routes. */
export interface ReportDef {
  key: string;            // /reports/<key> and /api/reports/<key>/
  title: string;
  topic: "Sales" | "Money" | "Partners & accounts" | "Month & year";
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
];

export const TOPICS = ["Sales", "Money", "Partners & accounts", "Month & year"] as const;
