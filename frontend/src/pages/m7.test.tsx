import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import { Shell } from "../App";
import { Me, can, get } from "../api";
import Roles from "./Roles";
import Users from "./Users";

afterEach(() => vi.restoreAllMocks());
const owner: Me = { farm_username: "boss", role: "owner", farm: "Farm A", address: "", phone: "",
  permissions: ["users.view", "users.manage", "approvals.decide", "sales.view", "reports.view"] };
const admin: Me = { ...owner, role: "admin", farm_username: "adm", permissions: ["users.view", "sales.view"] };
const clerk: Me = { ...owner, role: "custom", role_name: "Data entry", farm_username: "clerk", permissions: ["sales.create", "payments.create"] };

const PEOPLE = [
  { id: 1, farm_username: "boss", display_name: "", role: "owner", role_name: "Owner", custom_role_id: null, is_active: true, partner_id: null, partner: null, is_you: true },
  { id: 2, farm_username: "sara", display_name: "Sara", role: "admin", role_name: "Admin", custom_role_id: null, is_active: true, partner_id: null, partner: null, is_you: false },
];
const ROLES = [{ id: 5, name: "Data entry", is_active: true, codes: ["sales.create"], people: 0 }];
const CATALOG = {
  modules: [{ label: "Sales invoices", view: "sales.view", create: "sales.create" }, { label: "Reports and day summary", view: "reports.view", create: null }],
  other: [{ code: "data.export", label: "Export this farm's data" }],
  owner_only: ["approvals.decide", "users.manage"],
};

function mock(sent: { url: string; method: string; body?: string }[] = []) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    sent.push({ url, method: init?.method ?? "GET", body: init?.body as string | undefined });
    const path = url.split("?")[0];
    const data = path === "/api/invitations/" ? [] : path === "/api/users/" ? PEOPLE : path === "/api/roles/" ? ROLES
      : path === "/api/roles/codes/" ? CATALOG : path === "/api/pickers/partners/" ? [{ id: 9, name: "Ali" }] : {};
    return new Response(JSON.stringify(data), { status: 200 });
  }));
  return sent;
}
function wrap(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>);
}

test("the menu follows the permission codes", () => {
  mock();
  const first = wrap(<Shell me={clerk} onSignedOut={() => {}} />);
  expect(screen.getByRole("link", { name: "New invoice" })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Invoices" })).toBeNull();
  expect(screen.queryByRole("link", { name: "People" })).toBeNull();
  first.unmount();
  wrap(<Shell me={owner} onSignedOut={() => {}} />);
  expect(screen.getByRole("link", { name: "People" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Roles" })).toBeInTheDocument();
});

test("can() reads the codes, and falls back to the role only when there are none", () => {
  expect(can(clerk, "sales.create")).toBe(true);
  expect(can(clerk, "sales.view")).toBe(false);
  expect(can({ ...owner, permissions: undefined }, "users.manage")).toBe(true);
  expect(can({ ...admin, permissions: undefined }, "users.manage")).toBe(false);
});

test("the Owner sees the buttons and forms, an Admin only the list", async () => {
  mock();
  const first = wrap(<Users me={owner} />);
  expect(await screen.findByRole("cell", { name: "sara" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Add person" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Transfer ownership" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Deactivate" })).toBeInTheDocument();
  first.unmount();
  wrap(<Users me={admin} />);
  expect(await screen.findByRole("cell", { name: "sara" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Add person" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Deactivate" })).toBeNull();
});

test("adding a person sends the username, password and role", async () => {
  const sent = mock();
  wrap(<Users me={owner} />);
  await screen.findByRole("cell", { name: "sara" });
  await userEvent.type(screen.getByLabelText("Username"), "zed1");
  await userEvent.type(screen.getByLabelText("First password"), "a-very-long-secret-7");
  await userEvent.click(screen.getByRole("button", { name: "Add person" }));
  await waitFor(() => expect(sent.some((s) => s.method === "POST" && s.url === "/api/users/")).toBe(true));
  const post = sent.find((s) => s.method === "POST" && s.url === "/api/users/")!;
  expect(JSON.parse(post.body!)).toMatchObject({ farm_username: "zed1", role: "admin" });
});

test("the role editor offers ticks per module and never an Owner-only permission", async () => {
  const sent = mock();
  wrap(<Roles me={owner} />);
  await userEvent.click(await screen.findByRole("button", { name: "New role" }));
  expect(screen.queryByLabelText(/approvals\.decide|users\.manage/)).toBeNull();
  await userEvent.type(screen.getByLabelText("Name"), "Clerk");
  await userEvent.click(screen.getByLabelText("Sales invoices: enter"));
  await userEvent.click(screen.getByRole("button", { name: "Save role" }));
  await waitFor(() => expect(sent.some((s) => s.method === "POST" && s.url === "/api/roles/")).toBe(true));
  expect(JSON.parse(sent.find((s) => s.method === "POST")!.body!)).toEqual({ name: "Clerk", codes: ["sales.create"] });
});

test("a create-only person gets the picker list when the full list is refused", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) =>
    url === "/api/masters/customers/" || url === "/api/partners/"
      ? new Response(JSON.stringify({ detail: "You do not have permission." }), { status: 403 })
      : new Response(JSON.stringify([{ id: 1, name: "Zed" }]), { status: 200 })));
  expect(await get<{ id: number; name: string }[]>("/api/masters/customers/")).toEqual([{ id: 1, name: "Zed" }]);
  expect(await get<{ rows: unknown[] }>("/api/partners/")).toEqual({ rows: [{ id: 1, name: "Zed" }], flagged: 0 });
});
