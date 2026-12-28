import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api, get } from "../api";

interface Item { key: string; title: string; done: boolean; skipped: boolean; detail: string; link: string; can_skip: boolean }
interface Checklist { items: Item[]; ready: boolean; balanced: boolean }

/** The Owner's set-up checklist (FR-O3): worked out from the farm's own data. */
export default function GoLive() {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["golive"], queryFn: () => get<Checklist>("/api/onboarding/checklist/") });
  const [error, setError] = useState<string | null>(null);
  async function skip(key: string, skipped: boolean) {
    try { await api("POST", "/api/onboarding/checklist/skip/", { key, skipped }); setError(null); qc.invalidateQueries({ queryKey: ["golive"] }); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Could not save."); }
  }
  const c = list.data;
  if (!c) return <section><h1>Set-up checklist</h1></section>;
  return (
    <section>
      <h1>Set-up checklist</h1>
      <p role="status" className={c.ready ? "banner" : "banner warn"}>
        {c.ready ? "Your farm is ready: every step is done and the books balance." : "Finish these steps before you start daily work."}
      </p>
      <ol className="checklist">
        {c.items.map((i) => (
          <li key={i.key} className="card">
            <h3><span aria-hidden="true">{i.done ? "✔ " : "○ "}</span>{i.title} <span className="badge">{i.done ? (i.skipped ? "Not needed" : "Done") : "To do"}</span></h3>
            <p>{i.detail}</p>
            <p>
              <Link to={i.link}>{i.done ? "Open" : "Fix this"}</Link>
              {i.can_skip && !i.done && <> · <button className="secondary" onClick={() => skip(i.key, true)}>Not needed on my farm</button></>}
              {i.skipped && <> · <button className="secondary" onClick={() => skip(i.key, false)}>Undo "not needed"</button></>}
              {i.key === "people" && !i.done && <> · <Link to="/import">Import from a spreadsheet</Link></>}
            </p>
          </li>
        ))}
      </ol>
      {error && <p role="alert" className="error">{error}</p>}
    </section>
  );
}
