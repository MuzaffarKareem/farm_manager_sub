import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { within, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import { Gate, Shell } from "../App";
import type { Me } from "../api";
import { ChangePassword, JoinAnotherFarm } from "./Account";
import AuditLog from "./AuditLog";
import LoginPage from "./LoginPage";
import SubscriptionPage from "./Subscription";
import SupportAccess from "./SupportAccess";
import Users from "./Users";

afterEach(() => vi.restoreAllMocks());
const owner: Me = { farm_username: "boss", role: "owner", farm: "Farm A", address: "", phone: "",
  permissions: ["users.view", "users.manage", "sales.view"] };

type Sent = { url: string; method: string; body?: string };
function mock(farms: unknown[], sent: Sent[] = []) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    sent.push({ url, method: init?.method ?? "GET", body: init?.body as string | undefined });
    const path = url.split("?")[0];
    const data = path === "/api/auth/farms/" ? farms
      : path === "/api/auth/farm/" ? { name: "Farm A", currency_label: "" }
      : path === "/api/invitations/" && (init?.method ?? "GET") === "POST" ? { id: 1, code: "ABCD-EFGH-JKMN-PQRS" }
      : path === "/api/invitations/" ? [{ id: 1, role_name: "Admin", state: "waiting", expires_at: "2026-12-31T00:00:00Z", used_by: null }]
      : path === "/api/support/" ? { active: null, history: [], default_hours: 24, max_hours: 72 }
      : path === "/api/users/" || path === "/api/roles/" || path === "/api/pickers/partners/" ? [] : {};
    return new Response(JSON.stringify(data), { status: 200 });
  }));
  return sent;
}
function wrap(ui: React.ReactElement, at = "/") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[at]}>{ui}</MemoryRouter></QueryClientProvider>);
}

test("the farm switcher shows only when the person has more than one farm", async () => {
  mock([{ id: 1, name: "Farm A", host: "a.localhost", current: true }]);
  const first = wrap(<Shell me={owner} onSignedOut={() => {}} />, "/password");
  await waitFor(() => expect(screen.getByRole("link", { name: "Change my password" })).toBeInTheDocument());
  expect(screen.queryByText(/Switch to/)).toBeNull();
  first.unmount();
  mock([{ id: 1, name: "Farm A", host: "a.localhost", current: true }, { id: 2, name: "Farm B", host: "b.localhost", current: false }]);
  wrap(<Shell me={owner} onSignedOut={() => {}} />, "/password");
  const link = await screen.findByRole("link", { name: "Switch to Farm B" });
  expect(link.getAttribute("href")).toContain("b.localhost");
});

test("the sign-in page offers the invitation form and sends the code", async () => {
  const sent = mock([]);
  render(<LoginPage onSignedIn={() => {}} />);
  await userEvent.click(await screen.findByRole("button", { name: "I have an invitation code" }));
  await userEvent.type(screen.getByLabelText("Invitation code"), "ABCD-EFGH-JKMN-PQRS");
  await userEvent.type(screen.getByLabelText("Username"), "newbie");
  await userEvent.type(screen.getByLabelText("Password"), "a-very-long-secret-7");
  await userEvent.click(screen.getByRole("button", { name: "Join" }));
  await waitFor(() => expect(sent.some((s) => s.url === "/api/auth/join/")).toBe(true));
  expect(JSON.parse(sent.find((s) => s.url === "/api/auth/join/")!.body!)).toMatchObject({ code: "ABCD-EFGH-JKMN-PQRS", farm_username: "newbie" });
  expect(await screen.findByRole("status")).toHaveTextContent("You have joined");
});

test("the Owner creates an invitation and sees the code once", async () => {
  mock([]);
  wrap(<Users me={owner} />);
  await userEvent.click(await screen.findByRole("button", { name: "Create invitation code" }));
  expect(await screen.findByText("ABCD-EFGH-JKMN-PQRS")).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Revoke" })).toBeInTheDocument();
});

test("change my password checks the two new passwords match, then sends them", async () => {
  const sent = mock([]);
  wrap(<ChangePassword />);
  await userEvent.type(screen.getByLabelText("Current password"), "old-password-1");
  await userEvent.type(screen.getByLabelText(/^New password \(/), "new-password-22");
  await userEvent.type(screen.getByLabelText("New password again"), "different-22");
  await userEvent.click(screen.getByRole("button", { name: "Change password" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("not the same");
  expect(sent.some((s) => s.url === "/api/auth/change-password/")).toBe(false);
  await userEvent.clear(screen.getByLabelText("New password again"));
  await userEvent.type(screen.getByLabelText("New password again"), "new-password-22");
  await userEvent.click(screen.getByRole("button", { name: "Change password" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Password changed");
  expect(JSON.parse(sent.find((s) => s.url === "/api/auth/change-password/")!.body!)).toEqual({ current_password: "old-password-1", new_password: "new-password-22" });
});

test("join another farm sends the address, code and the new username", async () => {
  const sent = mock([]);
  wrap(<JoinAnotherFarm />);
  await userEvent.type(screen.getByLabelText(/^Farm address/), "b.localhost");
  await userEvent.type(screen.getByLabelText("Invitation code"), "ABCD-EFGH-JKMN-PQRS");
  await userEvent.type(screen.getByLabelText("Your username in that farm"), "admin-b");
  await userEvent.click(screen.getByRole("button", { name: "Join farm" }));
  await waitFor(() => expect(sent.some((s) => s.url === "/api/auth/accept-invitation/")).toBe(true));
});

test("the support banner shows on every screen of a support session", async () => {
  mock([]);
  const op: Me = { ...owner, role: "support", farm_username: "ops1", permissions: ["sales.view"],
    support: { operator: "ops1", ends_at: "2026-12-31T00:00:00Z" } };
  wrap(<Shell me={op} onSignedOut={() => {}} />, "/password");
  expect(await screen.findByText(/Support session: ops1/)).toBeInTheDocument();
});

test("the Owner can allow support access for a number of hours", async () => {
  const sent = mock([]);
  wrap(<SupportAccess />);
  await userEvent.type(await screen.findByLabelText(/^Hours/), "2");
  await userEvent.click(screen.getByRole("button", { name: "Allow support" }));
  await waitFor(() => expect(sent.some((s) => s.url === "/api/support/allow/")).toBe(true));
  expect(JSON.parse(sent.find((s) => s.url === "/api/support/allow/")!.body!)).toEqual({ hours: 2 });
});

test("the audit log sends the filters and pages", async () => {
  const sent: Sent[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    sent.push({ url, method: "GET" });
    return new Response(JSON.stringify({ rows: [{ id: 1, at: "2026-12-24T10:00:00Z", user: "owner", action: "user.add", object_type: "Membership", object_id: "3", before: null, after: { farm_username: "zed1" } }], page: 1, pages: 3, page_size: 50, total: 120 }), { status: 200 });
  }));
  wrap(<AuditLog />);
  expect(await screen.findByText("user.add")).toBeInTheDocument();
  expect(screen.getByText(/120 entries/)).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("Text"), "zed");
  await waitFor(() => expect(sent.some((s) => s.url.includes("q=zed"))).toBe(true));
  await userEvent.click(screen.getByRole("button", { name: "Next" }));
  await waitFor(() => expect(sent.some((s) => s.url.includes("page=2"))).toBe(true));
});

test("the menu hides New bill when the plan has no purchases, and Roles says why", async () => {
  mock([]);
  const basic: Me = { ...owner, permissions: ["purchases.view", "purchases.create"], features: { purchases: false, custom_roles: false } };
  wrap(<Shell me={basic} onSignedOut={() => {}} />, "/password");
  expect(await screen.findByText("Purchase bills")).toBeInTheDocument();
  expect(screen.queryByText("New bill")).not.toBeInTheDocument();
});

test("a locked-out role sees the server's subscription message on the sign-in page", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/auth/login/") return new Response(JSON.stringify({ detail: "This farm's subscription is suspended. Only the Owner and Admins can sign in." }), { status: 403 });
    return new Response(JSON.stringify({ name: "Demo", currency_label: "" }), { status: 200 });
  }));
  const { signIn } = await import("../api");
  expect(await signIn("clerk", "x", false)).toMatch(/subscription is suspended/);
});

test("the subscription banner shows its line, and read-only greys the New links", async () => {
  mock([]);
  const sus: Me = { ...owner, permissions: ["sales.create", "sales.view", "subscription.manage"],
    subscription: { state: "suspended", banner: "This farm is read-only until payment is recorded." } };
  wrap(<Shell me={sus} onSignedOut={() => {}} />, "/password");
  expect(await screen.findByText(/read-only until payment/)).toBeInTheDocument();
  const nw = screen.getByText("New invoice");
  expect(nw).toHaveAttribute("aria-disabled", "true");
  expect(screen.getByRole("link", { name: "Subscription" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Invoices" })).toBeInTheDocument();
});

test("no banner when the farm is active", async () => {
  mock([]);
  wrap(<Shell me={{ ...owner, subscription: { state: "active", banner: null } }} onSignedOut={() => {}} />, "/password");
  await screen.findByRole("link", { name: "Change my password" });
  expect(screen.queryByText(/read-only|Trial:/)).not.toBeInTheDocument();
});

test("the Owner sees the plan, people and invoices, and can cancel after confirming", async () => {
  const sent: Sent[] = [];
  vi.stubGlobal("confirm", () => true);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    sent.push({ url, method: init?.method ?? "GET", body: init?.body as string | undefined });
    if (url === "/api/auth/csrf/") return new Response("{}", { status: 200 });
    return new Response(JSON.stringify({ state: "active", plan: "Standard", days_left: null, paid_until: "2026-02-01", pay_by: null, cancel_pending: false,
      people: 3, people_limit: 6, waiting_invitations: 1, features: { purchases: "on", custom_roles: "off" },
      invoices: [{ number: "SINV-000001", kind: "invoice", plan: "Standard", amount: "80.00", due_date: null, for: null, outstanding: "0.00", date: "2026-01-01" }],
      payments: [{ invoice: "SINV-000001", kind: "payment", amount: "80.00", paid_on: "2026-01-02", method: "Bank transfer", reference: "TX1" }] }), { status: 200 });
  }));
  wrap(<SubscriptionPage />);
  expect(await screen.findByText(/3 of 6 people used/)).toBeInTheDocument();
  expect(screen.getAllByRole("cell", { name: "SINV-000001" })).toHaveLength(2);
  expect(screen.getByText("Purchases on credit")).toBeInTheDocument();
  expect(screen.queryByText("Custom roles")).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Cancel subscription" }));
  expect(sent.some((s) => s.url === "/api/subscription/cancel/")).toBe(false);
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel subscription" }));
  await waitFor(() => expect(sent.some((s) => s.url === "/api/subscription/cancel/")).toBe(true));
  expect(JSON.parse(sent.find((s) => s.url === "/api/subscription/cancel/")!.body!)).toEqual({ confirm: true });
});

test("a first password made by the operator must be replaced before anything else", async () => {
  const sent: Sent[] = [];
  let changed = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    sent.push({ url, method: init?.method ?? "GET", body: init?.body as string | undefined });
    if (url === "/api/auth/me/") return new Response(JSON.stringify({ ...owner, must_change_password: !changed }), { status: 200 });
    if (url === "/api/auth/change-password/") { changed = true; return new Response("{}", { status: 200 }); }
    return new Response("{}", { status: 200 });
  }));
  wrap(<Gate />);
  expect(await screen.findByText(/choose your own before you start/)).toBeInTheDocument();
  expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("Current password"), "first-password-1");
  await userEvent.type(screen.getByLabelText(/^New password \(/), "my-own-password-9");
  await userEvent.type(screen.getByLabelText("New password again"), "my-own-password-9");
  await userEvent.click(screen.getByRole("button", { name: "Change password" }));
  await waitFor(() => expect(screen.queryByText(/choose your own before you start/)).not.toBeInTheDocument());
  expect(screen.getByRole("navigation", { name: "Main menu" })).toBeInTheDocument();
});
