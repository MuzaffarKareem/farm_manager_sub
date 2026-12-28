import { BrandLogo } from "../lib/brand";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useParams } from "react-router-dom";
import { Me, get } from "../api";
import { money } from "../lib/money";

interface Statement {
  customer: { name: string; phone: string; address: string };
  opening: string; closing: string;
  rows: { date: string; entry: string; document: string; source_type: string; is_reversal: boolean;
          debit: string; credit: string; balance: string }[];
}

export default function CustomerStatement({ me }: { me: Me }) {
  const { id } = useParams();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const q = new URLSearchParams();
  if (from) q.set("from", from);
  if (to) q.set("to", to);
  const s = useQuery({
    queryKey: ["statement", id, from, to],
    queryFn: () => get<Statement>(`/api/masters/customers/${id}/statement/?${q}`),
  });
  return (
    <section className="sheet">
      <h1><BrandLogo />{me.farm}</h1>
      <p>{me.address} {me.phone}</p>
      <h2>Statement: {s.data?.customer.name}</h2>
      <div className="row no-print">
        <label>From<input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label>To<input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
        <button onClick={() => window.print()}>Print</button>
      </div>
      {s.error && <p role="alert" className="error">{(s.error as Error).message}</p>}
      {s.data && (
        <table>
          <thead><tr><th>Date</th><th>Document</th><th className="num">Debit</th><th className="num">Credit</th><th className="num">Balance</th></tr></thead>
          <tbody>
            <tr><td colSpan={4}>Opening balance</td><td className="num">{money(s.data.opening)}</td></tr>
            {s.data.rows.map((r, i) => (
              <tr key={i}>
                <td>{r.date}</td><td>{r.document}{r.is_reversal && " (reversal)"}</td>
                <td className="num">{Number(r.debit) ? money(r.debit) : ""}</td>
                <td className="num">{Number(r.credit) ? money(r.credit) : ""}</td>
                <td className="num">{money(r.balance)}</td>
              </tr>
            ))}
            <tr><th colSpan={4}>Closing balance</th><th className="num">{money(s.data.closing)}</th></tr>
          </tbody>
        </table>
      )}
    </section>
  );
}
