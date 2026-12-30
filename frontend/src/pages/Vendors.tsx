import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, Me, api, get, newKey } from "../api";
import { Amount, today } from "./kit";

export interface Vendor {
  id: number; name: string; phone: string; address: string; notes: string; is_active: boolean;
  balance: string; advance: boolean;
}

export default function Vendors({ me }: { me: Me }) {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["vendors"], queryFn: () => get<Vendor[]>("/api/purchases/vendors/") });
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [opening, setOpening] = useState("");
  const [date, setDate] = useState(today);
  const [error, setError] = useState<string | null>(null);
  const [key, setKey] = useState(newKey);

  async function add() {
    try {
      await api("POST", "/api/purchases/vendors/", {
        name, phone, ...(opening.trim() ? { opening_balance: opening.trim(), opening_date: date } : {}),
        ...(me.role === "owner" ? { approve_now: true } : {}),
      }, key);
      setName(""); setPhone(""); setOpening(""); setError(null); setKey(newKey());
      qc.invalidateQueries();
    } catch (e) { setError(e instanceof ApiError ? e.message : "Could not save."); }
  }
  async function toggle(v: Vendor) {
    try { await api("POST", `/api/purchases/vendors/${v.id}/${v.is_active ? "deactivate" : "activate"}/`); qc.invalidateQueries(); setError(null); }
    catch (e) { setError((e as Error).message); }
  }
  return (
    <section>
      <h1>Vendors</h1>
      <p className="page-sub muted">Who the farm buys from and what is owed to them.</p>
      <table>
        <thead><tr><th>Vendor</th><th>Phone</th><th className="num">We owe them</th><th /></tr></thead>
        <tbody>
          {list.data?.map((v) => (
            <tr key={v.id}>
              <td>{v.name}{!v.is_active && " (inactive)"}</td><td>{v.phone}</td>
              <td className="num"><Amount value={v.balance} flag="Advance paid" /></td>
              <td>
                <Link to={`/vendors/${v.id}/statement`}>Statement</Link>{" "}
                <button className="secondary" onClick={() => toggle(v)}>{v.is_active ? "Deactivate" : "Activate"}</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <h2>Add a vendor</h2>
      <div className="card row">
        <label>Name<input value={name} onChange={(e) => setName(e.target.value)} /></label>
        <label>Phone<input value={phone} onChange={(e) => setPhone(e.target.value)} /></label>
        <label>Owed at start (optional)<input inputMode="decimal" value={opening} onChange={(e) => setOpening(e.target.value)} /></label>
        <label>As of<input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
        <WriteButton disabled={!name.trim()} onClick={add}>Add vendor</WriteButton>
      </div>
      {error && <p role="alert" className="error">{error}</p>}
    </section>
  );
}
