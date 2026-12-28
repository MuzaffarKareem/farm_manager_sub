import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Me, api, get, newKey } from "../api";
import { fromCents, money, toCents } from "../lib/money";
import type { PartnerRow } from "./Partners";
import { EditPending, Listing, today } from "./kit";

interface Schedule { effective_from: string; shares: { partner_id: number; partner: string; percent: string }[] }
interface Split { rows: { partner_id: number; partner: string; percent: string; amount: string }[]; total: string }
interface Alloc { id: number; number: string; doc_date: string; status: string; summary: string; total: string }

export function sumCents(values: string[]): number | null {
  let t = 0;
  for (const v of values) { const c = toCents(v); if (c === null) return null; t += c; }
  return t;
}

export default function ProfitShares({ me }: { me: Me }) {
  const qc = useQueryClient();
  const partners = useQuery({ queryKey: ["partners"], queryFn: () => get<{ rows: PartnerRow[] }>("/api/partners/") });
  const shares = useQuery({ queryKey: ["shares"], queryFn: () => get<{ schedule: Schedule[] }>("/api/partners/shares/") });
  const allocs = useQuery({ queryKey: ["allocs"], queryFn: () => get<Listing<Alloc>>("/api/partners/allocations/") });
  const active = partners.data?.rows.filter((p) => p.is_active) ?? [];
  const isOwner = me.role === "owner";

  const [effective, setEffective] = useState(today);
  const [pct, setPct] = useState<Record<number, string>>({});
  const [total, setTotal] = useState("");
  const [date, setDate] = useState(today);
  const [memo, setMemo] = useState("");
  const [lines, setLines] = useState<Record<number, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [key, setKey] = useState(newKey);

  const pctSum = sumCents(active.map((p) => pct[p.id] ?? "0"));
  const lineSum = sumCents(active.map((p) => lines[p.id] || "0"));

  async function saveShares() {
    try {
      await api("PUT", "/api/partners/shares/", { effective_from: effective, shares: Object.fromEntries(active.map((p) => [p.id, pct[p.id] ?? "0"])) });
      setError(null); setDone("Shares saved."); qc.invalidateQueries();
    } catch (e) { setDone(null); setError((e as Error).message); }
  }
  async function suggest() {
    try {
      const s = await get<Split>(`/api/partners/suggest-split/?amount=${total}&date=${date}`);
      setLines(Object.fromEntries(s.rows.map((r) => [r.partner_id, r.amount]))); setError(null);
    } catch (e) { setError((e as Error).message); }
  }
  async function saveAllocation() {
    try {
      const body = { doc_date: date, memo, approve_now: true,
        lines: active.filter((p) => toCents(lines[p.id] ?? "")).map((p) => ({ partner_id: p.id, amount: lines[p.id] })) };
      const r = await api<{ number: string; status: string }>("POST", "/api/partners/allocations/", body, key);
      setDone(`${r.number} ${r.status === "approved" ? "saved and approved. No cash moved." : "saved."}`);
      setLines({}); setTotal(""); setKey(newKey()); setError(null); qc.invalidateQueries();
    } catch (e) { setDone(null); setError((e as Error).message); }
  }

  return (
    <section>
      <h1>Profit allocation and shares</h1>
      {error && <p role="alert" className="error">{error}</p>}
      {done && <p role="status">{done}</p>}

      <h2>Shares</h2>
      <p>Shares only suggest a split; they must add up to 100.</p>
      <div className="row">
        <label>From<input type="date" value={effective} onChange={(e) => setEffective(e.target.value)} /></label>
        {active.map((p) => (
          <label key={p.id}>{p.name} %
            <input inputMode="decimal" style={{ width: 80 }} value={pct[p.id] ?? ""} onChange={(e) => setPct({ ...pct, [p.id]: e.target.value })} />
          </label>
        ))}
        <WriteButton disabled={pctSum !== 10000} onClick={saveShares}>Save shares</WriteButton>
        <span>{pctSum === null ? "" : `Total ${fromCents(pctSum)}%`}</span>
      </div>
      {shares.data?.schedule.map((s) => (
        <p key={s.effective_from}>From {s.effective_from}: {s.shares.map((x) => `${x.partner} ${x.percent}%`).join(", ")}</p>
      ))}

      <h2>Allocate profit</h2>
      {!isOwner ? <p>Only the Owner enters a profit allocation.</p> : (
        <form className="card" onSubmit={(e) => e.preventDefault()}>
          <div className="row">
            <label>Date<input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
            <label>Amount to split<input inputMode="decimal" value={total} onChange={(e) => setTotal(e.target.value)} /></label>
            <button type="button" className="secondary" disabled={!toCents(total)} onClick={suggest}>Suggest split</button>
            <label>Note<input value={memo} onChange={(e) => setMemo(e.target.value)} /></label>
          </div>
          <div className="row">
            {active.map((p) => (
              <label key={p.id}>{p.name}
                <input inputMode="decimal" style={{ width: 120 }} value={lines[p.id] ?? ""} onChange={(e) => setLines({ ...lines, [p.id]: e.target.value })} />
              </label>
            ))}
          </div>
          <p>Total allocated: <strong>{lineSum === null ? "—" : money(fromCents(lineSum))}</strong>. No cash moves.</p>
          <button type="button" data-save disabled={!lineSum} onClick={saveAllocation}>Save allocation</button>
        </form>
      )}

      <h2>Allocations</h2>
      <table>
        <thead><tr><th>Number</th><th>Date</th><th>What</th><th className="num">Total</th><th>Status</th><th /></tr></thead>
        <tbody>
          {allocs.data?.rows.map((r) => (
            <tr key={r.id}>
              <td>{r.number}</td><td>{r.doc_date}</td><td>{r.summary}</td><td className="num">{money(r.total)}</td>
              <td><span className="badge">{r.status}</span></td>
              <td>{isOwner && r.status === "pending" && <EditPending noAmount url={`/api/partners/allocations/${r.id}/`} onDone={() => qc.invalidateQueries()} />}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
