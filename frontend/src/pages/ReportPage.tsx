import { BrandLogo } from "../lib/brand";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Me, get } from "../api";
import CarryOverForm, { StockRow } from "./CarryOverForm";
import { money } from "../lib/money";
import { useAccounts } from "./kit";
import { DRILL, REPORTS, TOPICS } from "./reports";

interface Column { key: string; label: string; kind: "text" | "money" | "int" | "date" | "rate" }
type Row = Record<string, string | number | boolean | null>;
interface Table { columns: Column[]; rows: Row[]; totals: Record<string, string | number | null> | null }
interface Report extends Table {
  key: string; title: string; basis: string; farm: string; printed: string;
  period: { from: string; to: string } | null; as_of: string | null;
  sections: (Table & { title: string })[];
  stock?: StockRow[]; month?: string;
  balanced?: boolean; ok?: boolean; difference?: string; account?: { name: string };
}

const monthStart = () => { const d = new Date(); d.setDate(1); return d.toLocaleDateString("en-CA"); };
const yearBack = () => { const d = new Date(); d.setDate(1); d.setMonth(d.getMonth() - 11); return d.toLocaleDateString("en-CA"); };
const todayStr = () => new Date().toLocaleDateString("en-CA");
const lastMonth = () => { const d = new Date(); d.setDate(1); d.setMonth(d.getMonth() - 1); return d.toLocaleDateString("en-CA").slice(0, 7); };
const shift = (day: string, by: number) => {
  const d = new Date(`${day}T12:00:00`); d.setDate(d.getDate() + by); return d.toLocaleDateString("en-CA");
};

export function show(c: Column, v: string | number | boolean | null | undefined) {
  if (v === null || v === undefined || v === "") return "";
  if (c.kind === "money" || c.kind === "rate") return money(v as string | number);
  if (c.kind === "int") return Number(v).toLocaleString("en-US");
  return String(v);
}
const left = (c: Column) => c.kind === "text" || c.kind === "date";

function DataTable({ t }: { t: Table }) {
  return (
    <table>
      <thead><tr>{t.columns.map((c) => <th key={c.key} className={left(c) ? "" : "num"}>{c.label}</th>)}</tr></thead>
      <tbody>
        {t.rows.length === 0 && <tr><td colSpan={t.columns.length}>Nothing.</td></tr>}
        {t.rows.map((row, i) => (
          <tr key={i} className={row._flag ? "flagged" : undefined} style={row._strong ? { fontWeight: 600 } : undefined}>
            {t.columns.map((c, n) => (
              <td key={c.key} className={left(c) ? "" : "num"}>
                {n === 0 && typeof row._drill === "string" && DRILL[row._drill]
                  ? <Link to={DRILL[row._drill]}>{show(c, row[c.key])}</Link> : show(c, row[c.key])}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
      {t.totals && (
        <tfoot><tr>{t.columns.map((c) => <th key={c.key} className={left(c) ? "" : "num"}>{show(c, t.totals![c.key])}</th>)}</tr></tfoot>
      )}
    </table>
  );
}

/** The reports index: grouped by topic (SRS 16). */
/** The list of reports, grouped by topic; it sits beside the report on every reports page. */
function ReportMenu({ current, headings }: { current?: string; headings?: boolean }) {
  return (
    <nav className="report-list no-print" aria-label="All reports">
      {TOPICS.map((t) => {
        const list = REPORTS.filter((r) => r.topic === t);
        return list.length === 0 ? null : (
          <div key={t} className="report-topic">
            {headings ? <h2>{t}</h2> : <span className="report-topic-label">{t}</span>}
            <ul>{list.map((r) => (
              <li key={r.key}><Link to={`/reports/${r.key}`} aria-current={r.key === current ? "page" : undefined} className={r.key === current ? "active" : ""}>{r.title}</Link></li>
            ))}</ul>
          </div>
        );
      })}
    </nav>
  );
}

export function ReportsIndex() {
  return (
    <section>
      <h1>Reports</h1>
      <p className="muted">Essential reports and the dashboard, read-only.</p>
      <div className="reports-layout index">
        <ReportMenu headings />
        <div className="card report-empty"><h3>Pick a report</h3><p className="muted">Choose one from the list to see it here, print it or download it as a spreadsheet.</p></div>
      </div>
    </section>
  );
}

/** One report: filters, tables, CSV, print on A4 with the farm, title, period and date. */
export default function ReportPage({ me }: { me?: Me }) {
  const { key = "" } = useParams();
  const nav = useNavigate();
  const def = REPORTS.find((r) => r.key === key);
  const mode = def?.mode ?? "period";
  const [from, setFrom] = useState(def?.monthly ? yearBack : monthStart);
  const [to, setTo] = useState(todayStr);
  const [date, setDate] = useState(todayStr);
  const [monthText, setMonthText] = useState(lastMonth);
  const [extra, setExtra] = useState(def?.extra?.options[0].value ?? "");
  const [account, setAccount] = useState("");
  const [head, setHead] = useState("");
  const heads = useQuery({
    queryKey: ["expense-heads"],
    queryFn: () => get<{ id: number; name: string }[]>("/api/expenses/heads/"),
    enabled: !!def?.head,
  });
  const accounts = useAccounts();
  const first = accounts.data?.find((a) => a.kind === "farm_cash") ?? accounts.data?.[0];
  const chosen = account || (first ? String(first.id) : "");

  const q = new URLSearchParams();
  if (mode === "period") { q.set("from", from); q.set("to", to); }
  if (mode === "asof") q.set("as_of", date);
  if (mode === "day") q.set("day", date);
  if (mode === "month") q.set("month", monthText);
  if (def?.extra) q.set(def.extra.name, extra);
  if (def?.account && chosen) q.set("account", chosen);
  if (def?.head && head) q.set("head", head);
  const ready = !!def && (!def.account || !!chosen);
  const r = useQuery({
    queryKey: ["report", key, q.toString()],
    queryFn: () => get<Report>(`/api/reports/${key}/?${q}`),
    enabled: ready,
  });
  if (!def) return <p>Report not found.</p>;
  return (
    <div className="reports-layout">
    <ReportMenu current={key} />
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
        {mode === "period" && <>
          <label>From<input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
          <label>To<input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
        </>}
        {mode === "month" && (
          <label>Month<input type="month" value={monthText} onChange={(e) => e.target.value && setMonthText(e.target.value)} /></label>
        )}
        {(mode === "asof" || mode === "day") && <>
          {mode === "day" && <button className="secondary" onClick={() => setDate(shift(date, -1))}>Previous day</button>}
          <label>{mode === "day" ? "Day" : "As of"}<input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
          {mode === "day" && <button className="secondary" onClick={() => setDate(shift(date, 1))}>Next day</button>}
        </>}
        {def.account && (
          <label>Account
            <select value={chosen} onChange={(e) => setAccount(e.target.value)}>
              {accounts.data?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
            </select>
          </label>
        )}
        {def.head && (
          <label>Head
            <select value={head} onChange={(e) => setHead(e.target.value)}>
              <option value="">All heads</option>
              {heads.data?.map((h) => <option key={h.id} value={h.id}>{h.name}</option>)}
            </select>
          </label>
        )}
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
      <h1><BrandLogo />{r.data?.farm ?? ""}</h1>
      <h2>{r.data?.title ?? def.title}</h2>
      {r.data?.period && <p>Period: {r.data.period.from} to {r.data.period.to}</p>}
      {r.data?.as_of && <p>{mode === "day" ? "Day" : "As of"}: {r.data.as_of}</p>}
      {r.data && <p className="muted">Printed {r.data.printed}. {r.data.basis}</p>}
      {r.data?.balanced !== undefined && (
        <p role="status"><strong>{r.data.balanced ? "Balanced" : `Does not balance (difference ${r.data.difference})`}</strong></p>
      )}
      {r.data?.ok !== undefined && (
        <p role="status"><strong>{r.data.ok ? "Money agrees: difference 0.00" : `Money does not agree: difference ${r.data.difference}`}</strong></p>
      )}
      {r.error && <p role="alert" className="error">{(r.error as Error).message}</p>}
      {mode === "month" && me?.role === "owner" && r.data?.stock && (
        <CarryOverForm key={monthText} month={monthText} stock={r.data.stock} />
      )}
      {r.data && r.data.columns.length > 0 && <DataTable t={r.data} />}
      {(r.data?.sections ?? []).map((s) => (
        <div key={s.title}><h3>{s.title}</h3><DataTable t={s} /></div>
      ))}
    </section>
    </div>
  );
}
