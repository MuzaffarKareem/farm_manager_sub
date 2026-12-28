import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, get } from "../api";
import { message } from "./Console";
import type { FarmRow } from "./Farms";

interface A { id: number; text: string; farm: string | null; starts_at: string; ends_at: string | null; ended_at: string | null; live: boolean }

export default function Announcements() {
  const qc = useQueryClient();
  const [text, setText] = useState("");
  const [farmId, setFarmId] = useState("");
  const [error, setError] = useState<string | null>(null);
  const rows = useQuery({ queryKey: ["ann"], queryFn: () => get<A[]>("/api/platform/announcements/") });
  const farms = useQuery({ queryKey: ["farms", ""], queryFn: () => get<FarmRow[]>("/api/platform/farms/?q=") });
  const refresh = () => qc.invalidateQueries({ queryKey: ["ann"] });
  async function create() {
    try { await api("POST", "/api/platform/announcements/", { text, farm_id: farmId ? Number(farmId) : null }); setText(""); setError(null); refresh(); }
    catch (e) { setError(message(e)); }
  }
  async function end(a: A) {
    try { await api("POST", `/api/platform/announcements/${a.id}/end/`); setError(null); refresh(); }
    catch (e) { setError(message(e)); }
  }
  return (
    <div>
      <div className="card" aria-label="New announcement">
        <h3>New announcement</h3>
        <label>Text (shown at the top of the farm's screens)<input value={text} onChange={(e) => setText(e.target.value)} maxLength={300} /></label>
        <label>For
          <select value={farmId} onChange={(e) => setFarmId(e.target.value)}>
            <option value="">All farms</option>
            {(farms.data ?? []).map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
          </select>
        </label>
        {error && <p role="alert" className="error">{error}</p>}
        <button onClick={create}>Publish</button>
      </div>
      <table>
        <thead><tr><th>Text</th><th>For</th><th>From</th><th>Status</th><th></th></tr></thead>
        <tbody>{(rows.data ?? []).map((a) => (
          <tr key={a.id}><td>{a.text}</td><td>{a.farm ?? "All farms"}</td><td>{a.starts_at.slice(0, 10)}</td>
            <td>{a.live ? "Showing" : a.ended_at ? "Ended" : "Not showing"}</td>
            <td>{!a.ended_at && <button className="secondary" onClick={() => end(a)}>End</button>}</td></tr>
        ))}</tbody>
      </table>
    </div>
  );
}
