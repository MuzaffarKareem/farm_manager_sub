import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { get } from "../api";
import { money } from "../lib/money";
import { EditPending, Listing } from "./kit";

interface Row { id: number; number: string; doc_date: string; status: string; summary: string; invoice_id: number; invoice: string; amount: string }

export default function Returns() {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["returns"], queryFn: () => get<Listing<Row>>("/api/returns/") });
  return (
    <section>
      <h1>Sales returns</h1>
      <p className="page-sub muted">Goods customers sent back and the credit given.</p>
      <p>A return is made from the invoice it belongs to: open the invoice and choose "Return goods".</p>
      {list.data && <p>{list.data.count} returns · total {money(list.data.total)}</p>}
      <table>
        <thead><tr><th>Number</th><th>Date</th><th>What</th><th className="num">Amount</th><th>Status</th><th /></tr></thead>
        <tbody>
          {list.data?.rows.map((r) => (
            <tr key={r.id}>
              <td>{r.number}</td><td>{r.doc_date}</td><td>{r.summary}</td><td className="num">{money(r.amount)}</td>
              <td><span className="badge">{r.status}</span></td>
              <td><Link to={`/invoices/${r.invoice_id}`}>{r.invoice}</Link>{" "}
                {r.status === "pending" && <EditPending noAmount url={`/api/returns/${r.id}/`} onDone={() => qc.invalidateQueries()} />}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
