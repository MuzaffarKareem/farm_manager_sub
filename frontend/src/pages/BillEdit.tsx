import { useQuery } from "@tanstack/react-query";
import { useParams } from "react-router-dom";
import { Me, get } from "../api";
import BillForm, { BillDetailData } from "./BillForm";

export default function BillEdit({ me }: { me: Me }) {
  const { id } = useParams();
  const q = useQuery({ queryKey: ["bill", id], queryFn: () => get<BillDetailData>(`/api/purchases/bills/${id}/`), gcTime: 0 });
  if (q.error) return <p role="alert" className="error">{(q.error as Error).message}</p>;
  if (!q.data) return <p>Loading…</p>;
  if (q.data.status !== "pending") return <p role="alert" className="error">{q.data.number} is {q.data.status}; only a pending bill can be changed.</p>;
  return <BillForm me={me} edit={q.data} />;
}
