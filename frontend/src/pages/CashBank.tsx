import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Me, api, get } from "../api";
import { Amount, DocForm, EditPending, Listing, accountOptions, useAccounts } from "./kit";
import { money } from "../lib/money";

interface Row { id: number; number: string; doc_date: string; status: string; memo: string; summary?: string; amount: string; [k: string]: unknown }
type Tab = "transfers" | "opening-balances" | "adjustments";
const TITLES: Record<Tab, string> = { transfers: "Transfer", "opening-balances": "Opening balance", adjustments: "Adjustment" };

export default function CashBank({ me }: { me: Me }) {
  const qc = useQueryClient();
  const accounts = useAccounts();
  const [tab, setTab] = useState<Tab>("transfers");
  const [bank, setBank] = useState("");
  const [error, setError] = useState<string | null>(null);
  const list = useQuery({ queryKey: ["cashdocs", tab], queryFn: () => get<Listing<Row>>(`/api/cash/${tab}/`) });
  const all = accountOptions(accounts.data);
  const cashBank = accountOptions(accounts.data, (a) => a.holds_cash);
  const negative = accounts.data?.filter((a) => a.negative) ?? [];

  async function addBank() {
    try { await api("POST", "/api/cash/accounts/", { name: bank }); setBank(""); setError(null); qc.invalidateQueries(); }
    catch (e) { setError((e as Error).message); }
  }
  async function toggle(id: number, active: boolean) {
    try { await api("POST", `/api/cash/accounts/${id}/${active ? "deactivate" : "activate"}/`); setError(null); qc.invalidateQueries(); }
    catch (e) { setError((e as Error).message); }
  }
  const num = (v: string) => Number(v);

  return (
    <section>
      <h1>Cash &amp; bank</h1>
      <p className="page-sub muted">Farm Cash, bank accounts, transfers and cash counts.</p>
      {error && <p role="alert" className="error">{error}</p>}
      <div className="tiles">
        {accounts.data?.filter((a) => a.is_active).map((a) => (
          <div key={a.id} className={`tile${a.negative ? " bad" : ""}`}>
            <div>{a.name}</div><strong><Amount value={a.balance} /></strong>
            {a.negative && <div><span className="flag">{a.kind === "custody" ? "Farm owes partner" : "Below zero"}</span></div>}
          </div>
        ))}
      </div>
      {negative.length > 0 && <p className="error">{negative.length} account(s) are below zero. Settle custody from the Partners page.</p>}
      <table>
        <thead><tr><th>Account</th><th>Kind</th><th className="num">Balance</th><th /></tr></thead>
        <tbody>
          {accounts.data?.map((a) => (
            <tr key={a.id}>
              <td>{a.name}{!a.is_active && " (inactive)"}</td>
              <td>{a.kind === "farm_cash" ? "Farm Cash" : a.kind === "bank" ? "Bank" : "Partner custody"}</td>
              <td className="num"><Amount value={a.balance} /></td>
              <td>
                <Link to={`/cash/accounts/${a.id}/statement`}>Statement</Link>{" "}
                {a.kind === "bank" && <button className="secondary" onClick={() => toggle(a.id, a.is_active)}>{a.is_active ? "Deactivate" : "Activate"}</button>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="row" style={{ marginTop: 8 }}>
        <label>New bank account<input value={bank} onChange={(e) => setBank(e.target.value)} /></label>
        <WriteButton disabled={!bank.trim()} onClick={addBank}>Add bank</WriteButton>
        <Link to="/cash/count">Count the cash</Link>
      </div>

      <h2>Move or correct money</h2>
      <div className="tabs">
        {(Object.keys(TITLES) as Tab[]).map((t) => (
          <button key={t} className={tab === t ? "on" : "secondary"} onClick={() => setTab(t)}>{TITLES[t]}</button>
        ))}
      </div>
      {tab === "transfers" && (
        <DocForm me={me} url="/api/cash/transfers/" label="Save transfer"
          fields={[
            { name: "from", label: "From", kind: "select", options: all, required: true },
            { name: "to", label: "To", kind: "select", options: all, required: true },
            { name: "amount", label: "Amount", kind: "money", required: true },
            { name: "doc_date", label: "Date", kind: "date", required: true },
            { name: "memo", label: "Note", kind: "text" },
          ]}
          build={(v) => ({ from_account_id: num(v.from), to_account_id: num(v.to), amount: v.amount, doc_date: v.doc_date, memo: v.memo })} />
      )}
      {tab === "opening-balances" && (
        <DocForm me={me} url="/api/cash/opening-balances/" label="Save opening balance"
          fields={[
            { name: "account", label: "Account", kind: "select", options: all, required: true },
            { name: "amount", label: "Amount held at go-live", kind: "money", required: true },
            { name: "doc_date", label: "Date", kind: "date", required: true },
            { name: "memo", label: "Note", kind: "text" },
          ]}
          build={(v) => ({ financial_account_id: num(v.account), amount: v.amount, doc_date: v.doc_date, memo: v.memo })} />
      )}
      {tab === "adjustments" && (
        <DocForm me={me} url="/api/cash/adjustments/" label="Save adjustment"
          fields={[
            { name: "account", label: "Account", kind: "select", options: cashBank, required: true },
            { name: "direction", label: "Cash is", kind: "select", required: true,
              options: [{ value: "over", label: "Over (more than the books)" }, { value: "short", label: "Short (less than the books)" }] },
            { name: "amount", label: "Amount", kind: "money", required: true },
            { name: "doc_date", label: "Date", kind: "date", required: true },
            { name: "memo", label: "Note", kind: "text" },
          ]}
          build={(v) => ({ financial_account_id: num(v.account), direction: v.direction, amount: v.amount, doc_date: v.doc_date, memo: v.memo })} />
      )}
      {list.data && <p>{list.data.count} entries · total {money(list.data.total)}</p>}
      <table>
        <thead><tr><th>Number</th><th>Date</th><th>What</th><th className="num">Amount</th><th>Status</th><th /></tr></thead>
        <tbody>
          {list.data?.rows.map((r) => (
            <tr key={r.id}>
              <td>{r.number}</td><td>{r.doc_date}</td><td>{r.summary ?? r.memo}</td>
              <td className="num">{money(r.amount)}</td><td><span className="badge">{r.status}</span></td>
              <td>{r.status === "pending" && <EditPending url={`/api/cash/${tab}/${r.id}/`} onDone={() => qc.invalidateQueries()} />}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
