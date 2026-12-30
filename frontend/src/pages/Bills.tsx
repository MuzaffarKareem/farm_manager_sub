import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { get } from "../api";
import { money } from "../lib/money";
import type { Vendor } from "./Vendors";

interface Row {
  id: number; number: string; doc_date: string; status: string; vendor: string; vendor_bill_no: string;
  net_total: string; paid: string | null; due: string | null; paid_status: string | null; duplicate_of: string[];
}
const STATUS: Record<string, string> = { paid: "Paid", partly_paid: "Partly paid", unpaid: "Unpaid" };

export default function Bills() {
  const vendors = useQuery({ queryKey: ["vendors"], queryFn: () => get<Vendor[]>("/api/purchases/vendors/") });
  const [vendor, setVendor] = useState("");
  const [paid, setPaid] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const q = new URLSearchParams();
  if (vendor) q.set("vendor", vendor);
  if (paid) q.set("paid_status", paid);
  if (from) q.set("from", from);
  if (to) q.set("to", to);
  const list = useQuery({ queryKey: ["bills", q.toString()], queryFn: () => get<{ rows: Row[]; count: number; total: string; still_owed: string }>(`/api/purchases/bills/?${q}`) });
  return (
    <section>
      <h1>Purchase bills</h1>
      <p className="page-sub muted">Bills from vendors for feed, medicine and other supplies.</p>
      <p><Link to="/bills/new"><button>New bill</button></Link></p>
      <div className="row">
        <label>Vendor
          <select value={vendor} onChange={(e) => setVendor(e.target.value)}>
            <option value="">All vendors</option>
            {vendors.data?.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
          </select>
        </label>
        <label>Paid status
          <select value={paid} onChange={(e) => setPaid(e.target.value)}>
            <option value="">Any</option><option value="unpaid">Unpaid</option>
            <option value="partly_paid">Partly paid</option><option value="paid">Paid</option>
          </select>
        </label>
        <label>From<input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label>To<input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
      </div>
      {list.data && <p>{list.data.count} bills · total {money(list.data.total)} · still owed {money(list.data.still_owed)}</p>}
      <table>
        <thead><tr><th>Number</th><th>Date</th><th>Vendor</th><th>Their bill no.</th><th className="num">Total</th><th className="num">Still due</th><th>Status</th><th /></tr></thead>
        <tbody>
          {list.data?.rows.map((r) => (
            <tr key={r.id}>
              <td>{r.number}</td><td>{r.doc_date}</td><td>{r.vendor}</td>
              <td>{r.vendor_bill_no}{r.duplicate_of.length > 0 && <span className="flag" role="note"> repeated</span>}</td>
              <td className="num">{money(r.net_total)}</td><td className="num">{r.due === null ? "" : money(r.due)}</td>
              <td><span className="badge">{r.status}</span>{r.paid_status && <> <span className="badge">{STATUS[r.paid_status]}</span></>}</td>
              <td>{r.status === "pending" && <Link to={`/bills/${r.id}/edit`}>Edit</Link>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
