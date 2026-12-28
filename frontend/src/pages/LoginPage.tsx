import { FormEvent, KeyboardEvent, useEffect, useState } from "react";
import { NEEDS_CODE, getFarm, joinFarm, signIn } from "../api";
import { applyBranding } from "../lib/brand";

export default function LoginPage({ onSignedIn }: { onSignedIn: () => void }) {
  const [farmName, setFarmName] = useState("");
  const [logo, setLogo] = useState<string | null>(null);
  const [legal, setLegal] = useState<{ terms: string | null; privacy: string | null }>({ terms: null, privacy: null });
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [keep, setKeep] = useState(false);
  const [capsLock, setCapsLock] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [joining, setJoining] = useState(false);
  const [code, setCode] = useState("");
  const [display, setDisplay] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [needCode, setNeedCode] = useState(false);
  const [otp, setOtp] = useState("");

  useEffect(() => {
    fetch("/api/auth/legal/").then((r) => (r.ok ? r.json() : null)).then((d) => { if (d) setLegal(d); }).catch(() => undefined);
    getFarm().then((f) => {
      setFarmName(f.name);
      setLogo(f.logo ?? null);
      applyBranding(f);
      document.title = `Sign in - ${f.name}`; // the farm's own name, never a hard-coded one
    }).catch(() => setError("Cannot reach the server. Check your internet."));
  }, []);

  async function submit(e: FormEvent) {
    e.preventDefault();
    try {
      const problem = await signIn(username, password, keep, otp);
      if (problem === NEEDS_CODE) { setNeedCode(true); setError(null); }
      else if (problem) setError(problem);
      else onSignedIn();
    } catch {
      setError("No internet connection.");
    }
  }

  async function join(e: FormEvent) {
    e.preventDefault();
    try {
      const problem = await joinFarm({ code, farm_username: username, display_name: display, password });
      if (problem) { setError(problem); return; }
      setError(null); setJoining(false); setCode(""); setPassword("");
      setNotice("You have joined. Sign in with your new username and password.");
    } catch {
      setError("No internet connection.");
    }
  }

  const onKey = (e: KeyboardEvent) => setCapsLock(e.getModifierState("CapsLock"));

  return (
    <main className="auth">
      <h1>{logo && <img className="brand-logo" src={logo} alt="" />}{farmName}</h1>
      {joining ? (
        <form onSubmit={join} aria-label="Join with an invitation">
          <p>Enter the invitation code the Owner gave you and choose your own username and password (at least 10 characters).</p>
          <label>Invitation code<input value={code} onChange={(e) => setCode(e.target.value)} autoComplete="off" /></label>
          <label>Your name<input value={display} onChange={(e) => setDisplay(e.target.value)} autoComplete="name" /></label>
          <label>Username<input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" /></label>
          <label>Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" /></label>
          {error && <p role="alert">{error}</p>}
          <button type="submit">Join</button>{" "}
          <button type="button" className="secondary" onClick={() => { setJoining(false); setError(null); }}>Back to sign in</button>
        </form>
      ) : (
      <form onSubmit={submit}>
        <label>Username<input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" /></label>
        <label>Password<input type="password" value={password} onKeyUp={onKey}
          onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" /></label>
        {capsLock && <p role="status">Caps Lock is on.</p>}
        {needCode && (
          <label>Code from your authenticator app (or a backup code)
            <input value={otp} onChange={(e) => setOtp(e.target.value)} autoComplete="one-time-code" inputMode="numeric" autoFocus />
          </label>
        )}
        <label className="check"><input type="checkbox" checked={keep} onChange={(e) => setKeep(e.target.checked)} /> Keep me signed in</label>
        {error && <p role="alert">{error}</p>}
        {notice && <p role="status">{notice}</p>}
        <button type="submit">Sign in</button>
        <p><button type="button" className="secondary" onClick={() => { setJoining(true); setError(null); setNotice(null); }}>I have an invitation code</button></p>
      </form>
      )}
      {(legal.terms || legal.privacy) && (
        <footer className="legal">
          {legal.terms && <details><summary>Terms of use</summary><pre>{legal.terms}</pre></details>}
          {legal.privacy && <details><summary>Privacy notice</summary><pre>{legal.privacy}</pre></details>}
        </footer>
      )}
    </main>
  );
}
