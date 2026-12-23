import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import LoginPage from "./LoginPage";

afterEach(() => vi.restoreAllMocks());

test("shows only the farm's own name from the server", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ name: "Farm A", currency_label: "" }))));
  render(<LoginPage onSignedIn={() => {}} />);
  expect(await screen.findByRole("heading", { name: "Farm A" })).toBeInTheDocument();
});

test("a wrong login shows the one generic message", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) =>
    url.includes("/login/") ? new Response("{}", { status: 400 })
      : new Response(JSON.stringify({ name: "Farm A", currency_label: "" }))));
  render(<LoginPage onSignedIn={() => {}} />);
  await userEvent.type(screen.getByLabelText("Username"), "x");
  await userEvent.type(screen.getByLabelText("Password"), "y");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Wrong username or password."));
});
