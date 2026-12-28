import { useQuery } from "@tanstack/react-query";
import { get } from "../api";

interface Grant { id: number; farm: string; starts_at: string; ends_at: string; ended_at: string | null; active: boolean }

/** Which farms have allowed support, and until when. Nothing about what is inside them. */
export default function Support() {
  const rows = useQuery({ queryKey: ["support"], queryFn: () => get<Grant[]>("/api/platform/support/") });
  return (
    <table>
      <thead><tr><th>Farm</th><th>From</th><th>Until</th><th>Status</th></tr></thead>
      <tbody>
        {(rows.data ?? []).map((g) => (
          <tr key={g.id}><td>{g.farm}</td><td>{g.starts_at.slice(0, 16).replace("T", " ")}</td><td>{g.ends_at.slice(0, 16).replace("T", " ")}</td>
            <td>{g.active ? "Open now" : g.ended_at ? "Ended" : "Expired or not yet open"}</td></tr>
        ))}
        {rows.data?.length === 0 && <tr><td colSpan={4}>No farm has allowed support access.</td></tr>}
      </tbody>
    </table>
  );
}
