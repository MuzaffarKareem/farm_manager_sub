import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, Me, api, can, get } from "../api";

export interface Person {
  id: number; farm_username: string; display_name: string; role: "owner" | "admin" | "custom";
  role_name: string; custom_role_id: number | null; is_active: boolean;
  partner_id: number | null; partner: string | null; is_you: boolean;
}
export interface InvitationRow { id: number; role_name: string; state: string; expires_at: string; used_by: string | null }
export interface RoleRow { id: number; name: string; is_active: boolean; codes: string[]; people: number }

const fail = (e: unknown) => (e instanceof ApiError ? e.message : "Could not save.");

/** People of the farm (FR-U-1..9). Everyone with users.view sees the list; only the Owner
 *  (users.manage) sees the buttons, and the server refuses everyone else anyway. */
export default function Users({ me }: { me: Me }) {
  const qc = useQueryClient();
  const manage = can(me, "users.manage");
  const people = useQuery({ queryKey: ["users"], queryFn: () => get<Person[]>("/api/users/") });
  const roles = useQuery({ queryKey: ["roles"], queryFn: () => get<RoleRow[]>("/api/roles/") });
  const partners = useQuery({
    queryKey: ["picker-partners"], enabled: manage,
    queryFn: () => get<{ id: number; name: string }[]>("/api/pickers/partners/"),
  });
  const invitations = useQuery({ queryKey: ["invitations"], queryFn: () => get<InvitationRow[]>("/api/invitations/") });
  const [inviteRole, setInviteRole] = useState("admin");
  const [code, setCode] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [username, setUsername] = useState("");
  const [display, setDisplay] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState("admin");
  const [heir, setHeir] = useState("");
  const [confirm, setConfirm] = useState("");
  const activeRoles = (roles.data ?? []).filter((r) => r.is_active);

  async function run(fn: () => Promise<unknown>, done?: string) {
    try { await fn(); setError(null); setNote(done ?? null); qc.invalidateQueries({ queryKey: ["users"] }); qc.invalidateQueries({ queryKey: ["roles"] }); }
    catch (e) { setError(fail(e)); setNote(null); }
  }
  const roleBody = (value: string) =>
    value.startsWith("c:") ? { role: "custom", custom_role_id: Number(value.slice(2)) } : { role: value };

  async function add() {
    await run(async () => {
      await api("POST", "/api/users/", { farm_username: username, display_name: display, password, ...roleBody(role) });
      setUsername(""); setDisplay(""); setPassword("");
    }, "Person added. Hand over the first password in person.");
  }
  async function invite() {
    try {
      const r = await api<{ code: string }>("POST", "/api/invitations/", roleBody(inviteRole));
      setCode(r.code); setError(null); qc.invalidateQueries({ queryKey: ["invitations"] });
    } catch (e) { setError(fail(e)); }
  }
  function resetPassword(p: Person) {
    const next = window.prompt(`New password for ${p.farm_username} (at least 10 characters)`);
    if (next) run(() => api("POST", `/api/users/${p.id}/reset-password/`, { password: next }), `Password changed for ${p.farm_username}.`);
  }

  return (
    <section>
      <h1>People</h1>
      <p className="page-sub muted">Who can sign in and what they can do.</p>
      <table>
        <thead><tr><th>Username</th><th>Name</th><th>Role</th><th>Partner</th><th>Status</th>{manage && <th />}</tr></thead>
        <tbody>
          {people.data?.map((p) => (
            <tr key={p.id}>
              <td>{p.farm_username}{p.is_you && " (you)"}</td>
              <td>{p.display_name}</td>
              <td>
                {manage && p.role !== "owner" ? (
                  <select aria-label={`Role of ${p.farm_username}`}
                    value={p.role === "custom" ? `c:${p.custom_role_id}` : p.role}
                    onChange={(e) => run(() => api("PATCH", `/api/users/${p.id}/`, roleBody(e.target.value)))}>
                    <option value="admin">Admin</option>
                    {activeRoles.map((r) => <option key={r.id} value={`c:${r.id}`}>{r.name}</option>)}
                  </select>
                ) : p.role_name}
              </td>
              <td>
                {manage && partners.data ? (
                  <select aria-label={`Partner of ${p.farm_username}`} value={p.partner_id ?? ""}
                    onChange={(e) => run(() => api("PUT", `/api/users/${p.id}/partner/`, { partner_id: e.target.value ? Number(e.target.value) : null }))}>
                    <option value="">None</option>
                    {partners.data.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
                    {p.partner_id && !partners.data.some((x) => x.id === p.partner_id) && <option value={p.partner_id}>{p.partner}</option>}
                  </select>
                ) : (p.partner ?? "")}
              </td>
              <td>{p.is_active ? "Active" : "Off"}</td>
              {manage && (
                <td>
                  {p.role !== "owner" && (
                    <button className="secondary" onClick={() => run(() => api("POST", `/api/users/${p.id}/${p.is_active ? "deactivate" : "activate"}/`))}>
                      {p.is_active ? "Deactivate" : "Activate"}
                    </button>
                  )}{" "}
                  {!p.is_you && <button className="secondary" onClick={() => resetPassword(p)}>Reset password</button>}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
      {error && <p role="alert" className="error">{error}</p>}
      {note && <p role="status">{note}</p>}

      {manage && (
        <>
          <h2>Add a person</h2>
          <div className="card row">
            <label>Username<input value={username} onChange={(e) => setUsername(e.target.value)} /></label>
            <label>Name<input value={display} onChange={(e) => setDisplay(e.target.value)} /></label>
            <label>First password<input type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
            <label>Role
              <select value={role} onChange={(e) => setRole(e.target.value)}>
                <option value="admin">Admin</option>
                {activeRoles.map((r) => <option key={r.id} value={`c:${r.id}`}>{r.name}</option>)}
              </select>
            </label>
            <WriteButton disabled={!username.trim() || !password} onClick={add}>Add person</WriteButton>
          </div>

          <h2>Invite a person</h2>
          <p>Create a one-time code, valid for 7 days, and read it out. The person opens the sign-in page and chooses "I have an invitation code".</p>
          <div className="card row">
            <label>Role
              <select aria-label="Invitation role" value={inviteRole} onChange={(e) => setInviteRole(e.target.value)}>
                <option value="admin">Admin</option>
                {activeRoles.map((r) => <option key={r.id} value={`c:${r.id}`}>{r.name}</option>)}
              </select>
            </label>
            <button onClick={invite}>Create invitation code</button>
          </div>
          {code && <p role="status">Invitation code: <strong>{code}</strong>. It is shown only now.</p>}
          <table>
            <thead><tr><th>Role</th><th>Status</th><th>Valid until</th><th /></tr></thead>
            <tbody>
              {invitations.data?.map((i) => (
                <tr key={i.id}>
                  <td>{i.role_name}</td><td>{i.state}{i.used_by ? ` (${i.used_by})` : ""}</td>
                  <td>{i.expires_at.slice(0, 10)}</td>
                  <td>{i.state === "waiting" && <button className="secondary" onClick={() => run(() => api("POST", `/api/invitations/${i.id}/revoke/`).then(() => qc.invalidateQueries({ queryKey: ["invitations"] })))}>Revoke</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>

          <h2>Transfer ownership</h2>
          <div className="card row">
            <label>New Owner
              <select value={heir} onChange={(e) => setHeir(e.target.value)}>
                <option value="">Choose a person</option>
                {people.data?.filter((p) => p.is_active && p.role !== "owner").map((p) => <option key={p.id} value={p.id}>{p.farm_username}</option>)}
              </select>
            </label>
            <label>Your password<input type="password" autoComplete="current-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} /></label>
            <WriteButton disabled={!heir || !confirm} onClick={() => {
              if (window.confirm("You will become an Admin. Continue?"))
                run(async () => { await api("POST", "/api/users/ownership/", { membership_id: Number(heir), password: confirm }); setConfirm(""); setHeir(""); qc.invalidateQueries({ queryKey: ["me"] }); }, "Ownership moved.");
            }}>Transfer ownership</WriteButton>
          </div>
        </>
      )}
    </section>
  );
}
