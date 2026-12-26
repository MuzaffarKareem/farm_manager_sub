import { useState } from "react";
import { ApiError, api } from "../api";

const fail = (e: unknown) => (e instanceof ApiError ? e.message : "Could not save.");

/** Self-service password change (FR-U-6). Other sessions of this person end by themselves. */
export function ChangePassword({ onDone }: { onDone?: () => void } = {}) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  async function save() {
    if (next !== again) { setError("The two new passwords are not the same."); return; }
    try {
      await api("POST", "/api/auth/change-password/", { current_password: current, new_password: next });
      setError(null); setDone(true); setCurrent(""); setNext(""); setAgain("");
      onDone?.();
    } catch (e) { setError(fail(e)); setDone(false); }
  }
  return (
    <section>
      <h1>Change my password</h1>
      <div className="card">
        <label>Current password<input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} /></label>
        <label>New password (at least 10 characters)<input type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} /></label>
        <label>New password again<input type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} /></label>
        <button disabled={!current || !next} onClick={save}>Change password</button>
      </div>
      {error && <p role="alert" className="error">{error}</p>}
      {done && <p role="status">Password changed. Your other sign-ins have ended.</p>}
    </section>
  );
}

/** A person who already has a login joins a second farm with the farm's address and a code. */
export function JoinAnotherFarm() {
  const [address, setAddress] = useState("");
  const [code, setCode] = useState("");
  const [username, setUsername] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  async function join() {
    try {
      const r = await api<{ detail: string }>("POST", "/api/auth/accept-invitation/", { address, code, farm_username: username });
      setError(null); setDone(r.detail); setCode("");
    } catch (e) { setError(fail(e)); setDone(null); }
  }
  return (
    <section>
      <h1>Join another farm</h1>
      <p>Ask the other farm's Owner for its address and an invitation code. You keep your password; choose the username you will use there.</p>
      <div className="card">
        <label>Farm address (for example, greenfield.example.com)<input value={address} onChange={(e) => setAddress(e.target.value)} /></label>
        <label>Invitation code<input value={code} autoComplete="off" onChange={(e) => setCode(e.target.value)} /></label>
        <label>Your username in that farm<input value={username} onChange={(e) => setUsername(e.target.value)} /></label>
        <button disabled={!address || !code || !username} onClick={join}>Join farm</button>
      </div>
      {error && <p role="alert" className="error">{error}</p>}
      {done && <p role="status">{done}</p>}
    </section>
  );
}
