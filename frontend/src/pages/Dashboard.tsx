import { useQuery } from "@tanstack/react-query";
import { useContext, useState } from "react";
import { Link } from "react-router-dom";
import { MeContext } from "../lib/gates";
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

function Spark({ points, colour }: { points: number[]; colour: string }) {
  if (points.length < 2) return null;
  const max = Math.max(...points), min = Math.min(...points), span = max - min || 1;
  const d = points.map((v, i) => `${(i / (points.length - 1)) * 100},${34 - ((v - min) / span) * 30}`).join(" ");
  return (
    <svg className="spark" viewBox="0 0 100 36" preserveAspectRatio="none" aria-hidden="true">
      <polyline points={d} fill="none" stroke={colour} strokeWidth="1.6" vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
    </svg>
  );
}

const greeting = () => { const h = new Date().getHours(); return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening"; };
const day = (iso: string) => new Date(iso + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short" });

export default function Dashboard() {
  const me = useContext(MeContext);
  const [period, setPeriod] = useState<string>("month");
  const [from, setFrom] = useState(today);
  const [to, setTo] = useState(today);
  const custom = period === "custom";
  const q = custom ? `period=custom&from=${from}&to=${to}` : `period=${period}`;
  const r = useQuery({ queryKey: ["report", "dashboard", q], queryFn: () => get<DashboardData>(`/api/reports/dashboard/?${q}`) });
  const d = r.data;
  const peak = d ? Math.max(1, ...d.daily.map((x) => Math.max(Number(x.sales), Number(x.expenses)))) : 1;
  const spend = d ? Math.max(1, ...d.accounts.filter((a) => a.kind !== "custody").map((a) => Math.abs(Number(a.balance)))) : 1;
  const liquid = d ? d.accounts.filter((a) => a.kind !== "custody").reduce((t, a) => t + Number(a.balance), 0) : 0;
  const rateN = d ? Number(d.per_box.rate ?? 0) : 0, costN = d ? Number(d.per_box.cost ?? 0) : 0;
  const costShare = rateN > 0 ? Math.min(100, Math.round((costN / rateN) * 100)) : 0;

  return (
    <section className="dash">
      <div className="dash-head no-print">
        <div>
          <p className="dash-date">{new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" })}</p>
          <h1>{greeting()}{me ? `, ${me.farm_username}` : ""}</h1>
        </div>
        <div className="segmented" role="group" aria-label="Period">
          {PERIODS.map((p) => (
            <button key={p.key} className={period === p.key ? "" : "secondary"} aria-pressed={period === p.key} onClick={() => setPeriod(p.key)}>{p.label}</button>
          ))}
        </div>
      </div>
      {custom && (
        <div className="row no-print">
          <label>From<input type="date" value={from} onChange={(e) => e.target.value && setFrom(e.target.value)} /></label>
          <label>To<input type="date" value={to} onChange={(e) => e.target.value && setTo(e.target.value)} /></label>
        </div>
      )}
      {r.error && <p role="alert" className="error">{(r.error as Error).message}</p>}
      {!d && !r.error && <p>Loading…</p>}
      {d && <>
        <p className="dash-range"><small>{d.period.from} to {d.period.to}</small></p>
        <div className="kpi-grid">
          {TILES.map((t) => {
            const tile = d.tiles[t.key];
            const pct = tile.change_percent === null ? null : Number(tile.change_percent);
            const fine = pct === null ? true : (pct >= 0) === t.good;
            const series = t.key === "sales" ? d.daily.map((x) => Number(x.sales)) : t.key === "expenses" ? d.daily.map((x) => Number(x.expenses)) : [];
            return (
              <div className="tile kpi" key={t.key} data-testid={`tile-${t.key}`}>
                <div className="kpi-top">
                  <small>{t.label}</small>
                  {pct !== null && <span className={`kpi-chip ${fine ? "up" : "down"}`} aria-hidden="true">{pct >= 0 ? "+" : ""}{Math.round(pct)}%</span>}
                </div>
                <strong>{money(tile.value)}</strong>
                <Spark points={series} colour={t.key === "expenses" ? "var(--chart-expenses)" : "var(--chart-sales)"} />
                <Change tile={tile} good={t.good} />
              </div>
            );
          })}
        </div>

        <div className="dash-row">
          <div className="card dash-chart">
            <div className="dash-card-head">
              <div><h3>Sales and expenses</h3><small>Each day of the period</small></div>
              <span className="legend" aria-hidden="true"><i className="dot sales" />Sales <i className="dot exp" />Expenses</span>
            </div>
            <div role="img" aria-label="Bars of net sales for each day" className="bars">
              {d.daily.map((x) => (
                <div className="bar-day" key={x.date} title={`${x.date}: sales ${money(x.sales)}, expenses ${money(x.expenses)}`}>
                  <i className="b-sales" style={{ height: `${(Number(x.sales) / peak) * 100}%`, minHeight: Number(x.sales) > 0 ? 2 : 0 }} />
                  <i className="b-exp" style={{ height: `${(Number(x.expenses) / peak) * 100}%`, minHeight: Number(x.expenses) > 0 ? 2 : 0 }} />
                </div>
              ))}
            </div>
            {d.daily.length > 0 && <div className="bar-axis" aria-hidden="true"><span>{day(d.daily[0].date)}</span><span>{day(d.daily[d.daily.length - 1].date)}</span></div>}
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

          <div className="card dash-money">
            <div className="dash-card-head"><h3>Money right now</h3><Link to="/cash">Cash &amp; bank</Link></div>
            <div className="money-total"><small>Cash and bank</small><strong>{money(String(liquid))}</strong></div>
            <table><tbody>{d.accounts.map((a) => (
              <tr key={a.id} className={a._negative ? "flagged" : ""}>
                <td>
                  {a.name} <small>({KIND[a.kind] ?? a.kind})</small>
                  {a.kind !== "custody" && <span className="meter" aria-hidden="true"><i style={{ width: `${Math.max(2, (Math.abs(Number(a.balance)) / spend) * 100)}%` }} /></span>}
                </td>
                <td className="num">{money(a.balance)}</td>
              </tr>
            ))}</tbody></table>
          </div>
        </div>

        <div className="dash-row">
          <div className="card">
            <h3>Per Box of eggs</h3>
            {d.per_box.rate === null && d.per_box.cost === null ? <p>No eggs sold in this period.</p> : (
              <>
                <div className="mini-stats">
                  <div><small>Average rate</small><strong>{money(d.per_box.rate)}</strong></div>
                  <div className="cost"><small>Cost</small><strong>{money(d.per_box.cost)}</strong></div>
                  <div className="margin"><small>Margin</small><strong>{money(d.per_box.margin)}</strong></div>
                </div>
                <div className="meter wide" aria-hidden="true"><i style={{ width: `${costShare}%` }} /></div>
                <small>Cost is {costShare}% of the rate</small>
                <table><tbody>
                  <tr><td>Average rate</td><td className="num">{money(d.per_box.rate)}</td></tr>
                  <tr><td>Cost</td><td className="num">{money(d.per_box.cost)}</td></tr>
                  <tr><td><strong>Margin</strong></td><td className="num"><strong>{money(d.per_box.margin)}</strong></td></tr>
                </tbody></table>
              </>
            )}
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
            <ul className="attention">{d.attention.map((a) => (
              <li key={a.key} className={a.count === 0 ? "none" : ""}>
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
        </div>

        <div className="card">
          <div className="dash-card-head"><h3>Latest entries</h3><Link to="/invoices">See all</Link></div>
          {d.latest.length === 0 ? <p>Nothing yet.</p> : (
            <table>
              <thead><tr><th>Document</th><th>Date</th><th>Details</th></tr></thead>
              <tbody>{d.latest.map((x) => {
                const to = link(x);
                return (
                  <tr key={`${x.doc_type}-${x.id}`}>
                    <td>{to ? <Link to={to}>{x.number}</Link> : x.number}</td><td>{x.doc_date}</td><td>{x.summary}</td>
                  </tr>
                );
              })}</tbody>
            </table>
          )}
        </div>
      </>}
    </section>
  );
}
