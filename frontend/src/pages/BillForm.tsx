import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, Me, api, get, newKey } from "../api";
import { enterMovesNext } from "../lib/enterNext";
import { fromCents, money, purchaseLineCents, toCents } from "../lib/money";
import { accountOptions, today, useAccounts } from "./kit";
import type { PurchaseItem } from "./PurchaseItems";
import type { Vendor } from "./Vendors";

interface Line { itemId: string; quantity: string; rate: string }
interface PayLine { id?: number; accountId: string; amount: string }
interface Saved { id: number; number: string; status: string; duplicate_of?: string[] }

export interface BillDetailData {
  id: number; number: string; doc_date: string; status: string; memo: string; vendor_id: number; vendor_bill_no: string; discount: string;
  lines: { item_id: number; quantity: string; rate: string }[];
  payments: { id: number; number: string; status: string; amount: string; financial_account_id: number; financial_account: string }[];
}

const emptyLine = (): Line => ({ itemId: "", quantity: "", rate: "" });

/** New bill, or (with ``edit``) changes to a pending one; "paid now" lines are saved with it. */
export default function BillForm({ me, edit }: { me?: Me; edit?: BillDetailData }) {
  const qc = useQueryClient();
  const vendors = useQuery({ queryKey: ["vendors"], queryFn: () => get<Vendor[]>("/api/purchases/vendors/") });
  const items = useQuery({ queryKey: ["purchase-items"], queryFn: () => get<PurchaseItem[]>("/api/purchases/items/") });
  const accounts = useAccounts();
  const [vendorId, setVendorId] = useState(() => (edit ? String(edit.vendor_id) : ""));
  const [date, setDate] = useState(() => edit?.doc_date ?? today());
  const [billNo, setBillNo] = useState(() => edit?.vendor_bill_no ?? "");
  const [lines, setLines] = useState<Line[]>(() => edit
    ? edit.lines.map((l) => ({ itemId: String(l.item_id), quantity: l.quantity, rate: l.rate })) : [emptyLine()]);
  const [discount, setDiscount] = useState(() => (edit && Number(edit.discount) > 0 ? edit.discount : ""));
  const [memo, setMemo] = useState(() => edit?.memo ?? "");
  const [pays, setPays] = useState<PayLine[]>(() => edit
    ? edit.payments.filter((p) => p.status === "pending").map((p) => ({ id: p.id, accountId: String(p.financial_account_id), amount: p.amount })) : []);
  const locked = edit?.payments.filter((p) => p.status !== "pending") ?? [];
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<Saved | null>(null);
  const [busy, setBusy] = useState(false);
  const [key, setKey] = useState(newKey);

  const amounts = lines.map((l) => purchaseLineCents(l.quantity, l.rate));
  const subtotal = amounts.reduce<number>((a, c) => a + (c ?? 0), 0);
  const discountCents = discount.trim() === "" ? 0 : toCents(discount);
  const net = subtotal - (discountCents ?? 0);
  const paid = pays.reduce((a, p) => a + (toCents(p.amount) ?? 0), 0);
  const vendor = vendors.data?.find((v) => String(v.id) === vendorId);
  const before = vendor ? Math.round(Number(vendor.balance) * 100) : 0;

  const problem = !vendorId ? "Choose a vendor."
    : amounts.some((a) => a === null) || lines.some((l) => !l.itemId) ? "Every line needs an item, a quantity and a rate."
    : discountCents === null ? "Discount is not a valid amount."
    : discountCents !== 0 && discountCents >= subtotal ? "Discount must be less than the lines."
    : pays.some((p) => !p.accountId || !toCents(p.amount)) ? "Fill in each payment made now."
    : null;

  function chooseItem(i: number, itemId: string) {
    const it = items.data?.find((x) => String(x.id) === itemId);
    setLines((ls) => ls.map((l, n) => (n === i ? { ...l, itemId, rate: l.rate || (it?.default_rate ? Number(it.default_rate).toFixed(2) : "") } : l)));
  }

  async function save() {
    setBusy(true); setError(null);
    try {
      const body = {
        vendor_id: Number(vendorId), doc_date: date, memo, vendor_bill_no: billNo, discount: discount.trim() || (edit ? "0" : undefined),
        ...(edit ? {} : { approve_now: me?.role === "owner" }),
        lines: lines.map((l) => ({ item_id: Number(l.itemId), quantity: l.quantity, rate: l.rate })),
        payments: pays.map((p) => ({ ...(p.id ? { id: p.id } : {}), financial_account_id: Number(p.accountId), amount: p.amount })),
      };
      setSaved(edit ? await api<Saved>("PATCH", `/api/purchases/bills/${edit.id}/`, body)
        : await api<Saved>("POST", "/api/purchases/bills/", body, key));
      qc.invalidateQueries();
    } catch (e) { setError(e instanceof ApiError ? e.message : "Could not save."); }
    finally { setBusy(false); }
  }

  if (saved) {
    return (
      <section>
        <h1>{edit ? "Changes saved" : "Bill saved"}</h1>
        <p role="status">{saved.number} is {saved.status === "approved" ? "approved" : "waiting for the Owner's approval"}.</p>
        {saved.duplicate_of && saved.duplicate_of.length > 0 && (
          <p role="note" className="flag">This vendor bill number was already used on {saved.duplicate_of.join(", ")}.</p>
        )}
        <Link to="/bills"><button>All bills</button></Link>{" "}
        {!edit && <button className="secondary" onClick={() => { setSaved(null); setLines([emptyLine()]); setPays([]); setDiscount(""); setMemo(""); setBillNo(""); setKey(newKey()); }}>New bill</button>}
      </section>
    );
  }

  return (
    <section>
      <h1>{edit ? `Edit ${edit.number}` : "New purchase bill"}</h1>
      {edit && <p>Only a pending bill can be changed. Every change is recorded.</p>}
      <form onKeyDown={enterMovesNext} onSubmit={(e) => e.preventDefault()}>
        <div className="row">
          <label>Vendor
            <select value={vendorId} onChange={(e) => setVendorId(e.target.value)}>
              <option value="">Choose…</option>
              {vendors.data?.filter((v) => v.is_active).map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
            </select>
          </label>
          <label>Date<input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
          <label>Vendor's bill number<input value={billNo} onChange={(e) => setBillNo(e.target.value)} /></label>
        </div>
        {lines.map((l, i) => {
          const it = items.data?.find((x) => String(x.id) === l.itemId);
          const a = amounts[i];
          return (
            <div className="row" key={i} data-testid="line">
              <label>Item
                <select value={l.itemId} onChange={(e) => chooseItem(i, e.target.value)}>
                  <option value="">Choose…</option>
                  {items.data?.filter((x) => x.is_active).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
                </select>
              </label>
              <label>Quantity{it ? ` (${it.unit_label})` : ""}
                <input inputMode="decimal" value={l.quantity} onChange={(e) => setLines((ls) => ls.map((x, n) => n === i ? { ...x, quantity: e.target.value } : x))} />
              </label>
              <label>Rate
                <input inputMode="decimal" value={l.rate} onChange={(e) => setLines((ls) => ls.map((x, n) => n === i ? { ...x, rate: e.target.value } : x))} />
              </label>
              <div aria-label="Line amount"><strong>{a === null ? "" : money(fromCents(a))}</strong></div>
              {lines.length > 1 && <button type="button" className="secondary" aria-label="Remove line" onClick={() => setLines((ls) => ls.filter((_, n) => n !== i))}>×</button>}
            </div>
          );
        })}
        <button type="button" className="secondary" onClick={() => setLines((ls) => [...ls, emptyLine()])}>Add line</button>
        <div className="row" style={{ marginTop: 12 }}>
          <label>Discount<input inputMode="decimal" value={discount} onChange={(e) => setDiscount(e.target.value)} /></label>
          <label>Note<input value={memo} onChange={(e) => setMemo(e.target.value)} /></label>
        </div>
        <div className="card">
          <strong>Paid now</strong>
          {locked.map((p) => <p key={p.id}>{p.number}: {money(p.amount)} from {p.financial_account} ({p.status}, cannot be changed here)</p>)}
          {pays.map((p, i) => (
            <div className="row" key={i}>
              <label>From
                <select value={p.accountId} onChange={(e) => setPays((ps) => ps.map((x, n) => n === i ? { ...x, accountId: e.target.value } : x))}>
                  <option value="">Choose…</option>
                  {accountOptions(accounts.data).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                </select>
              </label>
              <label>Amount<input inputMode="decimal" value={p.amount} onChange={(e) => setPays((ps) => ps.map((x, n) => n === i ? { ...x, amount: e.target.value } : x))} /></label>
              <button type="button" className="secondary" onClick={() => setPays((ps) => ps.filter((_, n) => n !== i))}>Remove</button>
            </div>
          ))}
          <button type="button" className="secondary"
            onClick={() => setPays((ps) => [...ps, { accountId: String(accounts.data?.find((a) => a.kind === "farm_cash")?.id ?? ""), amount: "" }])}>
            Add payment made now
          </button>
        </div>
        <div className="totals" aria-label="Totals">
          <div><span>We owed before</span><span>{money(fromCents(before))}</span></div>
          <div><span>This bill</span><span>{money(fromCents(net))}</span></div>
          <div><span>Paid now</span><span>{money(fromCents(paid))}</span></div>
          <div><strong>We owe after</strong><strong>{money(fromCents(before + net - paid))}</strong></div>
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
