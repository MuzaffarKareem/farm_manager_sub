import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, get } from "../api";
import { message } from "./Console";

interface Plan { id: number; code: string; name: string; period_days: number; grace_days: number; max_people: number; price: string | null; is_active: boolean; features: Record<string, string> }
const FEATURES: Record<string, [string, string[]]> = {
  purchases: ["Purchases on credit", ["on", "off"]],
  custom_roles: ["Custom roles", ["on", "off"]],
  own_domain: ["Own domain", ["on", "off"]],
  export: ["Export of data", ["on", "off"]],
  two_step: ["2-step sign-in", ["off", "optional", "required_owner"]],
};

function PlanCard({ plan, onSaved }: { plan: Plan; onSaved: () => void }) {
  const [v, setV] = useState({ name: plan.name, max_people: String(plan.max_people), period_days: String(plan.period_days), grace_days: String(plan.grace_days), price: plan.price ?? "" });
  const [features, setFeatures] = useState(plan.features);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  async function save() {
    try { await api("PUT", `/api/platform/plans/${plan.id}/`, { ...v, features }); setError(null); setSaved(true); onSaved(); }
    catch (e) { setError(message(e)); setSaved(false); }
  }
  return (
    <div className="card" aria-label={`Plan ${plan.name}`}>
      <h3>{plan.name} <span className="muted">({plan.code})</span></h3>
      <label>Name<input value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} /></label>
      <label>Price per period (empty: no automatic bills)<input inputMode="decimal" value={v.price} onChange={(e) => setV({ ...v, price: e.target.value })} /></label>
      <label>People allowed<input inputMode="numeric" value={v.max_people} onChange={(e) => setV({ ...v, max_people: e.target.value })} /></label>
      <label>Days per paid period<input inputMode="numeric" value={v.period_days} onChange={(e) => setV({ ...v, period_days: e.target.value })} /></label>
      <label>Grace days<input inputMode="numeric" value={v.grace_days} onChange={(e) => setV({ ...v, grace_days: e.target.value })} /></label>
      {Object.entries(FEATURES).map(([key, [label, options]]) => (
        <label key={key}>{label}
          <select value={features[key] ?? options[0]} onChange={(e) => setFeatures({ ...features, [key]: e.target.value })}>
            {options.map((o) => <option key={o} value={o}>{o}</option>)}
          </select>
        </label>
      ))}
      {error && <p role="alert" className="error">{error}</p>}
      {saved && <p role="status">Saved.</p>}
      <button onClick={save}>Save plan</button>
    </div>
  );
}

export default function Plans() {
  const qc = useQueryClient();
  const plans = useQuery({ queryKey: ["plans"], queryFn: () => get<Plan[]>("/api/platform/plans/") });
  return <div>{(plans.data ?? []).map((p) => <PlanCard key={p.id} plan={p} onSaved={() => qc.invalidateQueries({ queryKey: ["plans"] })} />)}</div>;
}
