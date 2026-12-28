import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { ConsoleGate } from "./Console";
import { isPlatformHost } from "./host";

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

type Sent = { url: string; method: string; body?: string };
const farm = { id: 7, name: "Alpha Farm", address: "alpha.example.com", plan: "Trial", plan_code: "trial", state: "trial", on_hold: false,
  trial_ends_at: "2027-01-10T00:00:00Z", paid_until: null, cancel_pending: false, created_at: "2026-12-01T00:00:00Z", last_activity: null, people: 1, people_limit: 2 };

function server(opts: { signedIn: boolean; sent?: Sent[]; extra?: Record<string, unknown> }) {
  const sent = opts.sent ?? [];
  let signedIn = opts.signedIn;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    sent.push({ url, method, body: init?.body as string | undefined });
    const path = url.split("?")[0];
    if (path === "/api/platform/me/") return signedIn ? json({ login_name: "ops1", display_name: "Ops One" }) : json({ detail: "no" }, 403);
    if (path === "/api/platform/login/") {
      const b = JSON.parse(String(init?.body));
      if (b.password === "right-password-1") { signedIn = true; return json({ detail: "ok" }); }
      return json({ detail: "Wrong login name or password." }, 400);
    }
    const table: Record<string, unknown> = {
      "/api/platform/farms/": method === "POST" ? { id: 9, address: "new.example.com", owner_username: "boss1", password: "Abcdefgh23456789" } : [farm],
      "/api/platform/plans/": [{ id: 1, code: "standard", name: "Standard", period_days: 30, grace_days: 14, max_people: 5, is_active: true, features: { purchases: "on" } }],
      "/api/platform/invoices/": [{ id: 3, number: "SI-0001", farm_id: 7, farm: "Alpha Farm", kind: "invoice", plan: "Standard", amount: "100.00", due_date: "2027-01-15", for: null, outstanding: "100.00", created_at: "x" }],
      "/api/platform/payments/": [],
      "/api/platform/health/": { database: "ok", last_migration: "console.0001_console", last_migration_at: "2026-12-26T10:00:00Z", farms: 1, farms_by_state: { trial: 1 }, open_support_grants: 0, server_errors_24h: 2, server_errors_1h: 1, last_backup: null, backup_note: "No backup recorded yet. Run record_backup after each backup (docs/DEPLOYMENT.md)." },
      "/api/platform/audit/": { rows: [{ id: 1, at: "2026-12-26T10:00:00", actor: "ops1", action: "farm.provisioned", farm: "Alpha Farm", before: null, after: { address: "alpha" } }], page: 1, pages: 1, total: 1 },
      "/api/platform/support/": [], "/api/platform/announcements/": [],
      ...opts.extra,
    };
    return json(path in table ? table[path] : {});
  }));
  return sent;
}
const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><ConsoleGate /></QueryClientProvider>);
}

test("the console shows on the platform address only", () => {
  expect(isPlatformHost("platform.localhost")).toBe(true);
  expect(isPlatformHost("Platform.Localhost")).toBe(true);
  expect(isPlatformHost("demo.localhost")).toBe(false);
  expect(isPlatformHost("evil-platform.localhost")).toBe(false);
});

const raw = (g: Record<string, string>) => Object.entries(g);
test("farm screens never import the console and the console never imports farm screens", () => {
  const farmSide = raw(import.meta.glob<string>("../pages/*.tsx", { query: "?raw", import: "default", eager: true }))
    .concat(raw(import.meta.glob<string>("../App.tsx", { query: "?raw", import: "default", eager: true })));
  const consoleSide = raw(import.meta.glob<string>("./*.tsx", { query: "?raw", import: "default", eager: true }))
    .filter(([name]) => !name.endsWith(".test.tsx"));
  expect(farmSide.length).toBeGreaterThan(20);
  expect(consoleSide.length).toBeGreaterThanOrEqual(8);
  for (const [name, text] of farmSide) expect(text, name).not.toMatch(/from "(\.\.?\/)+console/);
  for (const [name, text] of consoleSide) expect(text, name).not.toMatch(/from "\.\.\/(pages|App)/);
});

test("a wrong password shows the refusal; the right one opens the console", async () => {
  server({ signedIn: false });
  show();
  await userEvent.type(await screen.findByLabelText("Login name"), "ops1");
  await userEvent.type(screen.getByLabelText("Password"), "nope");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Wrong login name or password.");
  await userEvent.clear(screen.getByLabelText("Password"));
  await userEvent.type(screen.getByLabelText("Password"), "right-password-1");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("tab", { name: "Farms" })).toBeInTheDocument();
  expect(await screen.findByText("Alpha Farm")).toBeInTheDocument();
});

test("farm list actions call the console routes", async () => {
  const sent = server({ signedIn: true });
  vi.spyOn(window, "prompt").mockReturnValue("14");
  vi.spyOn(window, "confirm").mockReturnValue(true);
  show();
  await screen.findByText("Alpha Farm");
  await userEvent.click(screen.getByRole("button", { name: "Extend trial" }));
  await userEvent.click(screen.getByRole("button", { name: "Suspend" }));
  await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
  const posts = sent.filter((s) => s.method === "POST").map((s) => s.url);
  expect(posts).toEqual(["/api/platform/farms/7/extend-trial/", "/api/platform/farms/7/suspend/", "/api/platform/farms/7/cancel/"]);
  expect(JSON.parse(sent.find((s) => s.url.endsWith("extend-trial/"))!.body!)).toEqual({ days: "14" });
});

test("a new farm shows its generated password once", async () => {
  server({ signedIn: true });
  show();
  await userEvent.click(await screen.findByRole("button", { name: "New farm" }));
  const form = screen.getByRole("form", { name: "New farm" });
  await userEvent.type(within(form).getByLabelText("Farm name"), "New Eggs");
  await userEvent.type(within(form).getByLabelText(/^Address/), "neweggs");
  await userEvent.type(within(form).getByLabelText(/^Owner's username/), "boss1");
  await userEvent.click(within(form).getByRole("button", { name: "Create farm" }));
  expect(await screen.findByText("Abcdefgh23456789")).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent("shown once");
});

test("a refused rule shows its message", async () => {
  server({ signedIn: true, extra: {} });
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.startsWith("/api/platform/me/")) return json({ login_name: "ops1", display_name: "" });
    if ((init?.method ?? "GET") === "POST") return json({ detail: "That address is reserved" }, 400);
    return json(url.includes("farms") ? [] : {});
  }));
  show();
  await userEvent.click(await screen.findByRole("button", { name: "New farm" }));
  await userEvent.click(screen.getByRole("button", { name: "Create farm" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("That address is reserved");
});

test("plans, billing, platform log and health screens render and post", async () => {
  const sent = server({ signedIn: true });
  vi.spyOn(window, "prompt").mockReturnValueOnce("100.00").mockReturnValueOnce("TX1");
  show();
  await screen.findByText("Alpha Farm");

  await userEvent.click(screen.getByRole("tab", { name: "Plans" }));
  const card = await screen.findByLabelText("Plan Standard");
  await userEvent.clear(within(card).getByLabelText("People allowed"));
  await userEvent.type(within(card).getByLabelText("People allowed"), "9");
  await userEvent.click(within(card).getByRole("button", { name: "Save plan" }));
  await waitFor(() => expect(sent.some((s) => s.method === "PUT" && s.url === "/api/platform/plans/1/")).toBe(true));
  expect(JSON.parse(sent.find((s) => s.method === "PUT")!.body!).max_people).toBe("9");

  await userEvent.click(screen.getByRole("tab", { name: "Billing" }));
  await userEvent.click(await screen.findByRole("button", { name: "Record payment" }));
  await waitFor(() => expect(sent.some((s) => s.url === "/api/platform/invoices/3/payments/")).toBe(true));
  expect(JSON.parse(sent.find((s) => s.url.endsWith("/payments/") && s.method === "POST")!.body!)).toMatchObject({ amount: "100.00", reference: "TX1" });

  await userEvent.click(screen.getByRole("tab", { name: "Platform log" }));
  expect(await screen.findByText("farm.provisioned")).toBeInTheDocument();

  await userEvent.click(screen.getByRole("tab", { name: "Health" }));
  expect(await screen.findByText(/No backup recorded yet/)).toBeInTheDocument();
});

test("sign out returns to the sign-in form", async () => {
  server({ signedIn: true });
  show();
  await screen.findByText("Alpha Farm");
  vi.stubGlobal("fetch", vi.fn(async () => json({ detail: "no" }, 403)));
  await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
  expect(await screen.findByRole("form", { name: "Operator sign in" })).toBeInTheDocument();
});
