import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, Me, api, get, newKey } from "../api";
import { enterMovesNext } from "../lib/enterNext";
import { fromCents, money, purchaseLineCents, toCents } from "../lib/money";
import { EditPending, Listing, today } from "./kit";
import type { PurchaseItem } from "./PurchaseItems";
import type { Vendor } from "./Vendors";

interface Row { id: number; number: string; doc_date: string; status: string; summary: string; kind: string; amount: string }
interface Line { itemId: string; quantity: string; rate: string }

export default function CreditNotes({ me }: { me: Me }) {
  const qc = useQueryClient();
  const vendors = useQuery({ queryKey: ["vendors"], queryFn: () => get<Vendor[]>("/api/purchases/vendors/") });
  const items = useQuery({ queryKey: ["purchase-items"], queryFn: () => get<PurchaseItem[]>("/api/purchases/items/") });
  const list = useQuery({ queryKey: ["credit-notes"], queryFn: () => get<Listing<Row>>("/api/purchases/credit-notes/") });
  const [vendor, setVendor] = useState("");
  const [kind, setKind] = useState<"goods" | "discount">("goods");
  const [date, setDate] = useState(today);
  const [amount, setAmount] = useState("");
  const [memo, setMemo] = useState("");
  const [lines, setLines] = useState<Line[]>([{ itemId: "", quantity: "", rate: "" }]);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [key, setKey] = useState(newKey);

  const cents = lines.map((l) => purchaseLineCents(l.quantity, l.rate));
  const goodsTotal = cents.reduce<number>((a, c) => a + (c ?? 0), 0);
  const valid = !!vendor && (kind === "goods" ? cents.every((c) => c !== null) && lines.every((l) => l.itemId) : !!toCents(amount));

  async function save() {
    setError(null);
    try {
      const r = await api<{ number: string; status: string }>("POST", "/api/purchases/credit-notes/", {
        vendor_id: Number(vendor), doc_date: date, kind, memo, ...(me.role === "owner" ? { approve_now: true } : {}),
        ...(kind === "goods" ? { lines: lines.map((l) => ({ item_id: Number(l.itemId), quantity: l.quantity, rate: l.rate })) } : { amount }),
      }, key);
      setDone(r.status === "approved" ? `${r.number} saved and approved.` : `${r.number} saved and waiting for the Owner's approval.`);
      setAmount(""); setMemo(""); setLines([{ itemId: "", quantity: "", rate: "" }]); setKey(newKey());
      qc.invalidateQueries();
    } catch (e) { setDone(null); setError(e instanceof ApiError ? e.message : "Could not save."); }
  }

  return (
    <section>
      <h1>Vendor credit notes</h1>
      <form className="card" onKeyDown={enterMovesNext} onSubmit={(e) => e.preventDefault()}>
        <div className="row">
          <label>Vendor
            <select value={vendor} onChange={(e) => setVendor(e.target.value)}>
              <option value="">Choose…</option>
              {vendors.data?.filter((v) => v.is_active).map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
            </select>
          </label>
          <label>Kind
            <select value={kind} onChange={(e) => setKind(e.target.value as "goods" | "discount")}>
              <option value="goods">Goods sent back</option><option value="discount">Discount</option>
            </select>
          </label>
          <label>Date<input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
          <label>Note<input value={memo} onChange={(e) => setMemo(e.target.value)} /></label>
        </div>
        {kind === "discount" ? (
          <div className="row"><label>Amount<input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} /></label></div>
        ) : (
          <>
            {lines.map((l, i) => (
              <div className="row" key={i} data-testid="line">
                <label>Item
                  <select value={l.itemId} onChange={(e) => setLines((ls) => ls.map((x, n) => n === i ? { ...x, itemId: e.target.value } : x))}>
                    <option value="">Choose…</option>
                    {items.data?.filter((x) => x.is_active).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
                  </select>
                </label>
                <label>Quantity<input inputMode="decimal" value={l.quantity} onChange={(e) => setLines((ls) => ls.map((x, n) => n === i ? { ...x, quantity: e.target.value } : x))} /></label>
                <label>Rate<input inputMode="decimal" value={l.rate} onChange={(e) => setLines((ls) => ls.map((x, n) => n === i ? { ...x, rate: e.target.value } : x))} /></label>
                <div aria-label="Line amount"><strong>{cents[i] === null ? "" : money(fromCents(cents[i] as number))}</strong></div>
                {lines.length > 1 && <button type="button" className="secondary" aria-label="Remove line" onClick={() => setLines((ls) => ls.filter((_, n) => n !== i))}>×</button>}
              </div>
            ))}
            <button type="button" className="secondary" onClick={() => setLines((ls) => [...ls, { itemId: "", quantity: "", rate: "" }])}>Add line</button>
            <p>Credit: <strong>{money(fromCents(goodsTotal))}</strong></p>
          </>
        )}
        <WriteButton type="button" data-save disabled={!valid} onClick={save}>{me.role === "owner" ? "Save and approve" : "Save for approval"}</WriteButton>
        {done && <p role="status">{done}</p>}
        {error && <p role="alert" className="error">{error}</p>}
      </form>
      {list.data && <p>{list.data.count} credit notes · total {money(list.data.total)}</p>}
      <table>
        <thead><tr><th>Number</th><th>Date</th><th>What</th><th className="num">Amount</th><th>Status</th><th /></tr></thead>
        <tbody>
          {list.data?.rows.map((r) => (
            <tr key={r.id}>
              <td>{r.number}</td><td>{r.doc_date}</td><td>{r.summary}</td><td className="num">{money(r.amount)}</td>
              <td><span className="badge">{r.status}</span></td>
              <td>{r.status === "pending" && <EditPending noAmount={r.kind === "goods"} url={`/api/purchases/credit-notes/${r.id}/`} onDone={() => qc.invalidateQueries()} />}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
