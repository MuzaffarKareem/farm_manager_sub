import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ReactNode, useState } from "react";
import { ApiError, Me, api, get, newKey } from "../api";
import { enterMovesNext } from "../lib/enterNext";
import { money, toCents } from "../lib/money";

export const today = () => new Date().toISOString().slice(0, 10);

export interface Account {
  id: number; name: string; kind: "farm_cash" | "bank" | "custody"; partner_id: number | null;
  holds_cash: boolean; is_active: boolean; balance: string; negative: boolean;
}

export function useAccounts() {
  return useQuery({ queryKey: ["accounts"], queryFn: () => get<Account[]>("/api/cash/accounts/") });
}

export interface Option { value: string; label: string }
export interface Field {
  name: string; label: string; kind: "text" | "money" | "date" | "select";
  options?: Option[]; required?: boolean; initial?: string; keep?: boolean;
}
type Values = Record<string, string>;

/** One form for every money document: required fields, money checked as typed, an idempotency
 *  key per attempt, and for the Owner a box that approves the entry in the same step (FR-A6). */
export function DocForm({ fields, url, me, label, build, onSaved }: {
  fields: Field[]; url: string; me: Me; label: string;
  build?: (v: Values) => Record<string, unknown>; onSaved?: () => void;
}) {
  const qc = useQueryClient();
  const initial = () => Object.fromEntries(fields.map((f) => [f.name, f.initial ?? (f.kind === "date" ? today() : "")]));
  const [v, setV] = useState<Values>(initial);
  const [approveNow, setApproveNow] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [key, setKey] = useState(newKey);
  const [busy, setBusy] = useState(false);

  const missing = fields.some((f) => f.required && !v[f.name]?.trim()) ||
    fields.some((f) => f.kind === "money" && f.required && !toCents(v[f.name] ?? ""));

  async function save() {
    setError(null); setBusy(true);
    try {
      const payload = { ...(build ? build(v) : v), ...(me.role === "owner" && approveNow ? { approve_now: true } : {}) };
      const r = await api<{ number?: string; status?: string }>("POST", url, payload, key);
      setDone(r.status === "approved" ? `${r.number ?? "Saved"} saved and approved.`
        : `${r.number ?? "Saved"} saved and waiting for the Owner's approval.`);
      setV((old) => Object.fromEntries(fields.map((f) => [f.name, f.keep || f.kind === "select" || f.kind === "date" ? old[f.name] : (f.initial ?? "")])));
      setKey(newKey());
      qc.invalidateQueries();
      onSaved?.();
    } catch (e) {
      setDone(null); setError(e instanceof ApiError ? e.message : "Could not save.");
    } finally { setBusy(false); }
  }

  return (
    <form className="card" onKeyDown={enterMovesNext} onSubmit={(e) => e.preventDefault()}>
      <div className="row">
        {fields.map((f) => (
          <label key={f.name}>{f.label}
            {f.kind === "select" ? (
              <select value={v[f.name]} onChange={(e) => { setV({ ...v, [f.name]: e.target.value }); setDone(null); }}>
                <option value="">Choose…</option>
                {f.options?.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
            ) : (
              <input type={f.kind === "date" ? "date" : "text"} inputMode={f.kind === "money" ? "decimal" : undefined}
                value={v[f.name]} onChange={(e) => { setV({ ...v, [f.name]: e.target.value }); setDone(null); }} />
            )}
          </label>
        ))}
        {me.role === "owner" && (
          <label style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
            <input type="checkbox" checked={approveNow} onChange={(e) => setApproveNow(e.target.checked)} /> Approve now
          </label>
        )}
        <WriteButton type="button" data-save disabled={missing || busy} onClick={save}>{label}</WriteButton>
      </div>
      {done && <p role="status">{done}</p>}
      {error && <p role="alert" className="error">{error}</p>}
    </form>
  );
}

export interface Listing<T> { rows: T[]; count: number; total: string }

export function Flag({ children }: { children: ReactNode }) {
  return <span className="flag" role="note">{children}</span>;
}

export function Amount({ value, flag }: { value: string; flag?: string }) {
  const negative = Number(value) < 0;
  return <span className={negative ? "error" : undefined}>{money(value)}{negative && flag ? <> <Flag>{flag}</Flag></> : null}</span>;
}

/** Edit the amount and note of a pending document (audited by the server). */
export function EditPending({ url, onDone, noAmount }: { url: string; onDone: () => void; noAmount?: boolean }) {
  const [error, setError] = useState<string | null>(null);
  async function edit() {
    const amount = noAmount ? null : window.prompt("New amount (leave empty to keep)");
    const memo = window.prompt("New note (leave empty to keep)");
    const body: Record<string, string> = {};
    if (amount?.trim()) body.amount = amount.trim();
    if (memo?.trim()) body.memo = memo.trim();
    if (!Object.keys(body).length) return;
    try { await api("PATCH", url, body); setError(null); onDone(); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not change."); }
  }
  return <>
    <WriteButton className="secondary" onClick={edit}>Edit</WriteButton>
    {error && <span role="alert" className="error"> {error}</span>}
  </>;
}

export const accountOptions = (accounts: Account[] | undefined, pick: (a: Account) => boolean = () => true): Option[] =>
  (accounts ?? []).filter((a) => a.is_active && pick(a)).map((a) => ({ value: String(a.id), label: a.name }));
