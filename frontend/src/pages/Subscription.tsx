import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, api, get } from "../api";

interface Invoice { number: string; kind: string; plan: string; amount: string; due_date: string | null; for: string | null; outstanding: string | null; date: string | null }
interface Payment { invoice: string; kind: string; amount: string; paid_on: string; method: string; reference: string }
interface Page {
  state: string | null; plan?: string; days_left: number | null; paid_until: string | null; pay_by: string | null; cancel_pending: boolean;
  people: number; people_limit: number; waiting_invitations: number; features: Record<string, string>;
  invoices: Invoice[]; payments: Payment[];
}

const LABEL: Record<string, string> = { trial: "Trial", active: "Active", past_due: "Payment overdue", suspended: "Suspended (read-only)", cancelled: "Cancelled (read-only)" };
const FEATURE: Record<string, string> = { purchases: "Purchases on credit", custom_roles: "Custom roles", own_domain: "Own domain", export: "Export of your data", two_step: "2-step sign-in" };

/** The Owner's Subscription page (FR-B7): plan, people, invoices, payments, and cancel. */
export default function Subscription() {
  const qc = useQueryClient();
  const page = useQuery({ queryKey: ["subscription"], queryFn: () => get<Page>("/api/subscription/") });
  const [error, setError] = useState<string | null>(null);

  async function call(path: string, body?: unknown) {
    try { await api("POST", path, body); setError(null); qc.invalidateQueries({ queryKey: ["subscription"] }); qc.invalidateQueries({ queryKey: ["me"] }); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Could not save."); }
  }
  const p = page.data;
  if (!p) return <section><h1>Subscription</h1></section>;
  const canCancel = p.state !== "cancelled";
  return (
    <section>
      <h1>Subscription</h1>
      <div className="card">
        <p><strong>{p.plan}</strong>: {LABEL[p.state ?? ""] ?? "No subscription"}</p>
        {p.days_left !== null && <p>{p.days_left} day{p.days_left === 1 ? "" : "s"} left in the trial.</p>}
        {p.paid_until && <p>Paid until {p.paid_until}.{p.pay_by && ` Please pay by ${p.pay_by}.`}</p>}
        <p>People: {p.people} of {p.people_limit}{p.waiting_invitations ? ` (${p.waiting_invitations} invitation${p.waiting_invitations === 1 ? "" : "s"} waiting hold a seat)` : ""}.</p>
        <ul aria-label="Included in your plan">
          {Object.entries(p.features).filter(([, v]) => v !== "off").map(([k]) => <li key={k}>{FEATURE[k] ?? k}</li>)}
        </ul>
        {p.cancel_pending
          ? <p>Your subscription will end on {p.paid_until}. <button onClick={() => call("/api/subscription/keep/")}>Keep my subscription</button></p>
          : canCancel && <button className="secondary" onClick={() => { if (window.confirm("Cancel the subscription? Your data is never deleted, and you can come back by paying.")) call("/api/subscription/cancel/", { confirm: true }); }}>Cancel subscription</button>}
        {error && <p role="alert" className="error">{error}</p>}
      </div>
      <h2>Invoices</h2>
      <table>
        <thead><tr><th>Number</th><th>Plan</th><th>Date</th><th>Due</th><th>Amount</th><th>Still to pay</th></tr></thead>
        <tbody>{p.invoices.map((i) => (
          <tr key={i.number}><td>{i.number}</td><td>{i.kind === "credit_note" ? `Credit for ${i.for}` : i.plan}</td><td>{i.date}</td><td>{i.due_date ?? ""}</td><td>{i.amount}</td><td>{i.outstanding ?? ""}</td></tr>
        ))}</tbody>
      </table>
      <h2>Payments</h2>
      <table>
        <thead><tr><th>Date</th><th>Invoice</th><th>Amount</th><th>Method</th><th>Reference</th></tr></thead>
        <tbody>{p.payments.map((x, n) => (
          <tr key={n}><td>{x.paid_on}</td><td>{x.invoice}</td><td>{x.kind === "reversal" ? `-${x.amount}` : x.amount}</td><td>{x.method}</td><td>{x.reference}</td></tr>
        ))}</tbody>
      </table>
    </section>
  );
}
