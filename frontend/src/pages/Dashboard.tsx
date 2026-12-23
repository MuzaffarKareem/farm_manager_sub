import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { get } from "../api";
import { money } from "../lib/money";
import { DRILL } from "./reports";

interface Tile { value: string; last_month: string; change_percent: string | null }
interface Attention { key: string; count: number; text: string; to: string; amount?: string; names?: string[]; month?: string }
export interface DashboardData {
  period: { key: string; from: string; to: string };
  compared_with: { from: string; to: string };
  tiles: Record<"sales" | "collected" | "expenses" | "result", Tile>;
  daily: { date: string; sales: string; expenses: string }[];
  accounts: { id: number; name: string; kind: string; balance: string; _negative: boolean }[];
  per_box: { cost: string | null; rate: string | null; margin: string | null; boxes: string; expenses: string; eggs: number };
  categories: { item: string; boxes: number | null; trays: number | null; eggs: number | null; amount: string }[];
  attention: Attention[];
  latest: { doc_type: string; id: number; number: string; doc_date: string; summary: string }[];
}

const PERIODS = [
  { key: "today", label: "Today" }, { key: "week", label: "This week" }, { key: "month", label: "This month" },
  { key: "last_month", label: "Last month" }, { key: "custom", label: "Custom" },
] as const;
const TILES = [
  { key: "sales", label: "Sales", good: true }, { key: "collected", label: "Collected", good: true },
  { key: "expenses", label: "Expenses", good: false }, { key: "result", label: "Result", good: true },
] as const;
const KIND: Record<string, string> = { farm_cash: "Farm Cash", bank: "Bank", custody: "Partner custody" };
const today = () => new Date().toLocaleDateString("en-CA");

function Change({ tile, good }: { tile: Tile; good: boolean }) {
  if (tile.change_percent === null) return <small>No figure for the same days last month</small>;
  const up = Number(tile.change_percent) >= 0;
  // More expenses is not "good": colour follows what it means, the sign is always written.
  const fine = up === good;
  return (
    <small className={fine ? "" : "error"}>
      {up ? "+" : ""}{tile.change_percent}% on the same days last month ({money(tile.last_month)})
    </small>
  );
}

function link(doc: { doc_type: string; id: number }): string | null {
  if (doc.doc_type === "INV") return `/invoices/${doc.id}`;
  if (doc.doc_type === "BILL") return "/bills";
  return DRILL[doc.doc_type] ?? null;
}

export default function Dashboard() {
  const [period, setPeriod] = useState<string>("month");
  const [from, setFrom] = useState(today);
  const [to, setTo] = useState(today);
  const custom = period === "custom";
  const q = custom ? `period=custom&from=${from}&to=${to}` : `period=${period}`;
  const r = useQuery({ queryKey: ["report", "dashboard", q], queryFn: () => get<DashboardData>(`/api/reports/dashboard/?${q}`) });
  const d = r.data;
  const peak = d ? Math.max(1, ...d.daily.map((x) => Number(x.sales))) : 1;

  return (
    <section>
      <div className="row no-print" role="group" aria-label="Period">
        {PERIODS.map((p) => (
          <button key={p.key} className={period === p.key ? "" : "secondary"} aria-pressed={period === p.key} onClick={() => setPeriod(p.key)}>{p.label}</button>
        ))}
        {custom && <>
          <label>From<input type="date" value={from} onChange={(e) => e.target.value && setFrom(e.target.value)} /></label>
          <label>To<input type="date" value={to} onChange={(e) => e.target.value && setTo(e.target.value)} /></label>
        </>}
      </div>
      {r.error && <p role="alert" className="error">{(r.error as Error).message}</p>}
      {!d && !r.error && <p>Loading…</p>}
      {d && <>
        <p><small>{d.period.from} to {d.period.to}</small></p>
        <div className="row">
          {TILES.map((t) => (
            <div className="card" key={t.key} style={{ flex: "1 1 180px" }} data-testid={`tile-${t.key}`}>
              <small>{t.label}</small>
              <div style={{ fontSize: "1.6rem" }}><strong>{money(d.tiles[t.key].value)}</strong></div>
              <Change tile={d.tiles[t.key]} good={t.good} />
            </div>
          ))}
        </div>

        <div className="card">
          <h3>Sales each day</h3>
          <div role="img" aria-label="Bars of net sales for each day" style={{ display: "flex", alignItems: "end", gap: 2, height: 120 }}>
            {d.daily.map((x) => (
              <div key={x.date} title={`${x.date}: ${money(x.sales)}`}
                style={{ flex: 1, minWidth: 2, height: `${(Number(x.sales) / peak) * 100}%`, minHeight: Number(x.sales) > 0 ? 2 : 0, background: "var(--accent, #2f6f4f)" }} />
            ))}
          </div>
          <details>
            <summary>Show as a table</summary>
            <table>
              <thead><tr><th>Date</th><th className="num">Sales</th><th className="num">Expenses</th></tr></thead>
              <tbody>{d.daily.map((x) => (
                <tr key={x.date}><td>{x.date}</td><td className="num">{money(x.sales)}</td><td className="num">{money(x.expenses)}</td></tr>
              ))}</tbody>
            </table>
          </details>
        </div>

        <div className="row" style={{ alignItems: "stretch" }}>
          <div className="card" style={{ flex: "1 1 280px" }}>
            <h3>Money right now</h3>
            <table><tbody>{d.accounts.map((a) => (
              <tr key={a.id} className={a._negative ? "flagged" : ""}>
                <td>{a.name} <small>({KIND[a.kind] ?? a.kind})</small></td><td className="num">{money(a.balance)}</td>
              </tr>
            ))}</tbody></table>
          </div>
          <div className="card" style={{ flex: "1 1 280px" }}>
            <h3>Per Box of eggs</h3>
            {d.per_box.rate === null && d.per_box.cost === null ? <p>No eggs sold in this period.</p> : (
              <table><tbody>
                <tr><td>Average rate</td><td className="num">{money(d.per_box.rate)}</td></tr>
                <tr><td>Cost</td><td className="num">{money(d.per_box.cost)}</td></tr>
                <tr><td><strong>Margin</strong></td><td className="num"><strong>{money(d.per_box.margin)}</strong></td></tr>
              </tbody></table>
            )}
          </div>
        </div>

        <div className="card">
          <h3>Sales by category</h3>
          {d.categories.length === 0 ? <p>No eggs sold in this period.</p> : (
            <table>
              <thead><tr><th>Category</th><th className="num">Boxes</th><th className="num">Trays</th><th className="num">Eggs</th><th className="num">Amount</th></tr></thead>
              <tbody>{d.categories.map((c) => (
                <tr key={c.item}><td>{c.item}</td><td className="num">{c.boxes}</td><td className="num">{c.trays}</td><td className="num">{c.eggs}</td><td className="num">{money(c.amount)}</td></tr>
              ))}</tbody>
            </table>
          )}
        </div>

        <div className="card">
          <h3>Needs attention</h3>
          <ul>{d.attention.map((a) => (
            <li key={a.key} style={{ opacity: a.count === 0 ? 0.6 : 1 }}>
              {a.count === 0 ? <span>{a.text}: none</span> : (
                <Link to={a.to}>
                  {a.key === "leftover_stock" ? a.text : `${a.count} · ${a.text}`}
                  {a.amount ? ` (${money(a.amount)})` : ""}
                </Link>
              )}
              {a.count > 0 && a.names && a.names.length > 0 && <small> {a.names.join(", ")}</small>}
            </li>
          ))}</ul>
        </div>

        <div className="card">
          <h3>Latest entries</h3>
          {d.latest.length === 0 ? <p>Nothing yet.</p> : (
            <table><tbody>{d.latest.map((x) => {
              const to = link(x);
              return (
                <tr key={`${x.doc_type}-${x.id}`}>
                  <td>{to ? <Link to={to}>{x.number}</Link> : x.number}</td><td>{x.doc_date}</td><td>{x.summary}</td>
                </tr>
              );
            })}</tbody></table>
          )}
        </div>
      </>}
    </section>
  );
}
