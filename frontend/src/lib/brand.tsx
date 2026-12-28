/** The farm's own look (SRS 19.3): palette tokens, logo, currency label. Applied once when the
 *  sign-in page or the signed-in screens learn them; nothing here names a farm. */
export interface Tokens { accent: string; on: string; strong: string; soft: string }
export interface Branding {
  name: string; currency_label: string; palette: string;
  tokens: { light: Tokens; dark: Tokens }; logo: string | null;
}

let current: { logo: string | null; name: string } = { logo: null, name: "" };
let currency = "";

export function currencyLabel(): string { return currency; }

const css = (t: Tokens) =>
  `--accent:${t.accent};--on-accent:${t.on};--accent-strong:${t.strong};--accent-soft:${t.soft};--ok:${t.accent};`;

export function applyBranding(b: Partial<Branding> & { currency_label?: string }) {
  currency = (b.currency_label ?? "").trim();
  current = { logo: b.logo ?? null, name: b.name ?? "" };
  if (!b.tokens || typeof document === "undefined") return;
  let el = document.getElementById("brand-style");
  if (!el) { el = document.createElement("style"); el.id = "brand-style"; document.head.appendChild(el); }
  el.textContent = `:root{${css(b.tokens.light)}}[data-theme="dark"]{${css(b.tokens.dark)}}`;
}

/** The farm's logo, when it has one. Decorative: the farm's name is printed beside it. */
export function BrandLogo({ className = "brand-logo" }: { className?: string }) {
  return current.logo ? <img className={className} src={current.logo} alt="" /> : null;
}
