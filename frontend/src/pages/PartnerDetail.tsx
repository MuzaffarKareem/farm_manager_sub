import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Me, api, get, newKey } from "../api";
import { money } from "../lib/money";
import type { PartnerRow } from "./Partners";
import { Amount, DocForm, EditPending, Listing, accountOptions, today, useAccounts } from "./kit";

interface Row { id: number; number: string; doc_date: string; status: string; summary: string; amount: string }

export default function PartnerDetail({ me }: { me: Me }) {
  const { id } = useParams();
  const qc = useQueryClient();
  const accounts = useAccounts();
  const p = useQuery({ queryKey: ["partner", id], queryFn: () => get<PartnerRow>(`/api/partners/${id}/`) });
  const wdr = useQuery({ queryKey: ["wdr", id], queryFn: () => get<Listing<Row>>(`/api/partners/withdrawals/?partner=${id}`) });
  const rmb = useQuery({ queryKey: ["rmb", id], queryFn: () => get<Listing<Row>>(`/api/expenses/reimbursements/?partner=${id}`) });
  const [from, setFrom] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const pid = Number(id);
  if (!p.data) return <p>{p.error ? (p.error as Error).message : "Loading…"}</p>;
  const b = p.data.balances;
  const own = accounts.data?.find((a) => a.partner_id === pid);

  async function settle() {
    try {
      const t = await api<{ number: string; status: string }>("POST", `/api/partners/${id}/settle-custody/`,
        { from_account_id: Number(from), doc_date: today(), ...(me.role === "owner" ? { approve_now: true } : {}) }, newKey());
      setMsg(`${t.number} ${t.status === "approved" ? "approved: custody settled." : "saved and waiting for the Owner's approval."}`);
      setError(null); qc.invalidateQueries();
    } catch (e) { setMsg(null); setError((e as Error).message); }
  }
  async function deactivate() {
    try { await api("POST", `/api/partners/${id}/${p.data!.is_active ? "deactivate" : "activate"}/`); setError(null); qc.invalidateQueries(); }
    catch (e) { setError((e as Error).message); }
  }

  return (
    <section>
      <h1>{p.data.name}</h1>
      <div className="tiles">
        <div className={`tile${p.data.flags.custody_negative ? " bad" : ""}`}>Custody<br /><strong><Amount value={b.custody} flag="Farm owes partner" /></strong><br />
          <Link to={`/partners/${id}/statement/custody`}>Statement</Link></div>
        <div className={`tile${p.data.flags.payable_negative ? " bad" : ""}`}>Owed to partner<br /><strong><Amount value={b.payable} flag="Overpaid" /></strong><br />
          <Link to={`/partners/${id}/statement/payable`}>Statement</Link></div>
        <div className={`tile${p.data.flags.profit_negative ? " bad" : ""}`}>Profit / drawings<br /><strong><Amount value={b.profit} flag="Over-drawn" /></strong><br />
          <Link to={`/partners/${id}/statement/profit`}>Statement</Link></div>
      </div>
      {msg && <p role="status">{msg}</p>}
      {error && <p role="alert" className="error">{error}</p>}

      {p.data.flags.custody_negative && (
        <div className="card">
          <strong>Settle custody:</strong> the farm owes {p.data.name} {money(b.custody.replace("-", ""))}.
          <div className="row">
            <label>Pay from
              <select value={from} onChange={(e) => setFrom(e.target.value)}>
                <option value="">Choose…</option>
                {accountOptions(accounts.data, (a) => a.holds_cash).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
            </label>
            <WriteButton disabled={!from} onClick={settle}>Settle custody</WriteButton>
          </div>
        </div>
      )}

      <h2>Withdrawal</h2>
      <DocForm me={me} url="/api/partners/withdrawals/" label="Save withdrawal"
        fields={[
          { name: "account", label: "Taken from", kind: "select", required: true,
            options: accountOptions(accounts.data, (a) => a.holds_cash || a.partner_id === pid) },
          { name: "amount", label: "Amount", kind: "money", required: true },
          { name: "doc_date", label: "Date", kind: "date", required: true },
          { name: "memo", label: "Note", kind: "text" },
        ]}
        build={(v) => ({ partner_id: pid, financial_account_id: Number(v.account), amount: v.amount, doc_date: v.doc_date, memo: v.memo })} />
      {own && <p className="no-print">Their own custody account is “{own.name}”.</p>}

      <h2>Reimbursement</h2>
      <p>Pays back money the farm owes {p.data.name}. It is not an expense.</p>
      <DocForm me={me} url="/api/expenses/reimbursements/" label="Save reimbursement"
        fields={[
          { name: "account", label: "Paid from", kind: "select", required: true, options: accountOptions(accounts.data, (a) => a.holds_cash) },
          { name: "amount", label: "Amount", kind: "money", required: true },
          { name: "doc_date", label: "Date", kind: "date", required: true },
          { name: "memo", label: "Note", kind: "text" },
        ]}
        build={(v) => ({ partner_id: pid, financial_account_id: Number(v.account), amount: v.amount, doc_date: v.doc_date, memo: v.memo })} />

      {([["Withdrawals", wdr.data, "/api/partners/withdrawals"], ["Reimbursements", rmb.data, "/api/expenses/reimbursements"]] as const).map(([title, data, base]) => (
        <div key={title}>
          <h3>{title}</h3>
          <table>
            <thead><tr><th>Number</th><th>Date</th><th>What</th><th className="num">Amount</th><th>Status</th><th /></tr></thead>
            <tbody>
              {data?.rows.map((r) => (
                <tr key={r.id}>
                  <td>{r.number}</td><td>{r.doc_date}</td><td>{r.summary}</td><td className="num">{money(r.amount)}</td>
                  <td><span className="badge">{r.status}</span></td>
                  <td>{r.status === "pending" && <EditPending url={`${base}/${r.id}/`} onDone={() => qc.invalidateQueries()} />}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
      <p><button className="secondary" onClick={deactivate}>{p.data.is_active ? "Make inactive" : "Make active"}</button> (only when all three balances are nil)</p>
    </section>
  );
}
