import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, Me, api, get, newKey } from "../api";
import { fromCents, money, toCents } from "../lib/money";
import { enterMovesNext } from "../lib/enterNext";
import { Amount, today, useAccounts } from "./kit";

export const NOTES = [5000, 1000, 500, 100, 50, 20, 10] as const;

interface Count {
  id: number; count_date: string; notes: Record<string, number>; coins: string;
  counted_total: string; books_total: string; difference: string; memo: string; financial_account_id: number;
}

/** Counted cash by denomination against the books (FR-K5). Saving posts nothing; a difference
 *  can then be turned into an adjustment for the Owner to approve. */
export function countedCents(qty: Record<number, string>, coins: string): number | null {
  let total = 0;
  for (const d of NOTES) {
    const t = (qty[d] ?? "").trim();
    if (t === "") continue;
    if (!/^\d+$/.test(t)) return null;
    total += d * 100 * Number(t);
  }
  const c = coins.trim() === "" ? 0 : toCents(coins);
  return c === null ? null : total + c;
}

export default function CashCount({ me }: { me: Me }) {
  const qc = useQueryClient();
  const accounts = useAccounts();
  const cash = accounts.data?.find((a) => a.kind === "farm_cash");
  const history = useQuery({ queryKey: ["counts"], queryFn: () => get<Count[]>("/api/cash/counts/") });
  const [qty, setQty] = useState<Record<number, string>>({});
  const [coins, setCoins] = useState("");
  const [date, setDate] = useState(today);
  const [memo, setMemo] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [key, setKey] = useState(newKey);

  const counted = countedCents(qty, coins);
  const books = cash ? toCents(cash.balance.replace("-", "")) : null;
  const booksCents = books === null ? null : cash!.balance.startsWith("-") ? -books : books;
  const diff = counted !== null && booksCents !== null ? counted - booksCents : null;

  async function save() {
    if (!cash) return;
    setError(null);
    try {
      const notes = Object.fromEntries(NOTES.filter((d) => (qty[d] ?? "").trim()).map((d) => [String(d), qty[d].trim()]));
      await api("POST", "/api/cash/counts/", { financial_account_id: cash.id, count_date: date, notes, coins: coins || undefined, memo });
      setDone("Count saved. It posts nothing."); setQty({}); setCoins(""); setMemo(""); setKey(newKey());
      qc.invalidateQueries();
    } catch (e) { setDone(null); setError(e instanceof ApiError ? e.message : "Could not save."); }
  }

  async function adjust(c: Count) {
    const d = Number(c.difference);
    if (!d) return;
    try {
      await api("POST", "/api/cash/adjustments/", {
        financial_account_id: c.financial_account_id, direction: d > 0 ? "over" : "short",
        amount: Math.abs(d).toFixed(2), doc_date: c.count_date, memo: `From count of ${c.count_date}`, count_id: c.id,
        ...(me.role === "owner" ? { approve_now: false } : {}),
      }, newKey());
      setDone("Adjustment saved and waiting for the Owner's approval."); qc.invalidateQueries();
    } catch (e) { setError(e instanceof ApiError ? e.message : "Could not save."); }
  }

  return (
    <section>
      <h1>Count the cash</h1>
      <form className="card" onKeyDown={enterMovesNext} onSubmit={(e) => e.preventDefault()}>
        <div className="row">
          {NOTES.map((d) => (
            <label key={d}>{d} notes
              <input inputMode="numeric" value={qty[d] ?? ""} onChange={(e) => setQty({ ...qty, [d]: e.target.value })} style={{ width: 90 }} />
            </label>
          ))}
          <label>Coins (amount)<input inputMode="decimal" value={coins} onChange={(e) => setCoins(e.target.value)} style={{ width: 100 }} /></label>
          <label>Date<input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
          <label>Note<input value={memo} onChange={(e) => setMemo(e.target.value)} /></label>
        </div>
        <div className="tiles">
          <div className="tile">Counted<br /><strong>{counted === null ? "—" : money(fromCents(counted))}</strong></div>
          <div className="tile">Books say<br /><strong>{cash ? money(cash.balance) : "—"}</strong></div>
          <div className={`tile${diff ? " bad" : ""}`}>Difference<br /><strong>{diff === null ? "—" : money(fromCents(diff))}</strong></div>
        </div>
        <WriteButton type="button" data-save disabled={counted === null || !cash} onClick={save}>Save count</WriteButton>
        {counted === null && <p className="error">Notes are whole numbers; coins are an amount.</p>}
        {done && <p role="status">{done}</p>}
        {error && <p role="alert" className="error">{error}</p>}
      </form>
      <h2>Earlier counts</h2>
      <table>
        <thead><tr><th>Date</th><th className="num">Counted</th><th className="num">Books</th><th className="num">Difference</th><th>Note</th><th /></tr></thead>
        <tbody>
          {history.data?.map((c) => (
            <tr key={c.id}>
              <td>{c.count_date}</td><td className="num">{money(c.counted_total)}</td><td className="num">{money(c.books_total)}</td>
              <td className="num"><Amount value={c.difference} /></td><td>{c.memo}</td>
              <td>{Number(c.difference) !== 0 && <WriteButton className="secondary" onClick={() => adjust(c)}>Adjust the books</WriteButton>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
