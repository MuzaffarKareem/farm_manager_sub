import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, Me, api, get, newKey } from "../api";
import { enterMovesNext } from "../lib/enterNext";
import { EGGS_PER_BOX, EGGS_PER_TRAY, eggLineCents, feedLineCents, fromCents, money } from "../lib/money";
import { today } from "./kit";

interface Left { item_id: number; item: string; kind: "egg" | "feed"; sold: number; returned: number; left: number; rate: string }
interface Returnable { items: Left[]; money_left: string }
interface Entry { box: string; tray: string; egg: string; bag: string; rate: string }
const blank = (rate: string): Entry => ({ box: "", tray: "", egg: "", bag: "", rate });
const n = (t: string) => (/^\d+$/.test(t.trim()) ? Number(t) : t.trim() === "" ? 0 : NaN);

export const unitsOf = (it: Left, e: Entry) =>
  it.kind === "feed" ? n(e.bag) : n(e.box) * EGGS_PER_BOX + n(e.tray) * EGGS_PER_TRAY + n(e.egg);
const cents = (it: Left, e: Entry) =>
  it.kind === "feed" ? feedLineCents(e.rate, e.bag) : eggLineCents(e.rate, e.box, e.tray, e.egg);

/** FR-R1, FR-R2: goods coming back against one approved invoice, never more than was sold. */
export default function ReturnForm({ me }: { me: Me }) {
  const { id } = useParams();
  const qc = useQueryClient();
  const data = useQuery({ queryKey: ["returnable", id], queryFn: () => get<Returnable>(`/api/returns/returnable/?invoice=${id}`), gcTime: 0 });
  const [entries, setEntries] = useState<Record<number, Entry>>({});
  const [date, setDate] = useState(today);
  const [memo, setMemo] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [key, setKey] = useState(newKey);

  if (data.error) return <p role="alert" className="error">{(data.error as Error).message}</p>;
  if (!data.data) return <p>Loading…</p>;
  const items = data.data.items;
  const entry = (it: Left) => entries[it.item_id] ?? blank(it.rate);
  const set = (it: Left, change: Partial<Entry>) => setEntries((e) => ({ ...e, [it.item_id]: { ...entry(it), ...change } }));

  const chosen = items.filter((it) => unitsOf(it, entry(it)) > 0);
  const total = chosen.reduce((a, it) => a + (cents(it, entry(it)) ?? 0), 0);
  const tooMany = items.find((it) => unitsOf(it, entry(it)) > it.left);
  const problem = chosen.length === 0 ? "Enter what is coming back."
    : chosen.some((it) => cents(it, entry(it)) === null) ? "Check the quantities and rates."
    : tooMany ? `${tooMany.item}: only ${tooMany.left} left to return.`
    : total > Math.round(Number(data.data.money_left) * 100) ? `More than the ${money(data.data.money_left)} that can still be returned.`
    : null;

  async function save() {
    setError(null);
    try {
      const r = await api<{ number: string; status: string }>("POST", "/api/returns/", {
        invoice_id: Number(id), doc_date: date, memo, ...(me.role === "owner" ? { approve_now: true } : {}),
        lines: chosen.map((it) => {
          const e = entry(it);
          return { item_id: it.item_id, rate: e.rate, parts: it.kind === "feed" ? { bag: e.bag || "0" } : { box: e.box || "0", tray: e.tray || "0", egg: e.egg || "0" } };
        }),
      }, key);
      setDone(r.status === "approved" ? `${r.number} saved and approved.` : `${r.number} saved and waiting for the Owner's approval.`);
      setEntries({}); setKey(newKey());
      qc.invalidateQueries();
    } catch (e) { setDone(null); setError(e instanceof ApiError ? e.message : "Could not save."); }
  }

  return (
    <section>
      <h1>Return goods</h1>
      <p><Link to={`/invoices/${id}`}>Back to the invoice</Link> · can still be returned in money: {money(data.data.money_left)}</p>
      <form onKeyDown={enterMovesNext} onSubmit={(e) => e.preventDefault()}>
        {items.map((it) => {
          const e = entry(it);
          const c = cents(it, e);
          return (
            <div className="card" key={it.item_id} data-testid="return-item">
              <strong>{it.item}</strong> · sold {it.sold}, already returned {it.returned}, <strong>left {it.left}</strong> {it.kind === "feed" ? "Bags" : "eggs"}
              <div className="row">
                {it.kind === "feed" ? (
                  <label>Bags<input inputMode="numeric" value={e.bag} onChange={(ev) => set(it, { bag: ev.target.value })} /></label>
                ) : (
                  <>
                    <label>Boxes<input inputMode="numeric" value={e.box} onChange={(ev) => set(it, { box: ev.target.value })} /></label>
                    <label>Trays<input inputMode="numeric" value={e.tray} onChange={(ev) => set(it, { tray: ev.target.value })} /></label>
                    <label>Eggs<input inputMode="numeric" value={e.egg} onChange={(ev) => set(it, { egg: ev.target.value })} /></label>
                  </>
                )}
                <label>{it.kind === "feed" ? "Rate per Bag" : "Box rate"}<input inputMode="decimal" value={e.rate} onChange={(ev) => set(it, { rate: ev.target.value })} /></label>
                <div aria-label="Line amount"><strong>{c === null ? "" : money(fromCents(c))}</strong></div>
              </div>
            </div>
          );
        })}
        <div className="row">
          <label>Date<input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
          <label>Note<input value={memo} onChange={(e) => setMemo(e.target.value)} /></label>
        </div>
        <p>Return value: <strong>{money(fromCents(total))}</strong></p>
        {problem && <p className="error">{problem}</p>}
        {done && <p role="status">{done}</p>}
        {error && <p role="alert" className="error">{error}</p>}
        <WriteButton type="button" data-save disabled={problem !== null} onClick={save}>{me.role === "owner" ? "Save and approve" : "Save for approval"}</WriteButton>
      </form>
    </section>
  );
}
