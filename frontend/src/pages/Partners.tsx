import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Me, api, get, newKey } from "../api";
import { Amount } from "./kit";

export interface PartnerRow {
  id: number; name: string; phone: string; is_active: boolean; custody_account_id: number | null;
  balances: { custody: string; payable: string; profit: string };
  flags: { custody_negative: boolean; payable_negative: boolean; profit_negative: boolean };
}

export default function Partners({ me }: { me: Me }) {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["partners"], queryFn: () => get<{ rows: PartnerRow[]; flagged: number }>("/api/partners/") });
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function add() {
    try { await api("POST", "/api/partners/", { name, phone }, newKey()); setName(""); setPhone(""); setError(null); qc.invalidateQueries(); }
    catch (e) { setError((e as Error).message); }
  }
  return (
    <section>
      <h1>Partners</h1>
      <p className="page-sub muted">Partners, their custody balances and shares.</p>
      {list.data && list.data.flagged > 0 && <p role="status" className="error">{list.data.flagged} partner(s) have a red flag below.</p>}
      <table>
        <thead>
          <tr><th>Partner</th><th className="num">Custody (held for the farm)</th><th className="num">Owed to partner</th><th className="num">Profit / drawings</th><th /></tr>
        </thead>
        <tbody>
          {list.data?.rows.map((p) => (
            <tr key={p.id}>
              <td><Link to={`/partners/${p.id}`}>{p.name}</Link>{!p.is_active && " (inactive)"}</td>
              <td className="num"><Amount value={p.balances.custody} flag="Farm owes partner" /></td>
              <td className="num"><Amount value={p.balances.payable} flag="Overpaid" /></td>
              <td className="num"><Amount value={p.balances.profit} flag="Over-drawn" /></td>
              <td><Link to={`/partners/${p.id}`}>Open</Link></td>
            </tr>
          ))}
        </tbody>
      </table>
      <h2>Add a partner</h2>
      <div className="row">
        <label>Name<input value={name} onChange={(e) => setName(e.target.value)} /></label>
        <label>Phone<input value={phone} onChange={(e) => setPhone(e.target.value)} /></label>
        <WriteButton disabled={!name.trim()} onClick={add}>Add partner</WriteButton>
      </div>
      {error && <p role="alert" className="error">{error}</p>}
      <p><Link to="/profit">Profit allocation and shares</Link>{me.role === "owner" ? "" : " (the Owner enters allocations)"}</p>
    </section>
  );
}
