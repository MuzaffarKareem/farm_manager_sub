import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Me, get } from "../api";
import { money } from "../lib/money";
import { DocForm, EditPending, Listing, accountOptions, useAccounts } from "./kit";

interface Row { id: number; number: string; doc_date: string; status: string; summary: string; memo: string; amount: string }
interface Head { id: number; name: string; is_active: boolean }

/** Money that is not from a customer: a note is required. With a head chosen it is money
 *  returned on that expense; otherwise it is Other Income (FR-K7). */
export default function MoneyIn({ me }: { me: Me }) {
  const qc = useQueryClient();
  const accounts = useAccounts();
  const heads = useQuery({ queryKey: ["heads"], queryFn: () => get<Head[]>("/api/expenses/heads/") });
  const list = useQuery({ queryKey: ["moneyin"], queryFn: () => get<Listing<Row>>("/api/expenses/money-in/") });
  return (
    <section>
      <h1>Money in</h1>
      <p>For money that is not a customer payment. Say where it came from in the note.</p>
      <DocForm me={me} url="/api/expenses/money-in/" label="Save money in"
        fields={[
          { name: "account", label: "Into", kind: "select", required: true, options: accountOptions(accounts.data) },
          { name: "amount", label: "Amount", kind: "money", required: true },
          { name: "doc_date", label: "Date", kind: "date", required: true },
          { name: "memo", label: "Where from (required)", kind: "text", required: true },
          { name: "head", label: "Returned on expense head (optional)", kind: "select",
            options: heads.data?.filter((h) => h.is_active).map((h) => ({ value: String(h.id), label: h.name })) },
        ]}
        build={(v) => ({
          financial_account_id: Number(v.account), amount: v.amount, doc_date: v.doc_date, memo: v.memo,
          ...(v.head ? { head_id: Number(v.head) } : {}),
        })} />
      {list.data && <p>{list.data.count} entries · total {money(list.data.total)}</p>}
      <table>
        <thead><tr><th>Number</th><th>Date</th><th>What</th><th>Note</th><th className="num">Amount</th><th>Status</th><th /></tr></thead>
        <tbody>
          {list.data?.rows.map((r) => (
            <tr key={r.id}>
              <td>{r.number}</td><td>{r.doc_date}</td><td>{r.summary}</td><td>{r.memo}</td>
              <td className="num">{money(r.amount)}</td><td><span className="badge">{r.status}</span></td>
              <td>{r.status === "pending" && <EditPending url={`/api/expenses/money-in/${r.id}/`} onDone={() => qc.invalidateQueries()} />}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
