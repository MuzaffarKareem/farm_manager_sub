import { WriteButton } from "../lib/gates";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, api, get } from "../api";

export interface StockRow {
  item_id: number; name: string; kind: "egg" | "feed"; quantity: number;
  unit_cost: string | null; suggested_unit_cost: string | null;
}

const BOX = 360, TRAY = 30;
const num = (v: string) => (v.trim() === "" ? 0 : Number(v));
const whole = (v: string) => /^\d*$/.test(v.trim());

/** The Owner types what was left on the last day of the month (FR-RP9). */
export default function CarryOverForm({ month, stock }: { month: string; stock: StockRow[] }) {
  const qc = useQueryClient();
  const eggs = stock.filter((s) => s.kind === "egg");
  const feed = stock.find((s) => s.kind === "feed");
  const init = () => Object.fromEntries(eggs.map((s) => [s.item_id, {
    b: String(Math.floor(s.quantity / BOX)), t: String(Math.floor((s.quantity % BOX) / TRAY)), e: String(s.quantity % TRAY),
  }]));
  const [qty, setQty] = useState<Record<number, { b: string; t: string; e: string }>>(init);
  const [bags, setBags] = useState(String(feed?.quantity ?? 0));
  const [cost, setCost] = useState(feed?.unit_cost ?? "");
  const [hint, setHint] = useState<string | null>(feed?.suggested_unit_cost ?? null);
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const bad = Object.values(qty).some((q) => !whole(q.b) || !whole(q.t) || !whole(q.e)) || !whole(bags);
  const total = (id: number) => num(qty[id].b) * BOX + num(qty[id].t) * TRAY + num(qty[id].e);

  async function suggest() {
    if (!whole(bags) || !num(bags)) return setHint(null);
    const r = await get<{ stock: StockRow[] }>(`/api/reports/carry-over/?month=${month}&bags=${num(bags)}`);
    setHint(r.stock.find((s) => s.kind === "feed")?.suggested_unit_cost ?? null);
  }

  async function save() {
    setError(null); setMsg(null);
    try {
      await api("PUT", "/api/reports/carry-over/", {
        month,
        eggs: Object.fromEntries(eggs.map((s) => [s.item_id, total(s.item_id)])),
        feed: feed ? { bags: num(bags), cost_per_bag: cost || "0.00" } : null,
      });
      setMsg("Saved.");
      qc.invalidateQueries({ queryKey: ["report"] });
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not save.");
    }
  }

  return (
    <form className="card no-print" onSubmit={(e) => e.preventDefault()}>
      <h3>Stock left on the last day of {month}</h3>
      {eggs.map((s) => (
        <div className="row" key={s.item_id}>
          <strong style={{ minWidth: 90 }}>{s.name}</strong>
          {(["b", "t", "e"] as const).map((k) => (
            <label key={k}>{k === "b" ? "Boxes" : k === "t" ? "Trays" : "Eggs"}
              <input inputMode="numeric" value={qty[s.item_id][k]}
                onChange={(e) => setQty({ ...qty, [s.item_id]: { ...qty[s.item_id], [k]: e.target.value } })} />
            </label>
          ))}
          <span>{total(s.item_id).toLocaleString("en-US")} eggs</span>
        </div>
      ))}
      {feed && (
        <div className="row">
          <strong style={{ minWidth: 90 }}>{feed.name}</strong>
          <label>Bags<input inputMode="numeric" value={bags} onChange={(e) => setBags(e.target.value)} onBlur={suggest} /></label>
          <label>Cost per Bag<input inputMode="decimal" value={cost} onChange={(e) => setCost(e.target.value)} /></label>
          {hint && <button type="button" className="secondary" onClick={() => setCost(hint)}>Use {hint} from the latest bills</button>}
        </div>
      )}
      <div className="row">
        <WriteButton type="button" disabled={bad} onClick={save}>Save stock</WriteButton>
        {msg && <span role="status">{msg}</span>}
        {error && <span role="alert" className="error">{error}</span>}
      </div>
    </form>
  );
}
