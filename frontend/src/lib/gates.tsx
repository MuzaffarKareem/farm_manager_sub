import { createContext, useContext, type ButtonHTMLAttributes, type ReactNode } from "react";
import type { Me } from "../api";
import { can, hasFeature } from "../api";

/** The signed-in person's context (design 7): permissions, plan features and read-only state.
 *  Comfort only: the server checks every action again. */
export const MeContext = createContext<Me | null>(null);

export const READ_ONLY_STATES = ["suspended", "cancelled"];
export const READ_ONLY_TEXT = "Read-only until the subscription is paid.";

/** Is the farm allowed to change data right now? Unknown context counts as writable. */
export function isWritable(me: Me | null): boolean {
  return !(me?.subscription?.state && READ_ONLY_STATES.includes(me.subscription.state));
}

export const useMe = () => useContext(MeContext);
export const useCan = (code: string | string[]) => { const me = useMe(); return me ? can(me, code) : true; };
export const useFeature = (key: string) => { const me = useMe(); return me ? hasFeature(me, key) : true; };
export const useWritable = () => isWritable(useMe());

/** One place that decides: show the child, hide it, or show it disabled with the reason.
 *  `write` means the action changes data, so a read-only farm gets it disabled. */
export function Gated({ can: code, feature, write, children }: {
  can?: string | string[]; feature?: string; write?: boolean; children: ReactNode;
}) {
  const me = useMe();
  if (me && code && !can(me, code)) return null;
  if (me && feature && !hasFeature(me, feature)) return null;
  if (write && !isWritable(me)) {
    return <span className="gated-off" title={READ_ONLY_TEXT} aria-disabled="true">{disable(children)}</span>;
  }
  return <>{children}</>;
}

function disable(node: ReactNode): ReactNode {
  return <fieldset className="gated-fieldset" disabled>{node}</fieldset>;
}

/** A button that changes data: disabled, with the reason, while the farm is read-only. */
export function WriteButton({ disabled, title, ...rest }: ButtonHTMLAttributes<HTMLButtonElement>) {
  const writable = useWritable();
  return <button {...rest} disabled={disabled || !writable} title={writable ? title : READ_ONLY_TEXT} />;
}
