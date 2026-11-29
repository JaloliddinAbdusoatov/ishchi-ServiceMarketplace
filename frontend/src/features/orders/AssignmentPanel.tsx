import { Badge } from "@/components/ui/badge";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { ordersApi } from "@/services/api";
import type { WorkerAssignment } from "@/types/api";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { extractApiErrorMessage, formatDateTime } from "@/lib/utils";

function AssignmentRows({ rows, owner = false, orderId }: { rows: WorkerAssignment[]; owner?: boolean; orderId?: string }) {
  const { t, i18n } = useTranslation();
  const client = useQueryClient();
  const [cancel, setCancel] = useState<WorkerAssignment | null>(null);
  const [reason, setReason] = useState("");
  const change = useMutation({
    mutationFn: ({ row, action }: { row: WorkerAssignment; action: "start" | "complete" | "cancel" }) =>
      ordersApi.assignmentTransition(row.order, row.id, action, action === "cancel" ? reason : ""),
    onSuccess: () => {
      setCancel(null); setReason(""); toast.success(t("assignments.saved"));
      for (const key of ["assignments", "order", "orders", "dashboard", "review-eligibility", "notifications", "conversations"]) {
        void client.invalidateQueries({ queryKey: [key] });
      }
    },
  });
  if (!rows.length) return <p>{t("assignments.empty")}</p>;
  return <div className="space-y-3">
    {change.isError && <p role="alert" className="text-destructive">{extractApiErrorMessage(change.error)}</p>}
    {rows.map(row => <section key={row.id} aria-label={row.worker_name} className="rounded-lg border p-4 space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div><p className="font-semibold">{row.worker_name}</p>
          {!orderId && (row.status === "CANCELLED" ? <p>{row.order_title}</p> : <Link className="underline" to={`/orders/${row.order}`}>{row.order_title}</Link>)}
        </div>
        <Badge variant={row.status === "COMPLETED" ? "success" : row.status === "CANCELLED" ? "secondary" : "default"}>
          {t(`assignments.states.${row.status}`)}
        </Badge>
      </div>
      {row.cancellation_reason && <p className="text-sm whitespace-pre-wrap">{row.cancellation_reason}</p>}
      {owner && <div className="flex flex-wrap gap-2">
        {row.status === "ASSIGNED" && <Button size="sm" disabled={change.isPending} onClick={() => change.mutate({row, action:"start"})}>{t("assignments.start")}</Button>}
        {row.status === "IN_PROGRESS" && <Button size="sm" disabled={change.isPending} onClick={() => change.mutate({row, action:"complete"})}>{t("assignments.complete")}</Button>}
        {["ASSIGNED", "IN_PROGRESS"].includes(row.status) && <Button size="sm" variant="destructive" disabled={change.isPending} onClick={() => {setCancel(row); setReason("");}}>{t("assignments.cancel")}</Button>}
      </div>}
      <details className="text-sm"><summary className="cursor-pointer py-2 font-medium text-primary">{t("assignments.history")}</summary>
        {row.legacy_import && <p>{t("assignments.legacy")}</p>}
        <ol className="space-y-2 mt-2 border-l-2 pl-4 text-muted-foreground">{row.history.map(event => <li key={event.id}>
          {t(`assignments.states.${event.to_status}`)} · {formatDateTime(event.created_at, i18n.language)}
          {event.reason && (!row.legacy_import || event.from_status) && <span> · {event.reason}</span>}
        </li>)}</ol>
      </details>
    </section>)}
    <Dialog open={!!cancel} onOpenChange={open => { if (!open && !change.isPending) setCancel(null); }}>
      <DialogContent><DialogHeader><DialogTitle>{t("assignments.cancelTitle")}</DialogTitle>
        <DialogDescription>{t("assignments.cancelDescription")}</DialogDescription></DialogHeader>
        <form className="space-y-3" onSubmit={event => {event.preventDefault(); if (cancel) change.mutate({row:cancel, action:"cancel"});}}>
          <Label htmlFor="assignment-cancel-reason">{t("assignments.reason")}</Label>
          <Textarea id="assignment-cancel-reason" required maxLength={500} value={reason} onChange={event => setReason(event.target.value)} />
          {change.isError && <p role="alert">{extractApiErrorMessage(change.error)}</p>}
          <div className="flex flex-wrap justify-end gap-2">
            <Button type="button" variant="outline" disabled={change.isPending} onClick={() => setCancel(null)}>{t("common.cancel")}</Button>
            <Button type="submit" variant="destructive" disabled={change.isPending || !reason.trim()}>{change.isPending ? t("common.loading") : t("common.confirm")}</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  </div>;
}

export function AssignmentPanel({ orderId, owner }: {orderId:string; owner:boolean}) {
  const { t } = useTranslation();
  const query = useQuery({ queryKey:["assignments", orderId], queryFn:() => ordersApi.assignments(orderId) });
  return <Card><CardHeader><CardTitle>{t("assignments.title")}</CardTitle></CardHeader><CardContent>
    {query.isPending ? <p role="status">{t("common.loading")}</p> : query.isError ?
      <div role="alert"><p>{extractApiErrorMessage(query.error)}</p><Button onClick={() => void query.refetch()}>{t("common.retry")}</Button></div> :
      <AssignmentRows rows={query.data} owner={owner} orderId={orderId} />}
  </CardContent></Card>;
}

export function MyAssignments() {
  const { t } = useTranslation();
  const [page, setPage] = useState(1);
  const query = useQuery({queryKey:["assignments", "mine", page], queryFn:() => ordersApi.myAssignments(page)});
  return <Card><CardHeader><CardTitle>{t("assignments.mine")}</CardTitle></CardHeader><CardContent className="space-y-3">
    {query.isPending ? <p role="status">{t("common.loading")}</p> : query.isError ?
      <div role="alert"><p>{extractApiErrorMessage(query.error)}</p><Button onClick={() => void query.refetch()}>{t("common.retry")}</Button></div> : <>
        <AssignmentRows rows={query.data.results} />
        <div className="flex gap-2"><Button variant="outline" disabled={page === 1} onClick={() => setPage(page - 1)}>{t("common.previous")}</Button>
          <Button variant="outline" disabled={!query.data.next} onClick={() => setPage(page + 1)}>{t("common.next")}</Button></div>
      </>}
  </CardContent></Card>;
}
