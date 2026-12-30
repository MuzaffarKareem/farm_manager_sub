import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { get } from "../api";
import { money } from "../lib/money";

export interface InvoiceRow {
  id: number; number: string; doc_date: string; status: string; customer: string;
  net_total: string; paid: string | null; due: string | null; paid_status: string | null;
}
const PAID: Record<string, string> = { paid: "Paid", partly_paid: "Partly paid", unpaid: "Unpaid" };

export default function Invoices() {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [paid, setPaid] = useState("");
  const q = new URLSearchParams();
  if (from) q.set("from", from);
  if (to) q.set("to", to);
  if (paid) q.set("paid_status", paid);
  const list = useQuery({
    queryKey: ["invoices", from, to, paid],
    queryFn: () => get<{ rows: InvoiceRow[]; count: number; total: string; still_owed: string }>(`/api/sales/invoices/?${q}`),
  });
  return (
    <section>
      <h1>Invoices</h1>
      <p className="page-sub muted">Sales invoices, what was paid and what is still owed.</p>
      <div className="row">
        <label>From<input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label>To<input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
        <label>Paid
          <select value={paid} onChange={(e) => setPaid(e.target.value)}>
            <option value="">All</option><option value="unpaid">Unpaid</option>
            <option value="partly_paid">Partly paid</option><option value="paid">Paid</option>
          </select>
        </label>
        <Link to="/invoices/new"><button>New invoice</button></Link>
      </div>
      {list.data && (
        <p>{list.data.count} invoices · total {money(list.data.total)} · still owed {money(list.data.still_owed)}</p>
      )}
      <table>
        <thead><tr><th>Number</th><th>Date</th><th>Customer</th><th className="num">Total</th><th className="num">Due</th><th>Status</th></tr></thead>
        <tbody>
          {list.data?.rows.map((r) => (
            <tr key={r.id}>
              <td><Link to={`/invoices/${r.id}`}>{r.number}</Link></td>
              <td>{r.doc_date}</td><td>{r.customer}</td>
              <td className="num">{money(r.net_total)}</td>
              <td className="num">{money(r.due)}</td>
              <td><span className="badge">{r.paid_status ? PAID[r.paid_status] : r.status === "pending" ? "Pending approval" : r.status}</span></td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
