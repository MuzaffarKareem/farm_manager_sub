import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FormEvent, useState } from "react";
import { api, get } from "../api";
import { message } from "./Console";

export interface FarmRow {
  id: number; name: string; address: string; plan: string | null; state: string | null; on_hold: boolean;
  trial_ends_at: string | null; paid_until: string | null; cancel_pending: boolean; created_at: string;
  last_activity: string | null; people: number; people_limit: number;
}
const STATE: Record<string, string> = { trial: "Trial", active: "Active", past_due: "Payment overdue", suspended: "Suspended", cancelled: "Cancelled" };
const day = (v: string | null) => (v ? v.slice(0, 10) : "");

function NewFarm({ onMade }: { onMade: () => void }) {
  const [v, setV] = useState({ name: "", address: "", owner_username: "", owner_display_name: "", time_zone: "UTC", currency_label: "", owner_password: "" });
  const [error, setError] = useState<string | null>(null);
  const [made, setMade] = useState<{ address: string; owner_username: string; password: string | null } | null>(null);
  const set = (k: keyof typeof v) => (e: { target: { value: string } }) => setV({ ...v, [k]: e.target.value });
  async function submit(e: FormEvent) {
    e.preventDefault();
    try {
      setMade(await api("POST", "/api/platform/farms/", v)); setError(null); onMade();
      setV({ ...v, name: "", address: "", owner_username: "", owner_display_name: "", owner_password: "" });
    } catch (err) { setError(message(err)); setMade(null); }
  }
  return (
    <form onSubmit={submit} className="card" aria-label="New farm">
      <h3>New farm</h3>
      <label>Farm name<input value={v.name} onChange={set("name")} /></label>
      <label>Address (the part before the domain)<input value={v.address} onChange={set("address")} autoCapitalize="none" /></label>
      <label>Owner's username<input value={v.owner_username} onChange={set("owner_username")} autoCapitalize="none" /></label>
      <label>Owner's name<input value={v.owner_display_name} onChange={set("owner_display_name")} /></label>
      <label>Time zone<input value={v.time_zone} onChange={set("time_zone")} /></label>
      <label>Currency label<input value={v.currency_label} onChange={set("currency_label")} maxLength={10} /></label>
      <label>First password (leave empty to generate one)<input type="password" value={v.owner_password} onChange={set("owner_password")} autoComplete="new-password" /></label>
      {error && <p role="alert" className="error">{error}</p>}
      <button type="submit">Create farm</button>
      {made && (
        <div role="status" className="card">
          <p>Farm created at <strong>{made.address}</strong>. Owner: <strong>{made.owner_username}</strong>.</p>
          {made.password
            ? <p>First password (shown once, the Owner must change it): <code>{made.password}</code></p>
            : <p>The first password is the one you typed. The Owner must change it.</p>}
        </div>
      )}
    </form>
  );
}

export default function Farms() {
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const farms = useQuery({ queryKey: ["farms", q], queryFn: () => get<FarmRow[]>(`/api/platform/farms/?q=${encodeURIComponent(q)}`) });
  const refresh = () => qc.invalidateQueries({ queryKey: ["farms"] });

  async function act(f: FarmRow, action: string, body?: unknown) {
    try { await api("POST", `/api/platform/farms/${f.id}/${action}/`, body); setError(null); refresh(); }
    catch (err) { setError(message(err)); }
  }
  function extend(f: FarmRow) {
    const days = window.prompt(`Extend the trial of ${f.name} by how many days?`, "14");
    if (days) act(f, "extend-trial", { days });
  }
  function cancel(f: FarmRow) {
    if (window.confirm(`Cancel ${f.name}? Its data is kept, and it can come back by paying.`)) act(f, "cancel");
  }

  return (
    <div>
      <div className="row">
        <label>Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name or address" /></label>
        <button onClick={() => setAdding(!adding)}>{adding ? "Close" : "New farm"}</button>
      </div>
      {adding && <NewFarm onMade={refresh} />}
      {error && <p role="alert" className="error">{error}</p>}
      <table>
        <thead><tr><th>Farm</th><th>Address</th><th>Plan</th><th>State</th><th>Until</th><th>People</th><th>Last activity</th><th>Actions</th></tr></thead>
        <tbody>
          {(farms.data ?? []).map((f) => (
            <tr key={f.id}>
              <td>{f.name}</td>
              <td>{f.address}</td>
              <td>{f.plan}</td>
              <td><span className="badge">{STATE[f.state ?? ""] ?? f.state}</span>{f.on_hold && " (held)"}{f.cancel_pending && " (ends at period end)"}</td>
              <td>{day(f.paid_until ?? f.trial_ends_at)}</td>
              <td>{f.people} / {f.people_limit}</td>
              <td>{day(f.last_activity)}</td>
              <td className="actions">
                {f.state === "trial" && <button className="secondary" onClick={() => extend(f)}>Extend trial</button>}
                {f.state !== "suspended" && f.state !== "cancelled" && <button className="secondary" onClick={() => act(f, "suspend")}>Suspend</button>}
                {f.on_hold && <button className="secondary" onClick={() => act(f, "reactivate")}>Reactivate</button>}
                {f.state !== "cancelled" && <button className="secondary" onClick={() => cancel(f)}>Cancel</button>}
              </td>
            </tr>
          ))}
          {farms.data?.length === 0 && <tr><td colSpan={8}>No farms found.</td></tr>}
        </tbody>
      </table>
    </div>
  );
}
