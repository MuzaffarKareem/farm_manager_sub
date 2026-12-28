import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, api, get } from "../api";

const fail = (e: unknown) => (e instanceof ApiError ? e.message : "Could not save.");

interface Status { enabled: boolean; backup_codes_left: number }

/** Two-step sign-in (FR-U-11): set up an authenticator app, see the backup codes once, turn off.
 *  `base` is "/api/auth" on a farm and "/api/platform" in the console. */
export function TwoStepCard({ base, required = false, onChange }: { base: string; required?: boolean; onChange?: () => void }) {
  const qc = useQueryClient();
  const status = useQuery({ queryKey: ["two-step", base], queryFn: () => get<Status>(`${base}/two-step/`) });
  const [setup, setSetup] = useState<{ secret: string; uri: string } | null>(null);
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [backup, setBackup] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const refresh = () => { qc.invalidateQueries({ queryKey: ["two-step", base] }); onChange?.(); };

  async function start() {
    try { setSetup(await api("POST", `${base}/two-step/setup/`, {})); setError(null); } catch (e) { setError(fail(e)); }
  }
  async function confirm() {
    try {
      const r = await api<{ backup_codes: string[] }>("POST", `${base}/two-step/confirm/`, { code });
      setBackup(r.backup_codes); setSetup(null); setCode(""); setError(null);
      qc.invalidateQueries({ queryKey: ["two-step", base] });
    } catch (e) { setError(fail(e)); }
  }
  async function turnOff() {
    try {
      await api("POST", `${base}/two-step/disable/`, { password, code });
      setPassword(""); setCode(""); setError(null); refresh();
    } catch (e) { setError(fail(e)); }
  }

  if (!status.data) return <p>Loading…</p>;
  return (
    <section>
      <h1>Two-step sign-in</h1>
      {required && !status.data.enabled && !backup && (
        <p role="status">Your plan requires two-step sign-in for the Owner. Set it up to continue.</p>
      )}
      <div className="card">
        {backup ? (
          <>
            <p role="status">Two-step sign-in is on. Write these backup codes down and keep them somewhere safe. Each works once if you lose your phone. They are shown only now.</p>
            <ul aria-label="Backup codes">{backup.map((c) => <li key={c}><code>{c}</code></li>)}</ul>
            <button onClick={() => { setBackup(null); refresh(); }}>I have saved them</button>
          </>
        ) : status.data.enabled ? (
          <>
            <p>Two-step sign-in is <strong>on</strong>. Backup codes left: {status.data.backup_codes_left}.</p>
            {!required && (
              <>
                <label>Password<input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
                <label>Code from your app (or a backup code)<input value={code} onChange={(e) => setCode(e.target.value)} autoComplete="one-time-code" inputMode="numeric" /></label>
                <button className="secondary" disabled={!password || !code} onClick={turnOff}>Turn off</button>
              </>
            )}
          </>
        ) : setup ? (
          <>
            <p>In your authenticator app (Google Authenticator, Microsoft Authenticator, Authy…) add an account by typing this key, then enter the six-digit code it shows.</p>
            <p><code aria-label="Setup key">{setup.secret}</code></p>
            <p className="muted">Phone apps that open links can also use: <a href={setup.uri}>add to app</a>.</p>
            <label>Six-digit code<input value={code} onChange={(e) => setCode(e.target.value)} autoComplete="one-time-code" inputMode="numeric" /></label>
            <button disabled={code.length < 6} onClick={confirm}>Turn on</button>
          </>
        ) : (
          <>
            <p>Two-step sign-in is <strong>off</strong>. When it is on, signing in needs your password and a code from an app on your phone.</p>
            <button onClick={start}>Set up</button>
          </>
        )}
      </div>
      {error && <p role="alert" className="error">{error}</p>}
    </section>
  );
}
