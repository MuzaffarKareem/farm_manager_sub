import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, Me, api, can, get, hasFeature } from "../api";
import { RoleRow } from "./Users";

interface Catalog {
  modules: { label: string; view: string; create: string | null }[];
  other: { code: string; label: string }[];
  owner_only: string[];
}

/** Custom roles (FR-U-13): ticks per module. The Owner-only permissions are not offered at all,
 *  and the server and the database refuse them as well. */
export default function Roles({ me }: { me: Me }) {
  const qc = useQueryClient();
  const manage = can(me, "users.manage");
  const roles = useQuery({ queryKey: ["roles"], queryFn: () => get<RoleRow[]>("/api/roles/") });
  const catalog = useQuery({ queryKey: ["role-codes"], queryFn: () => get<Catalog>("/api/roles/codes/") });
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const [name, setName] = useState("");
  const [codes, setCodes] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);

  function open(role: RoleRow | null) {
    setEditing(role ? role.id : "new"); setName(role?.name ?? ""); setCodes(role?.codes ?? []); setError(null);
  }
  const toggle = (code: string) => setCodes((c) => (c.includes(code) ? c.filter((x) => x !== code) : [...c, code]));

  async function save() {
    try {
      if (editing === "new") await api("POST", "/api/roles/", { name, codes });
      else await api("PUT", `/api/roles/${editing}/`, { name, codes });
      setEditing(null); setError(null); qc.invalidateQueries({ queryKey: ["roles"] });
    } catch (e) { setError(e instanceof ApiError ? e.message : "Could not save."); }
  }
  async function setActive(r: RoleRow) {
    try { await api("PUT", `/api/roles/${r.id}/`, { is_active: !r.is_active }); setError(null); qc.invalidateQueries({ queryKey: ["roles"] }); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Could not save."); }
  }

  return (
    <section>
      <h1>Roles</h1>
      {!hasFeature(me, "custom_roles") && (
        <p role="note">Custom roles are not part of your plan. Roles you already made keep working.</p>
      )}
      <p>Owner and Admin are built in. A custom role holds only the permissions ticked here, and never an Owner-only one.</p>
      <table>
        <thead><tr><th>Role</th><th>People</th><th>Permissions</th>{manage && <th />}</tr></thead>
        <tbody>
          {roles.data?.map((r) => (
            <tr key={r.id}>
              <td>{r.name}{!r.is_active && " (off)"}</td>
              <td>{r.people}</td>
              <td>{r.codes.join(", ") || "None"}</td>
              {manage && <td>
                <button className="secondary" onClick={() => open(r)}>Edit</button>{" "}
                <button className="secondary" onClick={() => setActive(r)}>{r.is_active ? "Turn off" : "Turn on"}</button>
              </td>}
            </tr>
          ))}
        </tbody>
      </table>
      {error && <p role="alert" className="error">{error}</p>}
      {manage && editing === null && hasFeature(me, "custom_roles") && <button onClick={() => open(null)}>New role</button>}
      {manage && editing !== null && catalog.data && (
        <div className="card">
          <h2>{editing === "new" ? "New role" : "Edit role"}</h2>
          <label>Name<input value={name} onChange={(e) => setName(e.target.value)} /></label>
          <table>
            <thead><tr><th>Module</th><th>See</th><th>Enter and edit</th></tr></thead>
            <tbody>
              {catalog.data.modules.map((m) => (
                <tr key={m.view}>
                  <td>{m.label}</td>
                  <td><input type="checkbox" aria-label={`${m.label}: see`} checked={codes.includes(m.view)} onChange={() => toggle(m.view)} /></td>
                  <td>{m.create ? <input type="checkbox" aria-label={`${m.label}: enter`} checked={codes.includes(m.create)} onChange={() => toggle(m.create!)} /> : "—"}</td>
                </tr>
              ))}
              {catalog.data.other.map((o) => (
                <tr key={o.code}>
                  <td colSpan={2}>{o.label}</td>
                  <td><input type="checkbox" aria-label={o.label} checked={codes.includes(o.code)} onChange={() => toggle(o.code)} /></td>
                </tr>
              ))}
            </tbody>
          </table>
          <WriteButton disabled={name.trim().length < 2} onClick={save}>Save role</WriteButton>{" "}
          <button className="secondary" onClick={() => setEditing(null)}>Cancel</button>
        </div>
      )}
    </section>
  );
}
