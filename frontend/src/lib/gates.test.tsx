import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import type { Me } from "../api";
import { Gated, MeContext, WriteButton, isWritable } from "./gates";
import { ConfirmDialog, SeatMeter, SubscriptionBadge, pickBanner } from "./parts";

const base: Me = { farm_username: "o", role: "owner", farm: "F", address: "", phone: "", permissions: ["sales.create"], features: { purchases: false } };
const withMe = (me: Me, ui: React.ReactNode) => render(<MeContext.Provider value={me}>{ui}</MeContext.Provider>);

test("Gated hides without permission or plan feature and disables when read-only", () => {
  withMe(base, <><Gated can="sales.create"><button>save</button></Gated><Gated can="sales.void"><button>void</button></Gated><Gated feature="purchases"><button>bill</button></Gated></>);
  expect(screen.getByText("save")).toBeEnabled();
  expect(screen.queryByText("void")).toBeNull();
  expect(screen.queryByText("bill")).toBeNull();
});

test("read-only farm disables writes with the reason, writable keeps them", () => {
  const ro = { ...base, subscription: { state: "suspended", banner: null } };
  expect(isWritable(ro)).toBe(false);
  expect(isWritable({ ...base, subscription: { state: "active", banner: null } })).toBe(true);
  withMe(ro, <><WriteButton>approve</WriteButton><Gated write><button>add</button></Gated></>);
  expect(screen.getByText("approve")).toBeDisabled();
  expect(screen.getByText("approve")).toHaveAttribute("title", expect.stringContaining("Read-only"));
  expect(screen.getByText("add")).toBeDisabled();
});

test("outside a provider everything is writable", () => {
  render(<WriteButton>go</WriteButton>);
  expect(screen.getByText("go")).toBeEnabled();
});

test("banner priority and audience", () => {
  const sub = (state: string, banner: string | null) => ({ ...base, subscription: { state, banner } });
  expect(pickBanner(sub("suspended", "Pay up"))?.dismissible).toBe(false);
  expect(pickBanner(sub("past_due", "Overdue"))?.warn).toBe(true);
  expect(pickBanner(sub("trial", "3 days left"))?.dismissible).toBe(true);
  expect(pickBanner({ ...sub("trial", "3 days left"), role: "admin" })).toBeNull();
  expect(pickBanner(base)).toBeNull();
});

test("badge and seat meter say it in words", () => {
  render(<><SubscriptionBadge state="trial" daysLeft={3} /><SubscriptionBadge state="suspended" /><SeatMeter used={5} limit={5} /></>);
  expect(screen.getByText("Trial, 3 days left")).toBeInTheDocument();
  expect(screen.getByText("Read-only")).toBeInTheDocument();
  expect(screen.getByText(/5 of 5 people used \(limit reached\)/)).toBeInTheDocument();
});

test("confirm dialog needs a reason when asked and closes on Escape", async () => {
  const ok = vi.fn(); const no = vi.fn();
  render(<ConfirmDialog title="Reverse payment?" effect="It undoes it." action="Reverse payment" needReason onConfirm={ok} onCancel={no} />);
  await userEvent.click(screen.getByRole("button", { name: "Reverse payment" }));
  expect(ok).not.toHaveBeenCalled();
  await userEvent.type(screen.getByLabelText("Reason"), "typo");
  await userEvent.click(screen.getByRole("button", { name: "Reverse payment" }));
  expect(ok).toHaveBeenCalledWith("typo");
  await userEvent.keyboard("{Escape}");
  expect(no).toHaveBeenCalled();
});
