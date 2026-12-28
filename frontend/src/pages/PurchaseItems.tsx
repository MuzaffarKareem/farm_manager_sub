import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, api, get, newKey } from "../api";
import { money } from "../lib/money";

export interface PurchaseItem {
  id: number; name: string; unit_label: string; default_rate: string | null; head_id: number; head: string; is_active: boolean;
}
interface Head { id: number; name: string; is_active: boolean }

export default function PurchaseItems() {
  const qc = useQueryClient();
  const items = useQuery({ queryKey: ["purchase-items"], queryFn: () => get<PurchaseItem[]>("/api/purchases/items/") });
  const heads = useQuery({ queryKey: ["heads"], queryFn: () => get<Head[]>("/api/expenses/heads/") });
  const [name, setName] = useState("");
  const [unit, setUnit] = useState("");
  const [head, setHead] = useState("");
  const [rate, setRate] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function add() {
    try {
      await api("POST", "/api/purchases/items/", { name, unit_label: unit, head_id: Number(head), ...(rate.trim() ? { default_rate: rate.trim() } : {}) }, newKey());
      setName(""); setUnit(""); setRate(""); setError(null); qc.invalidateQueries();
    } catch (e) { setError(e instanceof ApiError ? e.message : "Could not save."); }
  }
  async function toggle(i: PurchaseItem) {
    try { await api("POST", `/api/purchases/items/${i.id}/${i.is_active ? "deactivate" : "activate"}/`); qc.invalidateQueries(); }
    catch (e) { setError((e as Error).message); }
  }
  return (
    <section>
      <h1>Purchase items</h1>
      <p>What bills buy. Each item is an expense of its head; no stock is kept.</p>
      <table>
        <thead><tr><th>Item</th><th>Unit</th><th>Expense head</th><th className="num">Usual rate</th><th /></tr></thead>
        <tbody>
          {items.data?.map((i) => (
            <tr key={i.id}>
              <td>{i.name}{!i.is_active && " (inactive)"}</td><td>{i.unit_label}</td><td>{i.head}</td>
              <td className="num">{i.default_rate ? money(i.default_rate) : ""}</td>
              <td><button className="secondary" onClick={() => toggle(i)}>{i.is_active ? "Deactivate" : "Activate"}</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <h2>Add an item</h2>
      <div className="card row">
        <label>Name<input value={name} onChange={(e) => setName(e.target.value)} /></label>
        <label>Unit (Bag, kg…)<input value={unit} onChange={(e) => setUnit(e.target.value)} /></label>
        <label>Expense head
          <select value={head} onChange={(e) => setHead(e.target.value)}>
            <option value="">Choose…</option>
            {heads.data?.filter((h) => h.is_active).map((h) => <option key={h.id} value={h.id}>{h.name}</option>)}
          </select>
        </label>
        <label>Usual rate (optional)<input inputMode="decimal" value={rate} onChange={(e) => setRate(e.target.value)} /></label>
        <WriteButton disabled={!name.trim() || !unit.trim() || !head} onClick={add}>Add item</WriteButton>
      </div>
      {error && <p role="alert" className="error">{error}</p>}
    </section>
  );
}
