import { useEffect, useRef, type ReactNode } from "react";
import type { Me } from "../api";

/** State badge with words, never colour alone (design 4.4). */
const BADGE: Record<string, { text: string; cls: string }> = {
  trial: { text: "Trial", cls: "progress" },
  active: { text: "Active", cls: "built" },
  past_due: { text: "Payment overdue", cls: "progress strong" },
  suspended: { text: "Read-only", cls: "error" },
  cancelled: { text: "Cancelled", cls: "planned" },
};
export function SubscriptionBadge({ state, daysLeft }: { state: string | null; daysLeft?: number | null }) {
  const b = state ? BADGE[state] : null;
  if (!b) return <span className="badge planned">No subscription</span>;
  const extra = state === "trial" && daysLeft != null ? `, ${daysLeft} day${daysLeft === 1 ? "" : "s"} left` : "";
  return <span className={`badge ${b.cls}`}>{b.text}{extra}</span>;
}

/** "4 of 5 people" bar used on People and Subscription. */
export function SeatMeter({ used, limit }: { used: number; limit: number }) {
  const pct = limit > 0 ? Math.min(100, Math.round((used / limit) * 100)) : 0;
  return (
    <div className="seat-meter">
      <span>{used} of {limit} people used{used >= limit ? " (limit reached)" : ""}</span>
      <progress value={pct} max={100} aria-label="People used" />
    </div>
  );
}

/** Sentence, optional primary action (design 14.2). */
export function EmptyState({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return <div className="empty"><p>{children}</p>{action}</div>;
}

/** Names the thing and the effect; the action is the button label; a reason when the rules need one. */
export function ConfirmDialog({ title, effect, action, needReason, onConfirm, onCancel }: {
  title: string; effect: string; action: string; needReason?: boolean;
  onConfirm: (reason: string) => void; onCancel: () => void;
}) {
  const reason = useRef<HTMLTextAreaElement>(null);
  const first = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    (reason.current ?? first.current)?.focus();
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") onCancel(); };
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("keydown", esc); opener?.focus?.(); };
  }, [onCancel]);
  return (
    <div className="dialog-back">
      <div className="dialog card" role="dialog" aria-modal="true" aria-labelledby="dlg-title">
        <h2 id="dlg-title">{title}</h2>
        <p>{effect}</p>
        {needReason && <label>Reason<textarea ref={reason} rows={2} /></label>}
        <p>
          <button ref={first} className="danger" onClick={() => {
            const r = reason.current?.value.trim() ?? "";
            if (needReason && !r) { reason.current?.focus(); return; }
            onConfirm(r);
          }}>{action}</button>{" "}
          <button className="secondary" onClick={onCancel}>Keep as it is</button>
        </p>
      </div>
    </div>
  );
}

/** The one banner that matters, shown to the right audience only (design 14.1). */
export interface BannerInfo { key: string; text: string; warn: boolean; dismissible: boolean }
export function pickBanner(me: Me, today = new Date().toISOString().slice(0, 10)): BannerInfo | null {
  const sub = me.subscription;
  const owner = me.role === "owner";
  if (sub?.state && ["suspended", "cancelled"].includes(sub.state)) {
    return { key: "readonly", text: sub.banner ?? "This farm is read-only until the subscription is paid. You can view, print and export.", warn: true, dismissible: false };
  }
  if (sub?.banner && owner) {
    const past = sub.state === "past_due";
    return { key: `${sub.state}-${today}`, text: sub.banner, warn: past, dismissible: !past };
  }
  return null;
}

export function dismissedToday(key: string): boolean {
  try { return localStorage.getItem(`banner:${key}`) === "1"; } catch { return false; }
}
export function dismiss(key: string) {
  try { localStorage.setItem(`banner:${key}`, "1"); } catch { /* storage may be off */ }
}
