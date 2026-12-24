function csrfToken(): string {
  return document.cookie.split("; ").find((c) => c.startsWith("csrftoken="))?.split("=")[1] ?? "";
}

export class ApiError extends Error {
  constructor(message: string, public status: number) {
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
  if (!r.ok) throw new ApiError(data?.detail ?? "Something went wrong.", r.status);
  return data as T;
}

export const get = <T,>(path: string) => api<T>("GET", path);

export async function getFarm(): Promise<{ name: string; currency_label: string }> {
  const r = await fetch("/api/auth/farm/");
  if (!r.ok) throw new Error("farm");
  return r.json();
}

export interface Me {
  farm_username: string;
  role: "owner" | "admin" | "custom";
  role_name?: string;
  /** Permission codes of the signed-in person. The menu follows them; the server is the guard. */
  permissions?: string[];
  farm: string;
  address: string;
  phone: string;
}

export async function signIn(username: string, password: string, keep: boolean): Promise<string | null> {
  await fetch("/api/auth/csrf/");
  const r = await fetch("/api/auth/login/", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
    body: JSON.stringify({ username, password, keep_signed_in: keep }),
  });
  if (r.ok) return null;
  if (r.status >= 500) return "Server problem. Please try again.";
  return "Wrong username or password.";
}

export async function signOut(): Promise<void> {
  await api("POST", "/api/auth/logout/");
}
