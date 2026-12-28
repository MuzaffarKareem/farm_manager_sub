import { BrandLogo } from "../lib/brand";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "react-router-dom";
import { Me, get } from "../api";
import { money } from "../lib/money";

interface P { number: string; doc_date: string; customer: string; financial_account: string; amount: string; status: string }

export default function PaymentReceipt({ me }: { me: Me }) {
  const { id } = useParams();
  const q = useQuery({ queryKey: ["payment", id], queryFn: () => get<P>(`/api/payments/${id}/`) });
  if (q.error) return <p role="alert" className="error">{(q.error as Error).message}</p>;
  const p = q.data;
  if (!p) return <p>Loading…</p>;
  return (
    <section className="sheet receipt">
      <h2><BrandLogo />{me.farm}</h2>
      <p>{me.address} {me.phone}</p>
      <h3>Receipt {p.number}</h3>
      <p>{p.doc_date}</p>
      <p>Received from {p.customer}</p>
      <p><strong>{money(p.amount)}</strong> into {p.financial_account}</p>
      <button className="no-print" onClick={() => window.print()}>Print receipt</button>
    </section>
  );
}
