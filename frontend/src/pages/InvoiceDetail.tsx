import { BrandLogo } from "../lib/brand";
import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { Me, get } from "../api";
import { money } from "../lib/money";

interface Detail {
  id: number; number: string; doc_date: string; status: string; memo: string; customer: string;
  lines_total: string; discount: string; net_total: string; paid: string | null; due: string | null;
  lines: { position: number; item: string; rate: string; amount: string; parts: Record<string, number> }[];
  payments: { id: number; number: string; status: string; amount: string; financial_account: string }[];
}
const UNIT: Record<string, string> = { box: "Box", tray: "Tray", egg: "Egg", bag: "Bag" };

export default function InvoiceDetail({ me }: { me: Me }) {
  const { id } = useParams();
  const q = useQuery({ queryKey: ["invoice", id], queryFn: () => get<Detail>(`/api/sales/invoices/${id}/`) });
  if (q.error) return <p role="alert" className="error">{(q.error as Error).message}</p>;
  const d = q.data;
  if (!d) return <p>Loading…</p>;
  return (
    <section className="sheet">
      <h1><BrandLogo />{me.farm}</h1>
      <p>{me.address} {me.phone}</p>
      <h2>Invoice {d.number}</h2>
      <p>{d.doc_date} · {d.customer} · <span className="badge">{d.status}</span></p>
      <table>
        <thead><tr><th>Item</th><th>Quantity</th><th className="num">Rate</th><th className="num">Amount</th></tr></thead>
        <tbody>
          {d.lines.map((l) => (
            <tr key={l.position}>
              <td>{l.item}</td>
              <td>{Object.entries(l.parts).map(([u, n]) => `${n} ${UNIT[u] ?? u}`).join(", ")}</td>
              <td className="num">{money(l.rate)}</td><td className="num">{money(l.amount)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="totals">
        <div><span>Lines</span><span>{money(d.lines_total)}</span></div>
        {Number(d.discount) > 0 && <div><span>Discount</span><span>-{money(d.discount)}</span></div>}
        <div><strong>Total</strong><strong>{money(d.net_total)}</strong></div>
        {d.paid !== null && <div><span>Paid so far</span><span>{money(d.paid)}</span></div>}
        {d.due !== null && <div><strong>Still due</strong><strong>{money(d.due)}</strong></div>}
      </div>
      {d.memo && <p>{d.memo}</p>}
      {d.payments.length > 0 && (
        <div className="no-print">
          <h3>Payments received with this invoice</h3>
          <ul>{d.payments.map((p) => <li key={p.id}>{p.number}: {money(p.amount)} into {p.financial_account} ({p.status})</li>)}</ul>
        </div>
      )}
      <button className="no-print" onClick={() => window.print()}>Print (A5)</button>{" "}
      {d.status === "pending" && <Link className="no-print" to={`/invoices/${d.id}/edit`}>Edit while pending</Link>}
      {d.status === "approved" && <Link className="no-print" to={`/invoices/${d.id}/return`}>Return goods</Link>}
    </section>
  );
}
