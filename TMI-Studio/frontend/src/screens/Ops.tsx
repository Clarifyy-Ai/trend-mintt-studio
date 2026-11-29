/** Approvals inbox, Jobs, Tasks. */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../api/adapter";
import { ApprovalCard } from "../components/cards";
import { Empty, ErrorLine, Loading, Screen, StatusPill, fmtInr, fmtUsd, fmtWhen } from "../components/common";

export function Approvals() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const pending = useQuery({ queryKey: ["approvals", "pending"], queryFn: () => api.approvals.list("pending"), refetchInterval: 3000 });
  const all = useQuery({ queryKey: ["approvals", "all"], queryFn: () => api.approvals.list("") });
  const refresh = () => qc.invalidateQueries({ queryKey: ["approvals"] });
  const decide = async (id: string, d: "approve" | "deny") => { await api.approvals.decide(id, d); await refresh(); };
  const denyAll = useMutation({
    mutationFn: async () => { for (const a of pending.data?.approvals ?? []) await api.approvals.decide(a.id, "deny"); },
    onSettled: refresh,
  });
  const list = pending.data?.approvals ?? [];
  return (
    <Screen title={t("approval.inboxTitle")} actions={list.length > 1 && <button type="button" className="btn-danger" onClick={() => denyAll.mutate()} disabled={denyAll.isPending}>{t("approval.denyAll")}</button>}>
      {pending.data && <p className="muted mb-3 text-sm">{t("approval.spent", { spent: fmtUsd(pending.data.spent_usd, 2), budget: fmtUsd(pending.data.budget_usd, 2) })}</p>}
      {pending.isLoading && <Loading />}
      <ErrorLine error={pending.error} />
      {pending.data && list.length === 0 && <Empty>{t("approval.inboxEmpty")}</Empty>}
      {list.map((a) => <ApprovalCard key={a.id} approval={a} remainingUsd={pending.data?.remaining_usd} onDecide={(d) => decide(a.id, d)} />)}
      <h2 className="mb-2 mt-6 font-semibold">{t("approval.history")}</h2>
      <div className="overflow-x-auto">
        <table className="table-tm">
          <thead><tr><th>{t("usage.provider")}</th><th>{t("approval.cost")}</th><th>{t("common.status")}</th><th>{t("tasks.request")}</th></tr></thead>
          <tbody>
            {(all.data?.approvals ?? []).filter((a) => a.status !== "pending").slice(0, 50).map((a) => (
              <tr key={a.id}><td>{a.provider ?? a.kind} · {a.operation ?? a.stage}</td><td>{fmtInr(a.amount_inr)} / {fmtUsd(a.amount_usd)}</td><td><StatusPill status={a.status} /></td><td className="muted">{a.note}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </Screen>
  );
}

export function Jobs() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const jobs = useQuery({ queryKey: ["jobs"], queryFn: () => api.jobs.list(60), refetchInterval: 1500 });
  const act = useMutation({ mutationFn: ({ id, a }: { id: string; a: "cancel" | "retry" }) => (a === "cancel" ? api.jobs.cancel(id) : api.jobs.retry(id)), onSettled: () => qc.invalidateQueries({ queryKey: ["jobs"] }) });
  return (
    <Screen title={t("jobs.title")}>
      {jobs.isLoading && <Loading />}
      <ErrorLine error={jobs.error ?? act.error} />
      {jobs.data?.length === 0 && <Empty>{t("jobs.empty")}</Empty>}
      <ul className="space-y-2">
        {jobs.data?.map((j) => {
          const pct = j.progress_total ? Math.round((100 * (j.progress_done ?? 0)) / j.progress_total) : j.status === "done" ? 100 : 0;
          const active = ["queued", "running"].includes(j.status);
          return (
            <li key={j.id} className="card">
              <div className="flex flex-wrap items-center gap-2">
                <b className="flex-1">{j.kind}</b>
                <span className="muted text-xs">{j.lane} · {fmtWhen(j.created_at)}</span>
                <StatusPill status={j.status} />
              </div>
              {j.progress_message && <p className="muted mt-1 text-sm">{j.progress_message}</p>}
              {j.error && <p className="mt-1 text-sm text-danger">{j.error}</p>}
              <div className="progress mt-2" role="progressbar" aria-label={t("jobs.progress")} aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}><div style={{ width: `${pct}%` }} /></div>
              <div className="mt-2 flex justify-end gap-2">
                {active && <button type="button" className="btn btn-sm" onClick={() => act.mutate({ id: j.id, a: "cancel" })}>{t("jobs.cancel")}</button>}
                {["error", "failed", "cancelled", "interrupted"].includes(j.status) && <button type="button" className="btn btn-sm" onClick={() => act.mutate({ id: j.id, a: "retry" })}>{t("jobs.retry")}</button>}
              </div>
            </li>
          );
        })}
      </ul>
    </Screen>
  );
}

export function Tasks() {
  const { t } = useTranslation();
  const tasks = useQuery({ queryKey: ["tasks"], queryFn: api.tasks.list, refetchInterval: 4000 });
  const [open, setOpen] = useState<string | null>(null);
  const detail = useQuery({ queryKey: ["task", open], queryFn: () => api.tasks.get(open!), enabled: !!open });
  const columns = Array.from(new Set((tasks.data ?? []).map((x) => x.status ?? "unknown")));
  return (
    <Screen title={t("tasks.title")}>
      {tasks.isLoading && <Loading />}
      <ErrorLine error={tasks.error} />
      {tasks.data?.length === 0 && <Empty>{t("tasks.empty")}</Empty>}
      <div className="grid gap-3 md:grid-cols-3">
        {columns.map((col) => (
          <section key={col} aria-label={col} className="space-y-2">
            <h2 className="muted text-xs font-semibold uppercase">{col}</h2>
            {(tasks.data ?? []).filter((x) => (x.status ?? "unknown") === col).map((x) => (
              <button type="button" key={x.id} className="card block w-full text-left" aria-expanded={open === x.id} onClick={() => setOpen(open === x.id ? null : x.id)}>
                <div className="text-sm font-semibold">{x.kind}</div>
                <div className="muted line-clamp-2 text-sm">{x.request}</div>
                <div className="muted mt-1 text-xs">{x.provider} · {fmtWhen(x.updated ?? x.created)}</div>
              </button>
            ))}
          </section>
        ))}
      </div>
      {open && (
        <div className="card mt-4" aria-live="polite">
          <h2 className="mb-2 font-semibold">{t("tasks.evidence")}</h2>
          {detail.isLoading ? <Loading /> : <pre className="max-h-96 overflow-auto whitespace-pre-wrap font-mono text-xs">{JSON.stringify(detail.data, null, 2)}</pre>}
        </div>
      )}
    </Screen>
  );
}
