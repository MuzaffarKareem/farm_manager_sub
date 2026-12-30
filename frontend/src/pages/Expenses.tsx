import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Me, api, get, newKey } from "../api";
import { money } from "../lib/money";
import { DocForm, EditPending, Listing, accountOptions, today, useAccounts } from "./kit";

interface Head { id: number; name: string; code: string; is_active: boolean }
interface Row { id: number; number: string; doc_date: string; status: string; summary: string; memo: string; amount: string; head: string }
interface Partner { id: number; name: string; is_active: boolean }

export default function Expenses({ me }: { me: Me }) {
  const qc = useQueryClient();
  const accounts = useAccounts();
  const heads = useQuery({ queryKey: ["heads"], queryFn: () => get<Head[]>("/api/expenses/heads/") });
  const partners = useQuery({ queryKey: ["partners"], queryFn: () => get<{ rows: Partner[] }>("/api/partners/") });
  const [head, setHead] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [newHead, setNewHead] = useState("");
  const [error, setError] = useState<string | null>(null);

  const q = new URLSearchParams();
  if (head) q.set("head", head);
  if (from) q.set("from", from);
  if (to) q.set("to", to);
  const list = useQuery({ queryKey: ["expenses", q.toString()], queryFn: () => get<Listing<Row>>(`/api/expenses/expenses/?${q}`) });
  const totals = useQuery({
    queryKey: ["totals", from, to],
    queryFn: () => get<{ rows: { head_id: number; head: string; total: string }[]; total: string }>(
      `/api/expenses/totals/?${new URLSearchParams({ ...(from ? { from } : {}), ...(to ? { to } : {}) })}`),
  });
  const active = heads.data?.filter((h) => h.is_active) ?? [];

  async function addHead() {
    try { await api("POST", "/api/expenses/heads/", { name: newHead }, newKey()); setNewHead(""); setError(null); qc.invalidateQueries(); }
    catch (e) { setError((e as Error).message); }
  }
  async function toggle(h: Head) {
    try { await api("POST", `/api/expenses/heads/${h.id}/${h.is_active ? "deactivate" : "activate"}/`); setError(null); qc.invalidateQueries(); }
    catch (e) { setError((e as Error).message); }
  }

  // "Paid from" has three choices: an account (cash, bank or a partner's custody) or a partner
  // who paid out of their own pocket (the farm then owes them).
  const paidFrom = [
    ...accountOptions(accounts.data).map((o) => ({ value: `a:${o.value}`, label: o.label })),
    ...(partners.data?.rows.filter((p) => p.is_active) ?? []).map((p) => ({ value: `p:${p.id}`, label: `Paid personally by ${p.name}` })),
  ];

  return (
    <section>
      <h1>Expenses</h1>
      <p className="page-sub muted">Everything the farm spends, by head.</p>
      {error && <p role="alert" className="error">{error}</p>}
      <DocForm me={me} url="/api/expenses/expenses/" label="Save expense"
        fields={[
          { name: "head", label: "Head", kind: "select", required: true, options: active.map((h) => ({ value: String(h.id), label: h.name })) },
          { name: "paid", label: "Paid from", kind: "select", required: true, options: paidFrom },
          { name: "amount", label: "Amount", kind: "money", required: true },
          { name: "doc_date", label: "Date", kind: "date", required: true, initial: today() },
          { name: "memo", label: "Note", kind: "text" },
        ]}
        build={(v) => ({
          head_id: Number(v.head), amount: v.amount, doc_date: v.doc_date, memo: v.memo,
          ...(v.paid.startsWith("p:") ? { paid_by_partner_id: Number(v.paid.slice(2)) } : { financial_account_id: Number(v.paid.slice(2)) }),
        })} />

      <div className="row">
        <label>Show head
          <select value={head} onChange={(e) => setHead(e.target.value)}>
            <option value="">All heads</option>
            {heads.data?.map((h) => <option key={h.id} value={h.id}>{h.name}</option>)}
          </select>
        </label>
        <label>From<input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label>To<input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
      </div>
      {list.data && <p>{list.data.count} expenses · total {money(list.data.total)}</p>}
      <table>
        <thead><tr><th>Number</th><th>Date</th><th>What</th><th className="num">Amount</th><th>Status</th><th /></tr></thead>
        <tbody>
          {list.data?.rows.map((r) => (
            <tr key={r.id}>
              <td>{r.number}</td><td>{r.doc_date}</td><td>{r.summary}{r.memo ? ` · ${r.memo}` : ""}</td>
              <td className="num">{money(r.amount)}</td><td><span className="badge">{r.status}</span></td>
              <td>{r.status === "pending" && <EditPending url={`/api/expenses/expenses/${r.id}/`} onDone={() => qc.invalidateQueries()} />}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h2>Totals by head</h2>
      <table aria-label="Totals by head">
        <thead><tr><th>Head</th><th className="num">Spent</th></tr></thead>
        <tbody>
          {totals.data?.rows.map((r) => <tr key={r.head_id}><td>{r.head}</td><td className="num">{money(r.total)}</td></tr>)}
          {totals.data && <tr><th>All heads</th><th className="num">{money(totals.data.total)}</th></tr>}
        </tbody>
      </table>

      <h2>Heads</h2>
      <div className="row">
        {heads.data?.map((h) => (
          <span key={h.id} className="badge">{h.code} {h.name}{!h.is_active && " (inactive)"}{" "}
            <WriteButton className="secondary" onClick={() => toggle(h)}>{h.is_active ? "Deactivate" : "Activate"}</WriteButton></span>
        ))}
      </div>
      <div className="row">
        <label>New head<input value={newHead} onChange={(e) => setNewHead(e.target.value)} /></label>
        <WriteButton disabled={!newHead.trim()} onClick={addHead}>Add head</WriteButton>
      </div>
    </section>
  );
}
