import { WriteButton } from "../lib/gates";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChangeEvent, useEffect, useState } from "react";
import { ApiError, Me, api, get } from "../api";
import type { Branding as Look, Tokens } from "../lib/brand";

interface Palette { key: string; label: string; tokens: { light: Tokens; dark: Tokens } }
interface Page extends Look { farm_name: string; display_name: string; palettes: Palette[]; logo_max_bytes: number }

const toBase64 = (file: File) => new Promise<string>((resolve, reject) => {
  const r = new FileReader();
  r.onload = () => resolve(String(r.result).split(",")[1] ?? "");
  r.onerror = () => reject(new Error("The file could not be read"));
  r.readAsDataURL(file);
});

interface Domain { allowed: boolean; addresses: string[]; request: { host: string; status: string } | null }

function OwnDomain() {
  const qc = useQueryClient();
  const d = useQuery({ queryKey: ["own-domain"], queryFn: () => get<Domain>("/api/onboarding/domain/") });
  const [host, setHost] = useState("");
  const [error, setError] = useState<string | null>(null);
  async function ask() {
    try { await api("POST", "/api/onboarding/domain/", { host }); setError(null); setHost(""); qc.invalidateQueries({ queryKey: ["own-domain"] }); }
    catch (e) { setError(e instanceof ApiError ? e.message : "Could not send."); }
  }
  if (!d.data) return null;
  return (
    <div className="card" aria-label="Your own domain">
      <h3>Your own web address</h3>
      <p>Your farm is at: {d.data.addresses.join(", ")}</p>
      {!d.data.allowed && <p className="muted">An own domain is not part of your plan.</p>}
      {d.data.allowed && (
        <>
          {d.data.request && <p role="status">Last request: {d.data.request.host} ({d.data.request.status}).</p>}
          <label>Request an address you own (for example eggs.yourfarm.com)
            <input value={host} onChange={(e) => setHost(e.target.value)} autoCapitalize="none" />
          </label>
          {error && <p role="alert" className="error">{error}</p>}
          <button onClick={ask} disabled={!host.trim()}>Send request</button>
          <p className="muted">After we check that the address points to us, it is added next to your current one.</p>
        </>
      )}
    </div>
  );
}

/** The Owner's screen for the farm's own name, logo, colours and currency label (FR-BR1). */
export default function Branding({ me }: { me: Me }) {
  const qc = useQueryClient();
  const page = useQuery({ queryKey: ["branding"], queryFn: () => get<Page>("/api/branding/") });
  const [name, setName] = useState("");
  const [currency, setCurrency] = useState("");
  const [palette, setPalette] = useState("green");
  const [logo, setLogo] = useState<{ data: string; name: string } | null>(null);
  const [removeLogo, setRemoveLogo] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const p = page.data;
  useEffect(() => {
    if (p) { setName(p.display_name); setCurrency(p.currency_label); setPalette(p.palette); }
  }, [p?.display_name, p?.currency_label, p?.palette]);

  async function pick(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    if (p && file.size > p.logo_max_bytes) { setError("The logo is larger than 200 KB; make it smaller."); e.target.value = ""; return; }
    if (!["image/png", "image/jpeg"].includes(file.type)) { setError("The logo must be a PNG or JPEG picture."); e.target.value = ""; return; }
    setError(null); setRemoveLogo(false);
    setLogo({ data: await toBase64(file), name: file.name });
  }

  async function save() {
    try {
      await api("PUT", "/api/branding/", {
        display_name: name, currency_label: currency, palette,
        ...(logo ? { logo: logo.data } : {}), ...(removeLogo ? { remove_logo: true } : {}),
      });
      setError(null); setSaved(true); setLogo(null); setRemoveLogo(false);
      qc.invalidateQueries({ queryKey: ["branding"] }); qc.invalidateQueries({ queryKey: ["me"] });
    } catch (e) { setError(e instanceof ApiError ? e.message : "Could not save."); setSaved(false); }
  }

  if (!p) return <section><h1>Name, logo & colours</h1></section>;
  return (
    <section>
      <h1>Name, logo & colours</h1>
      <p>This is how your farm appears on its sign-in page, menu, tab title and every printed page.</p>
      <div className="card">
        <label>Name to print (leave empty to use "{p.farm_name}")
          <input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} placeholder={p.farm_name} />
        </label>
        <label>Currency label shown on amounts (up to 10 characters, no conversion)
          <input value={currency} maxLength={10} onChange={(e) => setCurrency(e.target.value)} />
        </label>
        <fieldset className="swatches">
          <legend>Colour scheme</legend>
          {p.palettes.map((pal) => (
            <label key={pal.key} className="swatch">
              <input type="radio" name="palette" value={pal.key} checked={palette === pal.key} onChange={() => setPalette(pal.key)} />
              <span className="dot" style={{ background: pal.tokens.light.accent }} aria-hidden="true" />
              {pal.label}
            </label>
          ))}
        </fieldset>
        <div>
          <p>Logo (PNG or JPEG, up to 200 KB)</p>
          {p.logo && !removeLogo && !logo && <p><img className="brand-logo" src={p.logo} alt="Current logo" /></p>}
          {logo && <p role="status">Ready to save: {logo.name}</p>}
          <label>Choose a logo file<input type="file" accept="image/png,image/jpeg" onChange={pick} /></label>
          {p.logo && <button type="button" className="secondary" onClick={() => { setRemoveLogo(true); setLogo(null); }}>Remove logo</button>}
          {removeLogo && <p role="status">The logo will be removed when you save.</p>}
        </div>
        {error && <p role="alert" className="error">{error}</p>}
        {saved && <p role="status">Saved. {me.farm}'s screens now use it.</p>}
        <WriteButton onClick={save}>Save</WriteButton>
      </div>
      <OwnDomain />
    </section>
  );
}
