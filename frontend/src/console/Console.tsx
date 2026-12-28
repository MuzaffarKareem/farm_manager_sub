import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from "@tanstack/react-query";
import { FormEvent, ReactNode, useEffect, useState } from "react";
import { ApiError, api, get } from "../api";
import { TwoStepCard } from "../lib/TwoStep";
import Announcements from "./Announcements";
import Audit from "./Audit";
import Billing from "./Billing";
import Domains from "./Domains";
import Farms from "./Farms";
import Health from "./Health";
import Plans from "./Plans";
import Support from "./Support";

interface Operator { login_name: string; display_name: string }

const TABS: [string, string, () => ReactNode][] = [
  ["farms", "Farms", () => <Farms />],
  ["billing", "Billing", () => <Billing />],
  ["plans", "Plans", () => <Plans />],
  ["domains", "Own domains", () => <Domains />],
  ["support", "Support requests", () => <Support />],
  ["announcements", "Announcements", () => <Announcements />],
  ["audit", "Platform log", () => <Audit />],
  ["health", "Health", () => <Health />],
  ["security", "My sign-in", () => <TwoStepCard base="/api/platform" />],
];

export function message(e: unknown): string {
  return e instanceof ApiError ? e.message : "Something went wrong.";
}

function SignIn({ onDone }: { onDone: () => void }) {
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [needCode, setNeedCode] = useState(false);
  const [otp, setOtp] = useState("");
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { document.title = "Platform sign in"; fetch("/api/platform/csrf/"); }, []);
  async function submit(e: FormEvent) {
    e.preventDefault();
    try { await api("POST", "/api/platform/login/", { login_name: name, password, ...(otp ? { code: otp } : {}) }); onDone(); }
    catch (err) {
      if (!otp && /authenticator app/.test(message(err))) { setNeedCode(true); setError(null); }
      else setError(message(err));
    }
  }
  return (
    <main className="auth">
      <h1>Platform console</h1>
      <form onSubmit={submit} aria-label="Operator sign in">
        <label>Login name<input value={name} onChange={(e) => setName(e.target.value)} autoComplete="username" /></label>
        <label>Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" /></label>
        {needCode && <label>Code from your authenticator app (or a backup code)<input value={otp} onChange={(e) => setOtp(e.target.value)} autoComplete="one-time-code" inputMode="numeric" autoFocus /></label>}
        {error && <p role="alert" className="error">{error}</p>}
        <button type="submit">Sign in</button>
      </form>
    </main>
  );
}

export function ConsoleGate() {
  const qc = useQueryClient();
  const [tab, setTab] = useState("farms");
  const me = useQuery({ queryKey: ["op"], queryFn: () => get<Operator>("/api/platform/me/"), retry: false });
  useEffect(() => { if (me.data) document.title = "Platform console"; }, [me.data]);
  if (me.isLoading) return <p>Loading…</p>;
  if (!me.data) return <SignIn onDone={() => qc.invalidateQueries({ queryKey: ["op"] })} />;
  const current = TABS.find(([k]) => k === tab) ?? TABS[0];
  return (
    <div className="content">
      <h1>Platform console</h1>
      <p className="muted">
        Signed in as {me.data.display_name || me.data.login_name}.{" "}
        <button className="secondary" onClick={async () => { try { await api("POST", "/api/platform/logout/"); } catch { /* sign out anyway */ } finally { await qc.resetQueries(); } }}>Sign out</button>
      </p>
      <div className="tabs" role="tablist" aria-label="Console sections">
        {TABS.map(([k, label]) => (
          <button key={k} role="tab" aria-selected={k === current[0]} className={k === current[0] ? "on" : ""} onClick={() => setTab(k)}>{label}</button>
        ))}
      </div>
      <section aria-label={current[1]}>{current[2]()}</section>
    </div>
  );
}

export default function Console() {
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { staleTime: 3000 } } }));
  return <QueryClientProvider client={client}><ConsoleGate /></QueryClientProvider>;
}
