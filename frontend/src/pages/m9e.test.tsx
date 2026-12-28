import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import GoLive from "./GoLive";
import ImportLists from "./ImportLists";

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });
function wrap(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>);
}
type Sent = { url: string; method: string; body?: string };

test("the checklist shows each step from the farm's data and lets the Owner skip one", async () => {
  const sent: Sent[] = [];
  const items = [
    { key: "money", title: "Cash and bank accounts with their opening balances", done: false, skipped: false, detail: "No approved opening balance for: Farm Cash.", link: "/cash", can_skip: true },
    { key: "people", title: "Customers and vendors", done: false, skipped: false, detail: "No customers and no vendors yet.", link: "/customers", can_skip: true },
    { key: "balanced", title: "The trial balance says Balanced", done: true, skipped: false, detail: "Balanced.", link: "/reports/trial-balance", can_skip: false },
  ];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    sent.push({ url, method: init?.method ?? "GET", body: init?.body as string | undefined });
    return new Response(JSON.stringify({ items, ready: false, balanced: true }), { status: 200 });
  }));
  wrap(<GoLive />);
  expect(await screen.findByText("No approved opening balance for: Farm Cash.")).toBeInTheDocument();
  expect(screen.getByText("Finish these steps before you start daily work.")).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "Not needed on my farm" })).toHaveLength(2); // never for Balanced
  expect(screen.getByRole("link", { name: "Import from a spreadsheet" })).toHaveAttribute("href", "/import");
  await userEvent.click(screen.getAllByRole("button", { name: "Not needed on my farm" })[0]);
  await waitFor(() => expect(sent.some((s) => s.method === "POST")).toBe(true));
  expect(JSON.parse(sent.find((s) => s.method === "POST")!.body!)).toEqual({ key: "money", skipped: true });
});

test("import: check lists every problem, import is only offered when the file is fine", async () => {
  const sent: Sent[] = [];
  const bad = { kind: "customers", rows: 3, new: 1, skipped_existing: ["Ali"], ok: false, saved: false, problems: [{ row: 3, field: "name", message: "The name is empty" }] };
  const good = { ...bad, ok: true, problems: [] };
  let answer: unknown = bad;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    sent.push({ url, method: init?.method ?? "GET", body: init?.body as string | undefined });
    if (url.endsWith("/samples/")) return new Response(JSON.stringify({ customers: "name,phone\n" }), { status: 200 });
    return new Response(JSON.stringify(answer), { status: 200 });
  }));
  wrap(<ImportLists />);
  expect(await screen.findByText("name,phone")).toBeInTheDocument();
  const importBtn = screen.getByRole("button", { name: "Import" });
  expect(importBtn).toBeDisabled();
  await userEvent.upload(screen.getByLabelText("CSV file"), new File(["name\nAli\n,\n"], "c.csv", { type: "text/csv" }));
  await userEvent.click(await screen.findByRole("button", { name: "Check the file" }));
  expect(await screen.findByText("The name is empty")).toBeInTheDocument();
  expect(screen.getByText(/Nothing was imported/)).toBeInTheDocument();
  expect(screen.getByText(/left as they are: Ali/)).toBeInTheDocument();
  expect(importBtn).toBeDisabled();
  answer = good;
  await userEvent.click(screen.getByRole("button", { name: "Check the file" }));
  await waitFor(() => expect(importBtn).toBeEnabled());
  answer = { ...good, saved: true };
  await userEvent.click(importBtn);
  expect(await screen.findByText("Imported 1 row(s).")).toBeInTheDocument();
  const posts = sent.filter((s) => s.method === "POST");
  expect(posts.map((p) => p.url)).toEqual(["/api/onboarding/import/check/", "/api/onboarding/import/check/", "/api/onboarding/import/"]);
  expect(JSON.parse(posts[0].body!)).toEqual({ kind: "customers", csv: "name\nAli\n,\n" });
});

test("a file over 1 MB is refused before it is sent", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 200 })));
  wrap(<ImportLists />);
  await userEvent.upload(screen.getByLabelText("CSV file"), new File([new Uint8Array(1_000_001)], "big.csv", { type: "text/csv" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("larger than 1 MB");
});

import { Shell } from "../App";
import type { Me } from "../api";
import Branding from "./Branding";

test("announcements from the operator show as plain text lines on the farm's screens", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response("[]", { status: 200 })));
  const me: Me = { farm_username: "boss", role: "owner", farm: "Farm A", address: "", phone: "", permissions: [], announcements: [{ id: 1, text: "Maintenance <b>tonight</b>" }] };
  wrap(<Shell me={me} onSignedOut={() => {}} />);
  expect(await screen.findByText("Maintenance <b>tonight</b>")).toBeInTheDocument(); // escaped, not markup
  expect(document.querySelector("b")).toBeNull();
});

test("own domain: not offered on a plan without it, a request form on a plan with it", async () => {
  const sent: Sent[] = [];
  let allowed = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    sent.push({ url, method: init?.method ?? "GET", body: init?.body as string | undefined });
    if (url === "/api/onboarding/domain/") return new Response(JSON.stringify({ allowed, addresses: ["a.example.com"], request: null }), { status: 200 });
    return new Response(JSON.stringify({ name: "A", currency_label: "", palette: "green", tokens: { light: {}, dark: {} }, logo: null, farm_name: "A", display_name: "", palettes: [], logo_max_bytes: 1 }), { status: 200 });
  }));
  const owner: Me = { farm_username: "b", role: "owner", farm: "A", address: "", phone: "" };
  const first = wrap(<Branding me={owner} />);
  expect(await screen.findByText("An own domain is not part of your plan.")).toBeInTheDocument();
  first.unmount();
  allowed = true;
  wrap(<Branding me={owner} />);
  await userEvent.type(await screen.findByLabelText(/^Request an address/), "eggs.farm.com");
  await userEvent.click(screen.getByRole("button", { name: "Send request" }));
  await waitFor(() => expect(sent.some((s) => s.method === "POST")).toBe(true));
  expect(JSON.parse(sent.find((s) => s.method === "POST")!.body!)).toEqual({ host: "eggs.farm.com" });
});
