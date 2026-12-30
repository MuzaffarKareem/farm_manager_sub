import { useQuery } from "@tanstack/react-query";
import { useParams } from "react-router-dom";
import { get, Me } from "../api";

interface Data {
  currency: string; pay_instructions: string; seller: { name: string; details: string };
  invoices: { number: string; kind: string; plan: string; amount: string; due_date: string | null; for: string | null; outstanding: string | null; date: string | null }[];
}

/** The Owner's own bill from the service, on one printable page (design 16). */
export default function SubscriptionInvoice({ me }: { me: Me }) {
  const { number } = useParams();
  const page = useQuery({ queryKey: ["subscription"], queryFn: () => get<Data>("/api/subscription/") });
  const d = page.data;
  const bill = d?.invoices.find((i) => i.number === number);
  if (!d) return <p>Loading…</p>;
  if (!bill) return <p role="alert">No such bill.</p>;
  const credit = bill.kind === "credit_note";
  return (
    <section className="receipt">
      <button className="no-print" onClick={() => window.print()}>Print</button>
      <h1>{credit ? "Credit note" : "Invoice"} {bill.number}</h1>
      {d.seller.name && <p><strong>{d.seller.name}</strong></p>}
      {d.seller.details && <p className="pre">{d.seller.details}</p>}
      <p>To: {me.farm}{me.address ? `, ${me.address}` : ""}</p>
      <p>Date: {bill.date}{bill.due_date ? `. Due: ${bill.due_date}` : ""}</p>
      <table>
        <thead><tr><th>For</th><th>Amount</th></tr></thead>
        <tbody><tr><td>{credit ? `Credit for ${bill.for}` : `${bill.plan} plan`}</td><td className="num">{d.currency} {bill.amount}</td></tr></tbody>
      </table>
      {!credit && <p>Still to pay: {d.currency} {bill.outstanding}</p>}
      {!credit && d.pay_instructions && <><h2>How to pay</h2><p className="pre">{d.pay_instructions}</p><p>Quote {bill.number} with your payment.</p></>}
    </section>
  );
}
