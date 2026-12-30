import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api, get, newKey } from "../api";
import { DocForm, EditPending, accountOptions, today, useAccounts as useAcc } from "./kit";
import { money, toCents } from "../lib/money";
import { enterMovesNext } from "../lib/enterNext";
import type { Customer } from "./Customers";

interface Row { id: number; number: string; doc_date: string; status: string; customer: string; financial_account: string; amount: string }
interface Preview {
  settles: { number: string; applied: string; due_after: string; status_after: string }[];
  becomes_credit: string;
}

export default function Payments({ me }: { me?: import("../api").Me }) {
  const qc = useQueryClient();
  const customers = useQuery({ queryKey: ["customers"], queryFn: () => get<Customer[]>("/api/masters/customers/") });
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => get<{ id: number; name: string; kind: string; is_active: boolean }[]>("/api/cash/accounts/") });
  const list = useQuery({ queryKey: ["payments"], queryFn: () => get<{ rows: Row[]; count: number; total: string }>("/api/payments/") });

  const acc = useAcc();
  const refunds = useQuery({ queryKey: ["refunds"], queryFn: () => get<{ rows: { id: number; number: string; doc_date: string; status: string; summary: string; amount: string }[]; count: number; total: string }>("/api/payments/refunds/") });
  const [customerId, setCustomerId] = useState("");
  const [accountId, setAccountId] = useState("");
  const [amount, setAmount] = useState("");
  const [date, setDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [key, setKey] = useState(newKey);

  const cents = toCents(amount);
  const preview = useQuery({
    queryKey: ["preview", customerId, amount],
    enabled: !!customerId && !!cents,
    queryFn: () => get<Preview>(`/api/payments/preview/?customer=${customerId}&amount=${amount}`),
  });

  async function save() {
    setError(null);
    try {
      const p = await api<{ number: string }>("POST", "/api/payments/",
        { customer_id: Number(customerId), financial_account_id: Number(accountId), amount, doc_date: date }, key);
      setDone(`${p.number} saved and waiting for the Owner's approval.`);
      setAmount(""); setKey(newKey());
      qc.invalidateQueries();
    } catch (e) { setError(e instanceof ApiError ? e.message : "Could not save."); }
  }

  const can = !!customerId && !!accountId && !!cents;
  return (
    <section>
      <h1>Payments received</h1>
      <p className="page-sub muted">Money received from customers and how it was applied.</p>
      <form className="card" onKeyDown={enterMovesNext} onSubmit={(e) => e.preventDefault()}>
        <div className="row">
          <label>Customer
            <select value={customerId} onChange={(e) => setCustomerId(e.target.value)}>
              <option value="">Choose…</option>
              {customers.data?.filter((c) => c.is_active).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </label>
          <label>Into
            <select value={accountId} onChange={(e) => setAccountId(e.target.value)}>
              <option value="">Choose…</option>
              {accounts.data?.filter((a) => a.is_active).map((a) => <option key={a.id} value={a.id}>{a.kind === "custody" ? `${a.name} (partner holds it)` : a.name}</option>)}
            </select>
          </label>
          <label>Amount<input inputMode="decimal" value={amount} onChange={(e) => { setAmount(e.target.value); setDone(null); }} /></label>
          <label>Date<input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
          <WriteButton type="button" data-save disabled={!can} onClick={save}>Save payment</WriteButton>
        </div>
        {preview.data && (
          <div aria-label="This payment will settle">
            <strong>This payment will settle (oldest first):</strong>
            <ul>
              {preview.data.settles.map((s) => (
                <li key={s.number}>{s.number}: {money(s.applied)} ({s.status_after === "paid" ? "paid in full" : `${money(s.due_after)} still due`})</li>
              ))}
              {Number(preview.data.becomes_credit) > 0 && <li>{money(preview.data.becomes_credit)} becomes customer credit</li>}
            </ul>
          </div>
        )}
        {done && <p role="status">{done}</p>}
        {error && <p role="alert" className="error">{error}</p>}
      </form>
      {list.data && <p>{list.data.count} payments · total {money(list.data.total)}</p>}
      <table>
        <thead><tr><th>Number</th><th>Date</th><th>Customer</th><th>Into</th><th className="num">Amount</th><th>Status</th><th /></tr></thead>
        <tbody>
          {list.data?.rows.map((r) => (
            <tr key={r.id}>
              <td>{r.number}</td><td>{r.doc_date}</td><td>{r.customer}</td><td>{r.financial_account}</td>
              <td className="num">{money(r.amount)}</td><td><span className="badge">{r.status}</span></td>
              <td>{r.status === "approved" && <Link to={`/payments/${r.id}/receipt`}>Receipt</Link>}{r.status === "pending" && <EditPending url={`/api/payments/${r.id}/`} onDone={() => qc.invalidateQueries()} />}</td>
            </tr>
          ))}
        </tbody>
      </table>

      {me && (
        <>
          <h2>Refund a customer's credit</h2>
          <p>Pays back money the customer has paid in advance. Never more than their credit.</p>
          <DocForm me={me} url="/api/payments/refunds/" label="Save refund"
            fields={[
              { name: "customer", label: "Customer", kind: "select", required: true,
                options: (customers.data ?? []).filter((c) => c.is_active && Number(c.credit) > 0).map((c) => ({ value: String(c.id), label: `${c.name} (credit ${money(c.credit)})` })) },
              { name: "account", label: "Paid from", kind: "select", required: true, options: accountOptions(acc.data) },
              { name: "amount", label: "Amount", kind: "money", required: true },
              { name: "doc_date", label: "Date", kind: "date", required: true, initial: today() },
              { name: "memo", label: "Note", kind: "text" },
            ]}
            build={(v) => ({ customer_id: Number(v.customer), financial_account_id: Number(v.account), amount: v.amount, doc_date: v.doc_date, memo: v.memo })} />
          {refunds.data && refunds.data.rows.length > 0 && (
            <table aria-label="Refunds">
              <thead><tr><th>Number</th><th>Date</th><th>What</th><th className="num">Amount</th><th>Status</th><th /></tr></thead>
              <tbody>
                {refunds.data.rows.map((r) => (
                  <tr key={r.id}>
                    <td>{r.number}</td><td>{r.doc_date}</td><td>{r.summary}</td><td className="num">{money(r.amount)}</td>
                    <td><span className="badge">{r.status}</span></td>
                    <td>{r.status === "pending" && <EditPending url={`/api/payments/refunds/${r.id}/`} onDone={() => qc.invalidateQueries()} />}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </section>
  );
}
