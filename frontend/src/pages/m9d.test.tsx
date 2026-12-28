import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";
import type { Me } from "../api";
import { BrandLogo, applyBranding } from "../lib/brand";
import { money } from "../lib/money";
import Branding from "./Branding";
import LoginPage from "./LoginPage";

const tokens = {
  light: { accent: "#1d5fd1", on: "#ffffff", strong: "#1747a0", soft: "#eaf1fd" },
  dark: { accent: "#6ea8ff", on: "#04122b", strong: "#9cc2ff", soft: "#15223a" },
};
const owner: Me = { farm_username: "boss", role: "owner", farm: "Farm A", address: "", phone: "", permissions: ["settings.branding"] };

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); applyBranding({ currency_label: "", name: "", logo: null }); document.getElementById("brand-style")?.remove(); });

function wrap(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>);
}

test("amounts carry the farm's currency label, and none when it has none", () => {
  expect(money("1234.5")).toBe("1,234.50");
  applyBranding({ currency_label: "PKR" });
  expect(money("1234.5")).toBe("PKR 1,234.50");
  expect(money(null)).toBe("");
  applyBranding({ currency_label: "USD" });
  expect(money(-0)).toBe("USD 0.00");
});

test("the palette becomes CSS tokens for light and dark, and the logo shows when there is one", () => {
  applyBranding({ name: "A", tokens, logo: "/api/auth/logo/?v=1" });
  const css = document.getElementById("brand-style")!.textContent!;
  expect(css).toContain("--accent:#1d5fd1");
  expect(css).toContain('[data-theme="dark"]{--accent:#6ea8ff');
  const { container } = render(<BrandLogo />);
  expect(container.querySelector("img")?.getAttribute("src")).toBe("/api/auth/logo/?v=1");
  applyBranding({ name: "A", tokens, logo: null });
  expect(render(<BrandLogo />).container.querySelector("img")).toBeNull();
});

test("the sign-in page wears the farm's own name, logo and colours", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ name: "Alpha Fresh", currency_label: "PKR", palette: "blue", tokens, logo: "/api/auth/logo/?v=2" }), { status: 200 })));
  wrap(<LoginPage onSignedIn={() => {}} />);
  expect(await screen.findByRole("heading", { name: "Alpha Fresh" })).toBeInTheDocument();
  await waitFor(() => expect(document.querySelector("main img")?.getAttribute("src")).toBe("/api/auth/logo/?v=2"));
  expect(document.title).toBe("Sign in - Alpha Fresh");
  expect(document.getElementById("brand-style")!.textContent).toContain("#1d5fd1");
});

const page = {
  name: "Farm A", currency_label: "", palette: "green", tokens, logo: null, farm_name: "Farm A", display_name: "",
  logo_max_bytes: 204800,
  palettes: [{ key: "green", label: "Green", tokens }, { key: "blue", label: "Blue", tokens }],
};

test("the Owner saves a new name, colour scheme and currency label", async () => {
  const sent: { url: string; method: string; body?: string }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    sent.push({ url, method: init?.method ?? "GET", body: init?.body as string | undefined });
    if (url === "/api/onboarding/domain/") return new Response(JSON.stringify({ allowed: false, addresses: [], request: null }), { status: 200 });
    return new Response(JSON.stringify(page), { status: 200 });
  }));
  wrap(<Branding me={owner} />);
  const name = await screen.findByLabelText(/^Name to print/);
  await userEvent.type(name, "Alpha Fresh");
  await userEvent.type(screen.getByLabelText(/^Currency label/), "PKR");
  await userEvent.click(screen.getByRole("radio", { name: "Blue" }));
  await userEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent.some((s) => s.method === "PUT")).toBe(true));
  expect(JSON.parse(sent.find((s) => s.method === "PUT")!.body!)).toEqual({ display_name: "Alpha Fresh", currency_label: "PKR", palette: "blue" });
  expect(await screen.findByText(/Saved\./)).toBeInTheDocument();
});

test("a logo that is too big or not a picture is refused before it is sent", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(JSON.stringify(url === "/api/onboarding/domain/" ? { allowed: false, addresses: [], request: null } : page), { status: 200 })));
  wrap(<Branding me={owner} />);
  const input = await screen.findByLabelText("Choose a logo file");
  const big = new File([new Uint8Array(204801)], "big.png", { type: "image/png" });
  await userEvent.upload(input, big);
  expect(await screen.findByRole("alert")).toHaveTextContent("larger than 200 KB");
  const gif = new File([new Uint8Array(10)], "a.gif", { type: "image/gif" });
  await userEvent.upload(input, gif, { applyAccept: false });
  expect(await screen.findByRole("alert")).toHaveTextContent("PNG or JPEG");
});
