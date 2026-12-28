import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, Me, api, get, newKey } from "../api";
import { eggLineCents, feedLineCents, fromCents, money, toCents } from "../lib/money";
import { enterMovesNext } from "../lib/enterNext";
import type { Customer } from "./Customers";

interface Item { id: number; name: string; kind: "egg" | "feed"; default_box_rate: string | null; is_active: boolean }
interface Account { id: number; name: string; kind: string; is_active: boolean }
interface Line { itemId: string; rate: string; box: string; tray: string; egg: string; bag: string }
interface PayLine { accountId: string; amount: string; id?: number }
interface Saved { id: number; number: string; status: string }

const emptyLine = (): Line => ({ itemId: "", rate: "", box: "", tray: "", egg: "", bag: "" });
const label = (c: Customer) => (c.phone ? `${c.name} (${c.phone})` : c.name);

export function lineCents(l: Line, item?: Item): number | null {
  if (!item) return null;
  return item.kind === "egg" ? eggLineCents(l.rate, l.box, l.tray, l.egg) : feedLineCents(l.rate, l.bag);
}

export interface InvoiceDetailData {
  id: number; number: string; doc_date: string; status: string; memo: string; customer_id: number; discount: string;
  lines: { item_id: number; rate: string; parts: Record<string, number> }[];
  payments: { id: number; number: string; status: string; amount: string; financial_account_id: number; financial_account: string }[];
}

const qty = (n: number | undefined) => (n ? String(n) : "");

/** New invoice, or (with ``edit``) changes to a pending one: its lines and its pending payment
 *  lines are saved together (FR-S5, FR-S10). Approved payment lines are shown, never changed. */
export default function InvoiceForm({ me, edit }: { me?: Me; edit?: InvoiceDetailData }) {
  const qc = useQueryClient();
  const customers = useQuery({ queryKey: ["customers"], queryFn: () => get<Customer[]>("/api/masters/customers/") });
  const items = useQuery({ queryKey: ["items"], queryFn: () => get<Item[]>("/api/masters/items/") });
  const rates = useQuery({ queryKey: ["last-rates"], queryFn: () => get<Record<string, string>>("/api/sales/last-rates/") });
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => get<Account[]>("/api/cash/accounts/") });

  const [customerText, setCustomerText] = useState("");
  const [date, setDate] = useState(() => edit?.doc_date ?? new Date().toISOString().slice(0, 10));
  const [lines, setLines] = useState<Line[]>(() => edit
    ? edit.lines.map((l) => ({ itemId: String(l.item_id), rate: l.rate, box: qty(l.parts.box), tray: qty(l.parts.tray), egg: qty(l.parts.egg), bag: qty(l.parts.bag) }))
    : [emptyLine()]);
  const [discount, setDiscount] = useState(() => (edit && Number(edit.discount) > 0 ? edit.discount : ""));
  const [memo, setMemo] = useState(() => edit?.memo ?? "");
  const [pays, setPays] = useState<PayLine[]>(() => edit
    ? edit.payments.filter((p) => p.status === "pending").map((p) => ({ id: p.id, accountId: String(p.financial_account_id), amount: p.amount }))
    : []);
  const locked = edit?.payments.filter((p) => p.status !== "pending") ?? [];
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<Saved | null>(null);
  const [busy, setBusy] = useState(false);
  const [key, setKey] = useState(newKey);

  useEffect(() => {
    if (!edit || customerText || !customers.data) return;
    const c = customers.data.find((x) => x.id === edit.customer_id);
    if (c) setCustomerText(label(c));
  }, [edit, customerText, customers.data]);

  const activeItems = items.data?.filter((i) => i.is_active) ?? [];
  const customer = customers.data?.find((c) => label(c) === customerText && c.is_active);
  const itemOf = (l: Line) => items.data?.find((i) => String(i.id) === l.itemId);

  const lineAmounts = lines.map((l) => lineCents(l, itemOf(l)));
  const subtotal = lineAmounts.reduce<number>((a, c) => a + (c ?? 0), 0);
  const discountCents = discount.trim() === "" ? 0 : toCents(discount);
  const net = subtotal - (discountCents ?? 0);
  const received = pays.reduce((a, p) => a + (toCents(p.amount) ?? 0), 0);
  const previous = customer ? Math.round(Number(customer.balance) * 100) : 0;
  const after = previous + net - received;

  function patch(i: number, change: Partial<Line>) {
    setLines((ls) => ls.map((l, n) => (n === i ? { ...l, ...change } : l)));
  }
  function chooseItem(i: number, itemId: string) {
    const it = items.data?.find((x) => String(x.id) === itemId);
    const rate = (rates.data?.[itemId] ?? it?.default_box_rate ?? "") as string;
    patch(i, { itemId, rate: rate ? Number(rate).toFixed(2) : "" });
  }

  const problem = useMemo(() => {
    if (!customer) return "Choose a customer from the list.";
    if (lineAmounts.some((a) => a === null)) return "Every line needs an item, a rate and a quantity.";
    if (discountCents === null) return "Discount is not a valid amount.";
    if (discountCents !== 0 && discountCents >= subtotal) return "Discount must be less than the lines.";
    if (pays.some((p) => !p.accountId || !toCents(p.amount))) return "Fill in each payment received.";
    return null;
  }, [customer, lineAmounts, discountCents, subtotal, pays]);

  async function save() {
    setBusy(true); setError(null);
    try {
      const body = {
        customer_id: customer!.id, doc_date: date, memo, discount: discount.trim() || (edit ? "0" : undefined),
        ...(edit ? {} : { approve_now: me?.role === "owner" }),
        lines: lines.map((l) => {
          const it = itemOf(l)!;
          const parts = it.kind === "egg"
            ? { box: l.box || "0", tray: l.tray || "0", egg: l.egg || "0" } : { bag: l.bag || "0" };
          return { item_id: it.id, rate: l.rate, parts };
        }),
        payments: pays.map((p) => ({ ...(p.id ? { id: p.id } : {}), financial_account_id: Number(p.accountId), amount: p.amount })),
      };
      setSaved(edit
        ? await api<Saved>("PATCH", `/api/sales/invoices/${edit.id}/`, body)
        : await api<Saved>("POST", "/api/sales/invoices/", body, key));
      qc.invalidateQueries();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not save.");
    } finally { setBusy(false); }
  }

  function reset() {
    setSaved(null); setLines([emptyLine()]); setPays([]); setDiscount(""); setMemo("");
    setCustomerText(""); setKey(newKey());
  }

  if (saved) {
    return (
      <section>
        <h1>{edit ? "Changes saved" : "Invoice saved"}</h1>
        <p role="status">
          {saved.number} is {saved.status === "approved" ? "approved" : "waiting for the Owner's approval"}.
        </p>
        <Link to={`/invoices/${saved.id}`}><button>Open / Print</button></Link>{" "}
        <button className="secondary" onClick={reset}>New invoice</button>
      </section>
    );
  }

  return (
    <section>
      <h1>{edit ? `Edit ${edit.number}` : "New invoice"}</h1>
      {edit && <p>Only a pending invoice can be changed. Every change is recorded.</p>}
      <form onKeyDown={enterMovesNext} onSubmit={(e) => e.preventDefault()}>
        <div className="row">
          <label>Customer
            <input list="customers-list" value={customerText} onChange={(e) => setCustomerText(e.target.value)}
              placeholder="Type to search" autoFocus />
          </label>
          <datalist id="customers-list">
            {customers.data?.filter((c) => c.is_active).map((c) => <option key={c.id} value={label(c)} />)}
          </datalist>
          <label>Date<input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
        </div>
        {customer?.over_limit && <p role="status" className="error">This customer is over their credit limit.</p>}

        {lines.map((l, i) => {
          const it = itemOf(l);
          const amount = lineAmounts[i];
          return (
            <div className="line-row" key={i} data-testid="line">
              <label>Item
                <select value={l.itemId} onChange={(e) => chooseItem(i, e.target.value)}>
                  <option value="">Choose…</option>
                  {activeItems.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
                </select>
              </label>
              <label>{it?.kind === "feed" ? "Rate per Bag" : "Box rate"}
                <input inputMode="decimal" value={l.rate} onChange={(e) => patch(i, { rate: e.target.value })} />
              </label>
              {it?.kind === "feed" ? (
                <label>Bags<input inputMode="numeric" value={l.bag} onChange={(e) => patch(i, { bag: e.target.value })} /></label>
              ) : (
                <>
                  <label>Boxes<input inputMode="numeric" value={l.box} onChange={(e) => patch(i, { box: e.target.value })} /></label>
                  <label>Trays<input inputMode="numeric" value={l.tray} onChange={(e) => patch(i, { tray: e.target.value })} /></label>
                  <label>Eggs<input inputMode="numeric" value={l.egg} onChange={(e) => patch(i, { egg: e.target.value })} /></label>
                </>
              )}
              <div aria-label="Line amount"><strong>{amount === null ? "" : money(fromCents(amount))}</strong></div>
              {lines.length > 1 && (
                <button type="button" className="secondary" aria-label="Remove line"
                  onClick={() => setLines((ls) => ls.filter((_, n) => n !== i))}>×</button>
              )}
            </div>
          );
        })}
        <button type="button" className="secondary" onClick={() => setLines((ls) => [...ls, emptyLine()])}>Add line</button>

        <div className="row" style={{ marginTop: 12 }}>
          <label>Discount<input inputMode="decimal" value={discount} onChange={(e) => setDiscount(e.target.value)} /></label>
          <label>Note<input value={memo} onChange={(e) => setMemo(e.target.value)} /></label>
        </div>

        <div className="card">
          <strong>Payment received</strong>
          {locked.map((p) => <p key={p.id}>{p.number}: {money(p.amount)} into {p.financial_account} ({p.status}, cannot be changed here)</p>)}
          {pays.map((p, i) => (
            <div className="row" key={i}>
              <label>Into
                <select value={p.accountId} onChange={(e) => setPays((ps) => ps.map((x, n) => n === i ? { ...x, accountId: e.target.value } : x))}>
                  <option value="">Choose…</option>
                  {accounts.data?.filter((a) => a.is_active).map((a) => <option key={a.id} value={a.id}>{a.kind === "custody" ? `${a.name} (partner holds it)` : a.name}</option>)}
                </select>
              </label>
              <label>Amount
                <input inputMode="decimal" value={p.amount}
                  onChange={(e) => setPays((ps) => ps.map((x, n) => n === i ? { ...x, amount: e.target.value } : x))} />
              </label>
              <button type="button" className="secondary" onClick={() => setPays((ps) => ps.filter((_, n) => n !== i))}>Remove</button>
            </div>
          ))}
          <button type="button" className="secondary"
            onClick={() => setPays((ps) => [...ps, { accountId: String(accounts.data?.find((a) => a.kind === "farm_cash")?.id ?? ""), amount: "" }])}>
            Add payment received
          </button>
        </div>

        <div className="totals" aria-label="Totals">
          <div><span>Previous balance</span><span>{money(fromCents(previous))}</span></div>
          <div><span>This invoice</span><span>{money(fromCents(net))}</span></div>
          <div><span>Received now</span><span>{money(fromCents(received))}</span></div>
          <div><strong>Balance after</strong><strong>{money(fromCents(after))}</strong></div>
        </div>

        {error && <p role="alert" className="error">{error}</p>}
        {problem && <p className="error">{problem}</p>}
        <WriteButton type="button" data-save disabled={busy || problem !== null} onClick={save}>
          {edit ? "Save changes" : me?.role === "owner" ? "Save and approve" : "Save for approval"}
        </WriteButton>
      </form>
    </section>
  );
}
