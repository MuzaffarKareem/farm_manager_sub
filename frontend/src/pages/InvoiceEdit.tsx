import { useQuery } from "@tanstack/react-query";
import { useParams } from "react-router-dom";
import { Me, get } from "../api";
import InvoiceForm, { InvoiceDetailData } from "./InvoiceForm";

export default function InvoiceEdit({ me }: { me: Me }) {
  const { id } = useParams();
  const q = useQuery({ queryKey: ["invoice", id], queryFn: () => get<InvoiceDetailData>(`/api/sales/invoices/${id}/`), gcTime: 0 });
  if (q.error) return <p role="alert" className="error">{(q.error as Error).message}</p>;
  if (!q.data) return <p>Loading…</p>;
  if (q.data.status !== "pending") return <p role="alert" className="error">{q.data.number} is {q.data.status}; only a pending invoice can be changed.</p>;
  return <InvoiceForm me={me} edit={q.data} />;
}
