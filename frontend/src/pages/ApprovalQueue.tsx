import { WriteButton } from "../lib/gates";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Me, api, get } from "../api";

interface Doc { doc_type: string; id: number; number: string; doc_date: string; memo: string; summary?: string; created_by: string }

const LINKS: Record<string, (id: number) => string> = {
  INV: (id) => `/invoices/${id}`,
};

export default function ApprovalQueue({ me }: { me: Me }) {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const queue = useQuery({ queryKey: ["queue"], queryFn: () => get<Doc[]>("/api/approvals/queue/") });
  const decide = useMutation({
    mutationFn: ({ d, action, reason }: { d: Doc; action: string; reason?: string }) =>
      api("POST", `/api/approvals/${d.doc_type}/${d.id}/${action}/`, { reason }),
    onSuccess: () => { setError(null); qc.invalidateQueries(); },
    onError: (e: Error) => setError(e.message),
  });
  const isOwner = me.role === "owner";

  function reject(d: Doc) {
    const reason = window.prompt(`Reason for rejecting ${d.number}?`);
    if (reason && reason.trim()) decide.mutate({ d, action: "reject", reason });
  }

  return (
    <section>
      <h1>Approvals</h1>
      <p className="page-sub muted">Entries waiting for someone to approve them.</p>
      {!isOwner && <p>Only the Owner can approve or reject. You can see what is waiting.</p>}
      {error && <p role="alert" className="error">{error}</p>}
      {queue.data?.length === 0 && <p>Nothing is waiting for approval.</p>}
      {queue.data && queue.data.length > 0 && (
        <table>
          <thead><tr><th>Document</th><th>Date</th><th>What</th><th>Entered by</th><th>Note</th>{isOwner && <th />}</tr></thead>
          <tbody>
            {queue.data.map((d) => (
              <tr key={`${d.doc_type}${d.id}`}>
                <td>{LINKS[d.doc_type] ? <Link to={LINKS[d.doc_type](d.id)}>{d.number}</Link> : d.number}</td>
                <td>{d.doc_date}</td><td>{d.summary}</td><td>{d.created_by}</td><td>{d.memo}</td>
                {isOwner && (
                  <td>
                    <WriteButton disabled={decide.isPending} onClick={() => decide.mutate({ d, action: "approve" })}>Approve</WriteButton>{" "}
                    <WriteButton className="danger" disabled={decide.isPending} onClick={() => reject(d)}>Reject</WriteButton>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
