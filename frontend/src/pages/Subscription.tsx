import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api, get } from "../api";
import { ConfirmDialog, EmptyState, SeatMeter, SubscriptionBadge } from "../lib/parts";

interface Invoice { number: string; kind: string; plan: string; amount: string; due_date: string | null; for: string | null; outstanding: string | null; date: string | null }
interface Payment { invoice: string; kind: string; amount: string; paid_on: string; method: string; reference: string }
interface Plan { code: string; name: string; price: string; max_people: number; period_days: number }
interface Page {
  pay_instructions?: string; currency?: string; plan_code?: string | null; next_plan?: string | null; plans?: Plan[];
  open_bill?: { number: string; amount: string; due_date: string | null } | null;
  state: string | null; plan?: string; days_left: number | null; paid_until: string | null; pay_by: string | null; cancel_pending: boolean;
  people: number; people_limit: number; waiting_invitations: number; features: Record<string, string>;
  invoices: Invoice[]; payments: Payment[];
}

const FEATURE: Record<string, string> = { purchases: "Purchases on credit", custom_roles: "Custom roles", own_domain: "Own domain", export: "Export of your data", two_step: "2-step sign-in" };

/** The Owner's Subscription page (FR-B7): plan, people, invoices, payments, and cancel. */
export default function Subscription() {
  const qc = useQueryClient();
  const page = useQuery({ queryKey: ["subscription"], queryFn: () => get<Page>("/api/subscription/") });
  const [error, setError] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const [choosing, setChoosing] = useState<Plan | null>(null);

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
        <p><strong>{p.plan}</strong> <SubscriptionBadge state={p.state} daysLeft={p.days_left} /></p>
        {p.paid_until && <p>Paid until {p.paid_until}.{p.pay_by && ` Next payment due by ${p.pay_by}.`}</p>}
        {["past_due", "suspended"].includes(p.state ?? "") && <p role="status" className="banner warn">{p.state === "suspended" ? "Your farm is read-only until this is paid. You can still export your data." : "Payment is overdue. Please pay to avoid read-only mode."}</p>}
        <SeatMeter used={p.people} limit={p.people_limit} />
        {p.waiting_invitations > 0 && <p>{p.waiting_invitations} invitation{p.waiting_invitations === 1 ? "" : "s"} waiting hold a seat.</p>}
        <ul aria-label="Included in your plan">
          {Object.entries(p.features).filter(([, v]) => v !== "off").map(([k]) => <li key={k}>{FEATURE[k] ?? k}</li>)}
        </ul>
        {p.cancel_pending
          ? <p>Your subscription will end on {p.paid_until}. <button onClick={() => call("/api/subscription/keep/")}>Keep my subscription</button></p>
          : canCancel && <button className="secondary" onClick={() => setAsking(true)}>Cancel subscription</button>}
        {asking && <ConfirmDialog title="Cancel the subscription?" effect={`Your farm becomes read-only${p.paid_until ? ` on ${p.paid_until}` : ""}. Your data stays safe and you can export it or come back at any time.`} action="Cancel subscription"
          onCancel={() => setAsking(false)} onConfirm={() => { setAsking(false); call("/api/subscription/cancel/", { confirm: true }); }} />}
        {error && <p role="alert" className="error">{error}</p>}
      </div>
      {p.next_plan && <p role="status">From your next bill: {p.next_plan} plan.</p>}
      {p.open_bill && p.pay_instructions && (
        <div className="card" aria-label="How to pay">
          <h2>How to pay</h2>
          <p className="pre">{p.pay_instructions}</p>
          <p>Quote {p.open_bill.number}: {p.currency} {p.open_bill.amount}{p.open_bill.due_date ? `, by ${p.open_bill.due_date}` : ""}.</p>
        </div>
      )}
      {(p.plans?.length ?? 0) > 0 && (
        <>
          <h2>Plans</h2>
          <div className="plan-cards">
            {p.plans!.map((x) => (
              <div className="card" key={x.code} aria-label={`Plan ${x.name}`}>
                <h3>{x.name}</h3>
                <p>{p.currency} {x.price} for {x.period_days} days. Up to {x.max_people} people.</p>
                {x.code === p.plan_code && !p.next_plan
                  ? <p><strong>Your plan</strong></p>
                  : <button className="secondary" onClick={() => setChoosing(x)}>Choose {x.name}</button>}
              </div>
            ))}
          </div>
        </>
      )}
      {choosing && <ConfirmDialog title={`Switch to ${choosing.name}?`}
        effect={p.state === "active" ? `It applies from your next bill (${p.currency ?? ""} ${choosing.price}). Nothing is charged now.` : `A bill for ${p.currency ?? ""} ${choosing.price} is made now. The plan starts when it is paid.`}
        action={`Choose ${choosing.name}`} onCancel={() => setChoosing(null)}
        onConfirm={() => { const code = choosing.code; setChoosing(null); call("/api/subscription/plan/", { plan: code }); }} />}
      <h2>Invoices</h2>
      {p.invoices.length === 0 && <EmptyState>No invoices yet. They appear here once a plan is billed.</EmptyState>}
      {p.invoices.length > 0 && <table>
        <thead><tr><th>Number</th><th>Plan</th><th>Date</th><th>Due</th><th>Amount</th><th>Still to pay</th></tr></thead>
        <tbody>{p.invoices.map((i) => (
          <tr key={i.number}><td><Link to={`/subscription/invoices/${i.number}`}>{i.number}</Link></td><td>{i.kind === "credit_note" ? `Credit for ${i.for}` : i.plan}</td><td>{i.date}</td><td>{i.due_date ?? ""}</td><td>{i.amount}</td><td>{i.outstanding ?? ""}</td></tr>
        ))}</tbody>
      </table>}
      <h2>Payments</h2>
      {p.payments.length === 0 && <EmptyState>No payments recorded yet.</EmptyState>}
      {p.payments.length > 0 && <table>
        <thead><tr><th>Date</th><th>Invoice</th><th>Amount</th><th>Method</th><th>Reference</th></tr></thead>
        <tbody>{p.payments.map((x, n) => (
          <tr key={n}><td>{x.paid_on}</td><td>{x.invoice}</td><td>{x.kind === "reversal" ? `-${x.amount}` : x.amount}</td><td>{x.method}</td><td>{x.reference}</td></tr>
        ))}</tbody>
      </table>}
    </section>
  );
}
