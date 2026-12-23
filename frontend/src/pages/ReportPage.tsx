import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { get } from "../api";
import { money } from "../lib/money";
import { REPORTS, TOPICS } from "./reports";

interface Column { key: string; label: string; kind: "text" | "money" | "int" | "date" | "rate" }
interface Report {
  key: string; title: string; basis: string; farm: string; printed: string;
  period: { from: string; to: string } | null; as_of: string | null;
  columns: Column[]; rows: Record<string, string | number | null>[]; totals: Record<string, string | number | null> | null;
}

const monthStart = () => { const d = new Date(); d.setDate(1); return d.toLocaleDateString("en-CA"); };
const todayStr = () => new Date().toLocaleDateString("en-CA");

export function show(c: Column, v: string | number | null | undefined) {
  if (v === null || v === undefined || v === "") return "";
  if (c.kind === "money" || c.kind === "rate") return money(v);
  if (c.kind === "int") return Number(v).toLocaleString("en-US");
  return String(v);
}

/** The reports index: grouped by topic (SRS 16). */
export function ReportsIndex() {
  return (
    <section>
      <h1>Reports</h1>
      {TOPICS.map((t) => {
        const list = REPORTS.filter((r) => r.topic === t);
        return list.length === 0 ? null : (
          <div key={t} className="card">
            <h2>{t}</h2>
            <ul>{list.map((r) => <li key={r.key}><Link to={`/reports/${r.key}`}>{r.title}</Link></li>)}</ul>
          </div>
        );
      })}
    </section>
  );
}

/** One report: filters, table, totals, CSV, print on A4 with the farm, title, period and date. */
export default function ReportPage() {
  const { key = "" } = useParams();
  const nav = useNavigate();
  const def = REPORTS.find((r) => r.key === key);
  const [from, setFrom] = useState(monthStart);
  const [to, setTo] = useState(todayStr);
  const [extra, setExtra] = useState(def?.extra?.options[0].value ?? "");
  const q = new URLSearchParams({ from, to });
  if (def?.extra) q.set(def.extra.name, extra);
  const r = useQuery({
    queryKey: ["report", key, from, to, extra],
    queryFn: () => get<Report>(`/api/reports/${key}/?${q}`),
    enabled: !!def,
  });
  if (!def) return <p>Report not found.</p>;
  return (
    <section className="sheet report-sheet">
      <div className="row no-print">
        <label>Report
          <select value={key} onChange={(e) => nav(`/reports/${e.target.value}`)}>
            {TOPICS.map((t) => (
              <optgroup key={t} label={t}>
                {REPORTS.filter((x) => x.topic === t).map((x) => <option key={x.key} value={x.key}>{x.title}</option>)}
              </optgroup>
            ))}
          </select>
        </label>
        <label>From<input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label>To<input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
        {def.extra && (
          <label>{def.extra.label}
            <select value={extra} onChange={(e) => setExtra(e.target.value)}>
              {def.extra.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </label>
        )}
        <a className="button" href={`/api/reports/${key}/?${q}&as=csv`} download>Download CSV</a>
        <button onClick={() => window.print()}>Print</button>
      </div>
      <h1>{r.data?.farm ?? ""}</h1>
      <h2>{def.title}</h2>
      {r.data?.period && <p>Period: {r.data.period.from} to {r.data.period.to}</p>}
      {r.data && <p className="muted">Printed {r.data.printed}. {r.data.basis}</p>}
      {r.error && <p role="alert" className="error">{(r.error as Error).message}</p>}
      {r.data && (
        <table>
          <thead><tr>{r.data.columns.map((c) => <th key={c.key} className={c.kind === "text" || c.kind === "date" ? "" : "num"}>{c.label}</th>)}</tr></thead>
          <tbody>
            {r.data.rows.length === 0 && <tr><td colSpan={r.data.columns.length}>Nothing in this period.</td></tr>}
            {r.data.rows.map((row, i) => (
              <tr key={i}>{r.data!.columns.map((c) => <td key={c.key} className={c.kind === "text" || c.kind === "date" ? "" : "num"}>{show(c, row[c.key])}</td>)}</tr>
            ))}
          </tbody>
          {r.data.totals && (
            <tfoot><tr>{r.data.columns.map((c) => <th key={c.key} className={c.kind === "text" || c.kind === "date" ? "" : "num"}>{show(c, r.data!.totals![c.key])}</th>)}</tr></tfoot>
          )}
        </table>
      )}
    </section>
  );
}
