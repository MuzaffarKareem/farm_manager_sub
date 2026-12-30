import { WriteButton } from "../lib/gates";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FormEvent, useState } from "react";
import { Link } from "react-router-dom";
import { api, get, newKey } from "../api";
import { money } from "../lib/money";

export interface Customer {
  id: number; name: string; phone: string; address: string; notes: string; credit_limit: string | null;
  is_active: boolean; is_walk_in: boolean; balance: string; credit: string; over_limit: boolean;
}

export default function Customers() {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [warn, setWarn] = useState<string | null>(null);
  const [edit, setEdit] = useState<Customer | null>(null);
  const [ob, setOb] = useState<Customer | null>(null);
  const customers = useQuery({ queryKey: ["customers"], queryFn: () => get<Customer[]>("/api/masters/customers/") });

  const save = useMutation({
    mutationFn: (v: { id?: number; body: Record<string, unknown> }) =>
      v.id ? api<Customer>("PATCH", `/api/masters/customers/${v.id}/`, v.body)
           : api<Customer & { duplicate_name?: boolean }>("POST", "/api/masters/customers/", v.body),
    onSuccess: (c) => {
      setError(null); setEdit(null);
      setWarn((c as { duplicate_name?: boolean }).duplicate_name ? `Another customer is already called "${c.name}".` : null);
      qc.invalidateQueries({ queryKey: ["customers"] });
    },
    onError: (e: Error) => setError(e.message),
  });
  const toggle = useMutation({
    mutationFn: (c: Customer) => api("POST", `/api/masters/customers/${c.id}/${c.is_active ? "deactivate" : "activate"}/`),
    onSuccess: () => { setError(null); qc.invalidateQueries({ queryKey: ["customers"] }); },
    onError: (e: Error) => setError(e.message),
  });

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    save.mutate({
      id: edit?.id,
      body: { name: f.get("name"), phone: f.get("phone"), address: f.get("address"), credit_limit: f.get("credit_limit") },
    });
  }

  return (
    <section>
      <h1>Customers</h1>
      <p className="page-sub muted">Who buys from the farm, their balances and credit limits.</p>
      {error && <p role="alert" className="error">{error}</p>}
      {warn && <p role="status">{warn}</p>}
      <form key={edit?.id ?? "new"} onSubmit={submit} className="card row">
        <label>Name<input name="name" defaultValue={edit?.name ?? ""} required /></label>
        <label>Phone<input name="phone" defaultValue={edit?.phone ?? ""} /></label>
        <label>Address<input name="address" defaultValue={edit?.address ?? ""} /></label>
        <label>Credit limit (blank = none)<input name="credit_limit" inputMode="decimal" defaultValue={edit?.credit_limit ?? ""} /></label>
        <WriteButton type="submit">{edit ? "Save changes" : "Add customer"}</WriteButton>
        {edit && <button type="button" className="secondary" onClick={() => setEdit(null)}>Cancel</button>}
      </form>
      {ob && <OpeningBalance customer={ob} onDone={() => { setOb(null); qc.invalidateQueries(); }} />}
      <table>
        <thead><tr><th>Name</th><th>Phone</th><th className="num">Owes</th><th className="num">Credit</th><th /></tr></thead>
        <tbody>
          {customers.data?.map((c) => (
            <tr key={c.id} style={c.is_active ? undefined : { opacity: 0.55 }}>
              <td>{c.name}{c.is_walk_in && " (walk-in)"}{!c.is_active && " (inactive)"}{" "}
                {c.over_limit && <span className="badge error">Over limit</span>}</td>
              <td>{c.phone}</td>
              <td className="num">{money(c.balance)}</td>
              <td className="num">{Number(c.credit) > 0 ? money(c.credit) : ""}</td>
              <td>
                <Link to={`/customers/${c.id}/statement`}>Statement</Link>{" "}
                <button className="secondary" onClick={() => setEdit(c)}>Edit</button>{" "}
                {!c.is_walk_in && <button className="secondary" onClick={() => setOb(c)}>Opening balance</button>}{" "}
                {!c.is_walk_in && <button className="secondary" onClick={() => toggle.mutate(c)}>{c.is_active ? "Deactivate" : "Activate"}</button>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function OpeningBalance({ customer, onDone }: { customer: Customer; onDone: () => void }) {
  const [error, setError] = useState<string | null>(null);
  const [key] = useState(newKey);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    try {
      await api("POST", "/api/sales/opening-balances/",
        { customer_id: customer.id, doc_date: f.get("date"), amount: f.get("amount") }, key);
      onDone();
    } catch (err) { setError((err as Error).message); }
  }
  return (
    <form onSubmit={submit} className="card row">
      <strong>Opening balance for {customer.name} (goes to the Owner for approval)</strong>
      <label>Date<input name="date" type="date" required /></label>
      <label>Amount owed<input name="amount" inputMode="decimal" required /></label>
      <WriteButton type="submit">Save</WriteButton>
      <button type="button" className="secondary" onClick={onDone}>Cancel</button>
      {error && <p role="alert" className="error">{error}</p>}
    </form>
  );
}
