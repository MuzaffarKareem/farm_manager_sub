import { FormEvent, KeyboardEvent, useEffect, useState } from "react";
import { getFarm, signIn } from "../api";

export default function LoginPage({ onSignedIn }: { onSignedIn: () => void }) {
  const [farmName, setFarmName] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [keep, setKeep] = useState(false);
  const [capsLock, setCapsLock] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getFarm().then((f) => {
      setFarmName(f.name);
      document.title = `Sign in - ${f.name}`; // the farm's own name, never a hard-coded one
    }).catch(() => setError("Cannot reach the server. Check your internet."));
  }, []);

  async function submit(e: FormEvent) {
    e.preventDefault();
    try {
      const problem = await signIn(username, password, keep);
      if (problem) setError(problem);
      else onSignedIn();
    } catch {
      setError("No internet connection.");
    }
  }

  const onKey = (e: KeyboardEvent) => setCapsLock(e.getModifierState("CapsLock"));

  return (
    <main>
      <h1>{farmName}</h1>
      <form onSubmit={submit}>
        <label>Username<input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" /></label>
        <label>Password<input type="password" value={password} onKeyUp={onKey}
          onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" /></label>
        {capsLock && <p role="status">Caps Lock is on.</p>}
        <label><input type="checkbox" checked={keep} onChange={(e) => setKeep(e.target.checked)} /> Keep me signed in</label>
        {error && <p role="alert">{error}</p>}
        <button type="submit">Sign in</button>
      </form>
    </main>
  );
}
