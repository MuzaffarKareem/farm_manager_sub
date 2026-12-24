import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, api, get } from "../api";

interface Grant { id: number; granted_by: string; starts_at: string; ends_at: string; ended_at: string | null }
interface State { active: Grant | null; history: Grant[]; default_hours: number; max_hours: number }

/** The Owner lets the platform operator look at the farm, read-only, for a set time (SRS 17.7). */
export default function SupportAccess() {
  const qc = useQueryClient();
  const state = useQuery({ queryKey: ["support"], queryFn: () => get<State>("/api/support/") });
  const [hours, setHours] = useState("");
  const [error, setError] = useState<string | null>(null);
  const when = (iso: string) => new Date(iso).toLocaleString();

  async function call(path: string, body?: unknown) {
    try { await api("POST", path, body); setError(null); qc.invalidateQueries({ queryKey: ["support"] }); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Could not save."); }
  }
  const s = state.data;
  return (
    <section>
      <h1>Support access</h1>
      <p>Allow the platform operator to look at your farm, read-only, to help you. They cannot post or change anything; everything they open is written to your audit log. It ends by itself, or when you end it.</p>
      {s?.active ? (
        <div className="card">
          <p role="status">Support access is ON until {when(s.active.ends_at)}.</p>
          <button onClick={() => call("/api/support/end/")}>End support access</button>
        </div>
      ) : (
        <div className="card row">
          <label>Hours (1 to {s?.max_hours ?? 72})
            <input inputMode="numeric" placeholder={String(s?.default_hours ?? 24)} value={hours} onChange={(e) => setHours(e.target.value)} />
          </label>
          <button onClick={() => call("/api/support/allow/", hours.trim() ? { hours: Number(hours) } : {})}>Allow support</button>
        </div>
      )}
      {error && <p role="alert" className="error">{error}</p>}
      <h2>History</h2>
      <table>
        <thead><tr><th>From</th><th>Until</th><th>Ended early</th></tr></thead>
        <tbody>{s?.history.map((g) => <tr key={g.id}><td>{when(g.starts_at)}</td><td>{when(g.ends_at)}</td><td>{g.ended_at ? when(g.ended_at) : ""}</td></tr>)}</tbody>
      </table>
    </section>
  );
}
