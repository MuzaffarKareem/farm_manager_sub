import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Me, get } from "../api";
import { money } from "../lib/money";
import { DocForm, EditPending, Listing, accountOptions, today, useAccounts } from "./kit";
import type { Vendor } from "./Vendors";

interface Row { id: number; number: string; doc_date: string; status: string; summary: string; memo: string; amount: string }

export default function VendorPayments({ me }: { me: Me }) {
  const qc = useQueryClient();
  const accounts = useAccounts();
  const vendors = useQuery({ queryKey: ["vendors"], queryFn: () => get<Vendor[]>("/api/purchases/vendors/") });
  const list = useQuery({ queryKey: ["vendor-payments"], queryFn: () => get<Listing<Row>>("/api/purchases/payments/") });
  return (
    <section>
      <h1>Vendor payments</h1>
      <p className="page-sub muted">Money paid to vendors against their bills.</p>
      <p>Paying a vendor is never an expense: it reduces what we owe them.</p>
      <DocForm me={me} url="/api/purchases/payments/" label="Save payment"
        fields={[
          { name: "vendor", label: "Vendor", kind: "select", required: true, options: (vendors.data ?? []).filter((v) => v.is_active).map((v) => ({ value: String(v.id), label: v.name })) },
          { name: "account", label: "Paid from", kind: "select", required: true, options: accountOptions(accounts.data) },
          { name: "amount", label: "Amount", kind: "money", required: true },
          { name: "doc_date", label: "Date", kind: "date", required: true, initial: today() },
          { name: "memo", label: "Note", kind: "text" },
        ]}
        build={(v) => ({ vendor_id: Number(v.vendor), financial_account_id: Number(v.account), amount: v.amount, doc_date: v.doc_date, memo: v.memo })} />
      {list.data && <p>{list.data.count} payments · total {money(list.data.total)}</p>}
      <table>
        <thead><tr><th>Number</th><th>Date</th><th>What</th><th className="num">Amount</th><th>Status</th><th /></tr></thead>
        <tbody>
          {list.data?.rows.map((r) => (
            <tr key={r.id}>
              <td>{r.number}</td><td>{r.doc_date}</td><td>{r.summary}{r.memo ? ` · ${r.memo}` : ""}</td>
              <td className="num">{money(r.amount)}</td><td><span className="badge">{r.status}</span></td>
              <td>{r.status === "pending" && <EditPending url={`/api/purchases/payments/${r.id}/`} onDone={() => qc.invalidateQueries()} />}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
