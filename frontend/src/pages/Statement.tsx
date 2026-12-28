import { BrandLogo } from "../lib/brand";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useParams } from "react-router-dom";
import { Me, get } from "../api";
import { money } from "../lib/money";

interface Row { date: string; document: string; debit: string; credit: string; balance: string; is_reversal?: boolean; account?: string }
interface Data { opening: string; closing: string; rows: Row[]; account?: { name: string }; partner?: { name: string }; vendor?: { name: string }; balance?: string }

export function StatementView({ url, title, me }: { url: string; title: string; me: Me }) {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const q = new URLSearchParams();
  if (from) q.set("from", from);
  if (to) q.set("to", to);
  const sep = url.includes("?") ? "&" : "?";
  const s = useQuery({ queryKey: ["statement", url, from, to], queryFn: () => get<Data>(`${url}${sep}${q}`) });
  return (
    <section className="sheet">
      <h1><BrandLogo />{me.farm}</h1>
      <h2>{title}{s.data?.account ? `: ${s.data.account.name}` : s.data?.partner ? `: ${s.data.partner.name}` : s.data?.vendor ? `: ${s.data.vendor.name}` : ""}</h2>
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

export function AccountStatement({ me }: { me: Me }) {
  const { id } = useParams();
  return <StatementView me={me} url={`/api/cash/accounts/${id}/statement/`} title="Account statement" />;
}

const NAMES: Record<string, string> = { custody: "Custody", payable: "Owed to partner", profit: "Profit and drawings" };
export function PartnerStatement({ me }: { me: Me }) {
  const { id, balance = "custody" } = useParams();
  return <StatementView me={me} url={`/api/partners/${id}/statement/?balance=${balance}`} title={NAMES[balance] ?? "Statement"} />;
}

export function VendorStatement({ me }: { me: Me }) {
  const { id } = useParams();
  return <StatementView me={me} url={`/api/purchases/vendors/${id}/statement/`} title="Vendor statement (credit = we owe them)" />;
}
