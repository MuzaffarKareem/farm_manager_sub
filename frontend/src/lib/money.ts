import { currencyLabel } from "./brand";
// Display-only mirror of the server's line pricing (the server is the authority).
// Box rate x (Boxes + Trays/12 + Eggs/360), rounded half-up once, from integer eggs.
export const EGGS_PER_TRAY = 30;
export const EGGS_PER_BOX = 360;

export function toCents(text: string): number | null {
  const t = text.trim();
  if (!/^\d+(\.\d{1,2})?$/.test(t)) return null;
  const [w, f = ""] = t.split(".");
  return Number(w) * 100 + Number(f.padEnd(2, "0"));
}

export function fromCents(c: number): string {
  const sign = c < 0 ? "-" : "";
  const a = Math.abs(c);
  return `${sign}${Math.floor(a / 100)}.${String(a % 100).padStart(2, "0")}`;
}

const whole = (t: string) => (t.trim() === "" ? 0 : /^\d+$/.test(t.trim()) ? Number(t) : NaN);

export function eggLineCents(rate: string, boxes: string, trays: string, eggs: string): number | null {
  const r = toCents(rate);
  const parts = [whole(boxes), whole(trays), whole(eggs)];
  if (r === null || parts.some(Number.isNaN)) return null;
  const total = parts[0] * EGGS_PER_BOX + parts[1] * EGGS_PER_TRAY + parts[2];
  if (total === 0) return null;
  return Math.floor((2 * r * total + EGGS_PER_BOX) / (2 * EGGS_PER_BOX));
}

export function feedLineCents(rate: string, bags: string): number | null {
  const r = toCents(rate);
  const b = whole(bags);
  if (r === null || Number.isNaN(b) || b < 1) return null;
  return r * b;
}

export function money(text: string | number | null | undefined): string {
  if (text === null || text === undefined || text === "") return "";
  const label = currencyLabel();
  return (label ? `${label} ` : "") + plain(text);
}

function plain(text: string | number): string {
  const raw = typeof text === "number" ? text : Number(text);
  const n = raw === 0 ? 0 : raw; // never "-0.00"
  return n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

/** Purchase line: quantity (up to 2 decimals) x rate, rounded half-up once (FR-V3). */
export function purchaseLineCents(qty: string, rate: string): number | null {
  const q = qty.trim();
  const r = toCents(rate);
  if (!/^\d+(\.\d{1,2})?$/.test(q) || r === null) return null;
  const [w, f = ""] = q.split(".");
  const hundredths = Number(w) * 100 + Number(f.padEnd(2, "0"));
  if (hundredths === 0 || r === 0) return null;
  return Math.floor((2 * hundredths * r + 100) / 200);
}
