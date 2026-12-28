import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { get } from "../api";

interface Row { id: number; at: string; actor: string; action: string; farm: string | null; before: unknown; after: unknown }
interface Page { rows: Row[]; page: number; pages: number; total: number }

export default function Audit() {
  const [action, setAction] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [page, setPage] = useState(1);
  const qs = new URLSearchParams({ page: String(page), ...(action && { action }), ...(from && { from }), ...(to && { to }) });
  const log = useQuery({ queryKey: ["audit", qs.toString()], queryFn: () => get<Page>(`/api/platform/audit/?${qs}`) });
  const reset = <T,>(set: (v: T) => void) => (v: T) => { set(v); setPage(1); };
  return (
    <div>
      <div className="row">
        <label>Action starts with<input value={action} onChange={(e) => reset(setAction)(e.target.value)} placeholder="e.g. farm." /></label>
        <label>From<input type="date" value={from} onChange={(e) => reset(setFrom)(e.target.value)} /></label>
        <label>To<input type="date" value={to} onChange={(e) => reset(setTo)(e.target.value)} /></label>
      </div>
      <table>
        <thead><tr><th>When</th><th>Who</th><th>Action</th><th>Farm</th><th>Detail</th></tr></thead>
        <tbody>{(log.data?.rows ?? []).map((r) => (
          <tr key={r.id}><td>{r.at.slice(0, 19).replace("T", " ")}</td><td>{r.actor}</td><td>{r.action}</td><td>{r.farm ?? ""}</td>
            <td><code>{r.after ? JSON.stringify(r.after) : ""}</code></td></tr>
        ))}</tbody>
      </table>
      <p>
        <button className="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Newer</button>{" "}
        Page {log.data?.page ?? 1} of {log.data?.pages ?? 1} ({log.data?.total ?? 0} entries){" "}
        <button className="secondary" disabled={page >= (log.data?.pages ?? 1)} onClick={() => setPage(page + 1)}>Older</button>
      </p>
    </div>
  );
}
