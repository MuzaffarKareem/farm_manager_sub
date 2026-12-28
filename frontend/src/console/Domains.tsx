import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, get } from "../api";
import { message } from "./Console";

interface Req { id: number; farm: string; host: string; status: string; created_at: string }

/** Own-domain requests: check the DNS first, then approve. Approval adds the farm's address. */
export default function Domains() {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const rows = useQuery({ queryKey: ["domains"], queryFn: () => get<Req[]>("/api/platform/domains/") });
  async function decide(r: Req, action: "approve" | "reject") {
    if (action === "approve" && !window.confirm(`Does ${r.host} already point to this platform? Approve it for ${r.farm}?`)) return;
    try { await api("POST", `/api/platform/domains/${r.id}/${action}/`); setError(null); qc.invalidateQueries({ queryKey: ["domains"] }); }
    catch (e) { setError(message(e)); }
  }
  return (
    <div>
      {error && <p role="alert" className="error">{error}</p>}
      <table>
        <thead><tr><th>Farm</th><th>Address</th><th>Asked on</th><th>Status</th><th></th></tr></thead>
        <tbody>
          {(rows.data ?? []).map((r) => (
            <tr key={r.id}><td>{r.farm}</td><td>{r.host}</td><td>{r.created_at.slice(0, 10)}</td><td>{r.status}</td>
              <td className="actions">{r.status === "pending" && <>
                <button className="secondary" onClick={() => decide(r, "approve")}>Approve</button>
                <button className="secondary" onClick={() => decide(r, "reject")}>Reject</button></>}</td></tr>
          ))}
          {rows.data?.length === 0 && <tr><td colSpan={5}>No requests.</td></tr>}
        </tbody>
      </table>
    </div>
  );
}
