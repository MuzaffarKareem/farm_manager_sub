import type { Branding } from "./lib/brand";
function csrfToken(): string {
  return document.cookie.split("; ").find((c) => c.startsWith("csrftoken="))?.split("=")[1] ?? "";
}

export class ApiError extends Error {
  constructor(message: string, public status: number, public code?: string) {
    super(message);
  }
}

export function newKey(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

/** JSON call to the farm's own API. POSTs that create documents pass an Idempotency-Key. */
export async function api<T>(method: string, path: string, body?: unknown, key?: string): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (method !== "GET") headers["X-CSRFToken"] = csrfToken();
  if (key) headers["Idempotency-Key"] = key;
  let r: Response;
  try {
    r = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new ApiError("No internet connection.", 0);
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(data?.detail ?? "Something went wrong.", r.status, data?.code);
  return data as T;
}

// A person who may only CREATE documents is refused the full lists (they carry balances) and gets
// the picker list of names and ids instead (SRS 17, decision 3 of M7).
const PICKER_FALLBACK: Record<string, string> = {
  "/api/masters/customers/": "/api/pickers/customers/",
  "/api/masters/items/": "/api/pickers/items/",
  "/api/cash/accounts/": "/api/pickers/accounts/",
  "/api/purchases/vendors/": "/api/pickers/vendors/",
  "/api/purchases/items/": "/api/pickers/purchase-items/",
  "/api/expenses/heads/": "/api/pickers/heads/",
  "/api/partners/": "/api/pickers/partners/",
};

export async function get<T>(path: string): Promise<T> {
  try {
    return await api<T>("GET", path);
  } catch (e) {
    const fallback = PICKER_FALLBACK[path];
    if (!(e instanceof ApiError && e.status === 403 && fallback)) throw e;
    const rows = await api<unknown[]>("GET", fallback);
    return (path === "/api/partners/" ? { rows, flagged: 0 } : rows) as T;
  }
}

/** Does the signed-in person hold this permission code? Owner and Admin fall back to their role
 *  when a (test) payload carries no codes. Comfort only: the server is the guard. */
export function can(me: Me, code: string | string[]): boolean {
  const wanted = Array.isArray(code) ? code : [code];
  if (me.permissions) return wanted.some((c) => me.permissions!.includes(c));
  return me.role === "owner" || (me.role === "admin" && wanted.some((c) => c !== "users.manage"));
}

/** False only when the plan says so; unknown (an old answer) counts as included. */
export function hasFeature(me: Me, key: string): boolean {
  return me.features?.[key] !== false;
}

export async function getFarm(): Promise<{ name: string; currency_label: string; palette?: string; tokens?: Branding["tokens"]; logo?: string | null }> {
  const r = await fetch("/api/auth/farm/");
  if (!r.ok) throw new Error("farm");
  return r.json();
}

export interface Me {
  farm_username: string;
  role: "owner" | "admin" | "custom" | "support";
  role_name?: string;
  /** Permission codes of the signed-in person. The menu follows them; the server is the guard. */
  permissions?: string[];
  /** Lines from the operator for this farm's screens (plain text). */
  announcements?: { id: number; text: string }[];
  /** The farm's own look: name, palette, logo, currency label. */
  branding?: Branding;
  currency_label?: string;
  /** True until the Owner replaces the first password the operator made. */
  must_change_password?: boolean;
  /** Two-step sign-in: on for this person, and whether the plan makes it compulsory for them. */
  two_step?: { enabled: boolean; required: boolean };
  /** The line every screen shows about the subscription (null state: none; banner null: nothing). */
  subscription?: { state: string | null; banner: string | null };
  /** What the farm's plan includes (purchases, custom_roles, ...). The server refuses the rest. */
  features?: Record<string, boolean>;
  /** Set only inside a support session (the operator looking in); shown as a banner. */
  support?: { operator: string; ends_at: string };
  farm: string;
  address: string;
  phone: string;
}

/** Returned by signIn when the password was right and the authenticator code is still needed. */
export const NEEDS_CODE = "code-required";

export async function signIn(username: string, password: string, keep: boolean, code = ""): Promise<string | null> {
  await fetch("/api/auth/csrf/");
  const r = await fetch("/api/auth/login/", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
    body: JSON.stringify({ username, password, keep_signed_in: keep, ...(code ? { code } : {}) }),
  });
  if (r.ok) return null;
  if (r.status >= 500) return "Server problem. Please try again.";
  if (r.status === 400) {
    const body = await r.json().catch(() => null);
    if (body?.code_required) return code ? String(body.detail) : NEEDS_CODE;
  }
  if (r.status === 403) {  // right password, but the farm's subscription locks this role out
    const body = await r.json().catch(() => null);
    if (body?.detail) return String(body.detail);
  }
  return "Wrong username or password.";
}

/** A new person joins THIS farm with an invitation code. Returns the server's message on failure. */
export async function joinFarm(f: { code: string; farm_username: string; display_name: string; password: string }): Promise<string | null> {
  await fetch("/api/auth/csrf/");
  const r = await fetch("/api/auth/join/", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
    body: JSON.stringify(f),
  });
  if (r.ok) return null;
  if (r.status >= 500) return "Server problem. Please try again.";
  return (await r.json().catch(() => ({})))?.detail ?? "Could not join.";
}

export interface FarmLink { id: number; name: string; host: string; current: boolean }

/** The address of another farm, on the same port and scheme as this page. */
export const farmUrl = (host: string) => `${window.location.protocol}//${host}${window.location.port ? `:${window.location.port}` : ""}/`;

export async function signOut(): Promise<void> {
  await api("POST", "/api/auth/logout/");
}
