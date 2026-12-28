import { useQuery } from "@tanstack/react-query";
import { get } from "../api";

interface H {
  database: string; last_migration: string | null; last_migration_at: string | null; farms: number;
  farms_by_state: Record<string, number>; open_support_grants: number; server_errors_24h: number;
  server_errors_1h: number; last_backup: string | null; backup_note: string;
}

export default function Health() {
  const h = useQuery({ queryKey: ["health"], queryFn: () => get<H>("/api/platform/health/"), refetchInterval: 30000 });
  const d = h.data;
  if (!d) return <p>Loading…</p>;
  return (
    <div>
      <div className="tiles">
        <div className={`tile${d.database === "ok" ? "" : " bad"}`}><span>Database</span><strong>{d.database === "ok" ? "OK" : "Problem"}</strong></div>
        <div className="tile"><span>Farms</span><strong>{d.farms}</strong></div>
        <div className={`tile${d.server_errors_1h ? " bad" : ""}`}><span>Server errors, last hour</span><strong>{d.server_errors_1h}</strong></div>
        <div className="tile"><span>Server errors, 24 hours</span><strong>{d.server_errors_24h}</strong></div>
        <div className="tile"><span>Support access open</span><strong>{d.open_support_grants}</strong></div>
      </div>
      <div className="card">
        <p>Last database change: {d.last_migration ?? "none"} {d.last_migration_at?.slice(0, 16).replace("T", " ")}</p>
        <p>Farms by state: {Object.entries(d.farms_by_state).map(([k, n]) => `${k} ${n}`).join(", ") || "none"}</p>
        <p>Last backup: {d.last_backup ? `${d.last_backup.slice(0, 16).replace("T", " ")} (${d.backup_note})` : d.backup_note}</p>
      </div>
    </div>
  );
}
