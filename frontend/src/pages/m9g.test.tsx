import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import LoginPage from "./LoginPage";
import { TwoStepCard } from "../lib/TwoStep";

afterEach(() => vi.restoreAllMocks());

test("sign-in asks for the code only after the password was right, then sends it", async () => {
  const logins: any[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.includes("/login/")) {
      const body = JSON.parse(String(init?.body));
      logins.push(body);
      return body.code
        ? new Response("{}", { status: 200 })
        : new Response(JSON.stringify({ detail: "Enter the code", code_required: true }), { status: 400 });
    }
    return new Response(JSON.stringify({ name: "Farm A", currency_label: "" }));
  }));
  const done = vi.fn();
  render(<LoginPage onSignedIn={done} />);
  await userEvent.type(screen.getByLabelText("Username"), "owner1");
  await userEvent.type(screen.getByLabelText("Password"), "correct-horse-1");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  const field = await screen.findByLabelText(/Code from your authenticator app/);
  expect(screen.queryByRole("alert")).toBeNull();
  await userEvent.type(field, "123456");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  await waitFor(() => expect(done).toHaveBeenCalled());
  expect(logins[1].code).toBe("123456");
});

test("set-up shows the key, then backup codes once", async () => {
  let enabled = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith("/two-step/setup/")) return new Response(JSON.stringify({ secret: "ABCDEFGHIJKLMNOP", uri: "otpauth://totp/x" }));
    if (url.endsWith("/two-step/confirm/")) { enabled = true; return new Response(JSON.stringify({ backup_codes: ["aaaa-bbbb", "cccc-dddd"] })); }
    if (url.endsWith("/two-step/")) return new Response(JSON.stringify({ enabled, backup_codes_left: 2 }));
    return new Response("{}", { status: init ? 200 : 200 });
  }));
  render(<QueryClientProvider client={new QueryClient()}><TwoStepCard base="/api/auth" /></QueryClientProvider>);
  await userEvent.click(await screen.findByRole("button", { name: "Set up" }));
  expect(await screen.findByLabelText("Setup key")).toHaveTextContent("ABCDEFGHIJKLMNOP");
  await userEvent.type(screen.getByLabelText("Six-digit code"), "123456");
  await userEvent.click(screen.getByRole("button", { name: "Turn on" }));
  expect(await screen.findByText("aaaa-bbbb")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "I have saved them" }));
  expect(await screen.findByText(/Backup codes left: 2/)).toBeInTheDocument();
  expect(screen.queryByText("aaaa-bbbb")).toBeNull();
});

test("when the plan requires it there is no way to turn it off", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ enabled: true, backup_codes_left: 8 }))));
  render(<QueryClientProvider client={new QueryClient()}><TwoStepCard base="/api/auth" required /></QueryClientProvider>);
  expect(await screen.findByText(/Backup codes left: 8/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Turn off" })).toBeNull();
});
