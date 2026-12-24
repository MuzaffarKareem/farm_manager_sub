import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import { Shell } from "../App";
import type { Me } from "../api";
import { ChangePassword, JoinAnotherFarm } from "./Account";
import LoginPage from "./LoginPage";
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
