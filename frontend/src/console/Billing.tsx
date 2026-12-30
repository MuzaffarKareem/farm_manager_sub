import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, get } from "../api";
import { message } from "./Console";
import type { FarmRow } from "./Farms";

interface Invoice { id: number; number: string; farm_id: number; farm: string; kind: string; plan: string; amount: string; due_date: string | null; for: string | null; outstanding: string | null; created_at: string }
interface Payment { id: number; invoice: string; farm: string; kind: string; amount: string; paid_on: string; method: string; reference: string; reversed: boolean }
interface Plan { code: string; name: string }
const today = () => new Date().toISOString().slice(0, 10);

interface Settings { invoice_lead_days: number; currency: string; pay_instructions: string; seller_name: string; seller_details: string }

function BillingSettings() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["platform-settings"], queryFn: () => get<Settings>("/api/platform/settings/") });
  const [edit, setEdit] = useState<Settings | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const v = edit ?? q.data;
  if (!v || v.invoice_lead_days === undefined) return null;
  const set = (k: keyof Settings, value: string) => setEdit({ ...v, [k]: value });
  async function save() {
    try { await api("PUT", "/api/platform/settings/", v); setNote("Saved."); qc.invalidateQueries({ queryKey: ["platform-settings"] }); }
    catch (e) { setNote(message(e)); }
  }
  return (
    <div className="card" aria-label="Billing settings">
      <h3>Billing settings</h3>
      <label>Make renewal bills this many days early<input inputMode="numeric" value={v.invoice_lead_days} onChange={(e) => set("invoice_lead_days", e.target.value)} /></label>
      <label>Currency label<input value={v.currency} onChange={(e) => set("currency", e.target.value)} /></label>
      <label>How to pay (shown to the Owner)<textarea rows={3} value={v.pay_instructions} onChange={(e) => set("pay_instructions", e.target.value)} /></label>
      <label>Your name on bills<input value={v.seller_name} onChange={(e) => set("seller_name", e.target.value)} /></label>
      <label>Your details on bills<textarea rows={2} value={v.seller_details} onChange={(e) => set("seller_details", e.target.value)} /></label>
      {note && <p role="status">{note}</p>}
      <button onClick={save}>Save settings</button>
    </div>
  );
}

export default function Billing() {
  const qc = useQueryClient();
  const [overdue, setOverdue] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState({ farm_id: "", plan_code: "", amount: "", due_date: "", periods: "1" });
  const invoices = useQuery({ queryKey: ["invoices", overdue], queryFn: () => get<Invoice[]>(`/api/platform/invoices/${overdue ? "?overdue=1" : ""}`) });
  const payments = useQuery({ queryKey: ["payments"], queryFn: () => get<Payment[]>("/api/platform/payments/") });
  const farms = useQuery({ queryKey: ["farms", ""], queryFn: () => get<FarmRow[]>("/api/platform/farms/?q=") });
  const plans = useQuery({ queryKey: ["plans"], queryFn: () => get<Plan[]>("/api/platform/plans/") });
  const refresh = () => { for (const k of ["invoices", "payments", "farms"]) qc.invalidateQueries({ queryKey: [k] }); };

  async function call(path: string, body?: unknown) {
    try { await api("POST", path, body); setError(null); refresh(); return true; }
    catch (e) { setError(message(e)); return false; }
  }
  async function create() {
    if (await call("/api/platform/invoices/", { ...form, farm_id: Number(form.farm_id) })) setForm({ ...form, amount: "", due_date: "" });
  }
  function pay(i: Invoice) {
    const amount = window.prompt(`Amount received for ${i.number} (still to pay ${i.outstanding})`, i.outstanding ?? "");
    if (!amount) return;
    const reference = window.prompt("Reference (bank slip or transaction number)", "") ?? "";
    call(`/api/platform/invoices/${i.id}/payments/`, { amount, paid_on: today(), reference });
  }
  function credit(i: Invoice) {
    const amount = window.prompt(`Credit how much against ${i.number}?`, "");
    if (!amount) return;
    const memo = window.prompt("Reason", "") ?? "";
    call(`/api/platform/invoices/${i.id}/credit/`, { amount, memo });
  }
  function reverse(p: Payment) {
    const memo = window.prompt(`Reverse the payment of ${p.amount} on ${p.invoice}? Reason:`, "");
    if (memo !== null) call(`/api/platform/payments/${p.id}/reverse/`, { memo });
  }

  return (
    <div>
      <BillingSettings />
      <div className="card" aria-label="New invoice">
        <h3>New invoice</h3>
        <label>Farm
          <select value={form.farm_id} onChange={(e) => setForm({ ...form, farm_id: e.target.value })}>
            <option value="">Choose…</option>
            {(farms.data ?? []).map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
          </select>
        </label>
        <label>Plan
          <select value={form.plan_code} onChange={(e) => setForm({ ...form, plan_code: e.target.value })}>
            <option value="">Choose…</option>
            {(plans.data ?? []).filter((p) => p.code !== "trial").map((p) => <option key={p.code} value={p.code}>{p.name}</option>)}
          </select>
        </label>
        <label>Amount<input inputMode="decimal" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} /></label>
        <label>Periods<input inputMode="numeric" value={form.periods} onChange={(e) => setForm({ ...form, periods: e.target.value })} /></label>
        <label>Due date<input type="date" value={form.due_date} onChange={(e) => setForm({ ...form, due_date: e.target.value })} /></label>
        <button onClick={create}>Create invoice</button>
      </div>
      {error && <p role="alert" className="error">{error}</p>}
      <h2>Invoices</h2>
      <label><input type="checkbox" checked={overdue} onChange={(e) => setOverdue(e.target.checked)} /> Overdue only</label>
      <table>
        <thead><tr><th>Number</th><th>Farm</th><th>Plan</th><th>Due</th><th>Amount</th><th>Still to pay</th><th>Actions</th></tr></thead>
        <tbody>{(invoices.data ?? []).map((i) => (
          <tr key={i.id}>
            <td>{i.number}</td><td>{i.farm}</td><td>{i.kind === "credit_note" ? `Credit for ${i.for}` : i.plan}</td>
            <td>{i.due_date ?? ""}</td><td className="num">{i.amount}</td><td className="num">{i.outstanding ?? ""}</td>
            <td className="actions">{i.kind === "invoice" && <>
              <button className="secondary" onClick={() => pay(i)}>Record payment</button>
              <button className="secondary" onClick={() => credit(i)}>Credit note</button></>}</td>
          </tr>
        ))}</tbody>
      </table>
      <h2>Payments</h2>
      <table>
        <thead><tr><th>Date</th><th>Farm</th><th>Invoice</th><th>Amount</th><th>Method</th><th>Reference</th><th></th></tr></thead>
        <tbody>{(payments.data ?? []).map((p) => (
          <tr key={p.id}>
            <td>{p.paid_on}</td><td>{p.farm}</td><td>{p.invoice}</td>
            <td className="num">{p.kind === "reversal" ? `-${p.amount}` : p.amount}</td><td>{p.method}</td><td>{p.reference}</td>
            <td>{p.kind === "payment" && !p.reversed && <button className="secondary" onClick={() => reverse(p)}>Reverse</button>}{p.reversed && "Reversed"}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}
