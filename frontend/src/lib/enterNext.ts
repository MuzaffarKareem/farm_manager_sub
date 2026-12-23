import { KeyboardEvent } from "react";

/** Enter moves to the next field instead of submitting (fast entry). The Save button submits. */
export function enterMovesNext(e: KeyboardEvent<HTMLElement>) {
  if (e.key !== "Enter") return;
  const t = e.target as HTMLElement;
  if (!(t instanceof HTMLInputElement || t instanceof HTMLSelectElement)) return;
  e.preventDefault();
  const form = t.closest("form");
  if (!form) return;
  const fields = Array.from(form.querySelectorAll<HTMLElement>("input:not([type=hidden]), select, [data-save]"))
    .filter((el) => !(el as HTMLInputElement).disabled);
  const next = fields[fields.indexOf(t) + 1];
  next?.focus();
}
