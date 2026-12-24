import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { get } from "../api";

interface Row { id: number; at: string; user: string; action: string; object_type: string; object_id: string; before: unknown; after: unknown }
interface Page { rows: Row[]; page: number; pages: number; page_size: number; total: number }

/** The audit log (FR-U-18): newest first, filter by date, user and text. Read-only. */
export default function AuditLog() {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [user, setUser] = useState("");
  const [text, setText] = useState("");
  const [page, setPage] = useState(1);
  const qs = new URLSearchParams({ page: String(page), page_size: "50" });
  if (from) qs.set("from", from);
  if (to) qs.set("to", to);
  if (user.trim()) qs.set("user", user.trim());
  if (text.trim()) qs.set("q", text.trim());
  const log = useQuery({ queryKey: ["audit", qs.toString()], queryFn: () => get<Page>(`/api/audit/?${qs}`) });
  const reset = (set: (v: string) => void) => (e: React.ChangeEvent<HTMLInputElement>) => { set(e.target.value); setPage(1); };

  return (
    <section>
      <h1>Audit log</h1>
      <div className="card row">
        <label>From<input type="date" value={from} onChange={reset(setFrom)} /></label>
        <label>To<input type="date" value={to} onChange={reset(setTo)} /></label>
        <label>User<input value={user} onChange={reset(setUser)} /></label>
        <label>Text<input value={text} onChange={reset(setText)} /></label>
      </div>
      <table>
        <thead><tr><th>When</th><th>User</th><th>What</th><th>Record</th><th>Before</th><th>After</th></tr></thead>
        <tbody>
          {log.data?.rows.map((r) => (
            <tr key={r.id}>
              <td>{new Date(r.at).toLocaleString()}</td>
              <td>{r.user}</td>
              <td>{r.action}</td>
              <td>{[r.object_type, r.object_id].filter(Boolean).join(" ")}</td>
              <td><code>{r.before ? JSON.stringify(r.before) : ""}</code></td>
              <td><code>{r.after ? JSON.stringify(r.after) : ""}</code></td>
            </tr>
          ))}
        </tbody>
      </table>
      {log.data && (
        <p>
          {log.data.total} entries. Page {log.data.page} of {log.data.pages}.{" "}
          <button className="secondary" disabled={log.data.page <= 1} onClick={() => setPage(page - 1)}>Previous</button>{" "}
          <button className="secondary" disabled={log.data.page >= log.data.pages} onClick={() => setPage(page + 1)}>Next</button>
        </p>
      )}
    </section>
  );
}
