import { expect, test } from "vitest";
import { eggLineCents, feedLineCents, fromCents, money, toCents } from "./money";

test("the SRS example: 1 Box + 6 Trays at 4000.00 is 6000.00", () => {
  expect(fromCents(eggLineCents("4000.00", "1", "6", "")!)).toBe("6000.00");
});
test("rounds half-up once, like the server", () => {
  expect(fromCents(eggLineCents("4000.00", "", "", "1")!)).toBe("11.11");
  expect(fromCents(eggLineCents("4217.50", "3", "7", "11")!)).toBe("15241.58");
  expect(fromCents(eggLineCents("0.01", "", "", "180")!)).toBe("0.01"); // exactly half a cent goes up
  expect(fromCents(eggLineCents("0.01", "", "", "179")!)).toBe("0.00");
});
test("empty or invalid quantities give no amount", () => {
  expect(eggLineCents("4000.00", "", "", "")).toBeNull();
  expect(eggLineCents("4000.00", "1.5", "", "")).toBeNull();
  expect(eggLineCents("abc", "1", "", "")).toBeNull();
});
test("feed is rate times whole bags", () => {
  expect(fromCents(feedLineCents("1850.00", "3")!)).toBe("5550.00");
  expect(feedLineCents("1850.00", "0")).toBeNull();
});
test("money text parsing is strict", () => {
  expect(toCents("12.5")).toBe(1250);
  expect(toCents("12.345")).toBeNull();
  expect(toCents("-1")).toBeNull();
});

test("a zero is never shown as negative", () => {
  expect(money("-0.00")).toBe("0.00");
  expect(money(-0)).toBe("0.00");
});
