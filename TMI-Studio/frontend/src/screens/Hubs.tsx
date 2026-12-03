/** Approval Center, Files & Deliverables, System Health, Studio / All-tools hubs and the Settings tab strip. */
import { useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, NavLink } from "react-router-dom";
import { api } from "../api/adapter";
import { orch, useOrchestrator } from "../api/orchestrator";
import * as A from "../api/v1";
import { ApprovalCard } from "../components/cards";
import { EmptyState, ErrorLine, NotAvailable, Screen, Segmented, Skeleton, StatusPill, Tabs, fmtAgo, fmtBytes, fmtUsd, fmtWhen, safeUrl } from "../components/common";
import { DataTable, DetailList, FilterSelect, type Col } from "../components/DataTable";
import { Meter } from "../components/charts";
import type { Approval } from "../api/types";
import type { OrchTask } from "../api/orchestrator";
import { DeliverableCard, DocumentCard, MediaFileCard, fileKind } from "../components/Deliverables";
import { documents } from "../api/documents";
import { BrandLockup } from "../components/Brand";
import { Icon } from "../components/Icon";
import { ROUTES } from "../routes";
import { useUi } from "../state/ui";
import { ApprovalCardView } from "./Features";
import { TaskApprovals } from "./TaskCenter";

/* ================= Approval Center ================= */
type PendingRow =
  | { type: "spend"; id: string; title: string; source: string; usd: number; inr?: number; risk: string; at?: string | number; a: Approval }
  | { type: "action"; id: string; title: string; source: string; usd: number; inr?: number; risk: string; at?: string | number; a: A.SourcedApproval }
  | { type: "task"; id: string; title: string; source: string; usd: number; inr?: number; risk: string; at?: string | number; a: OrchTask };

export function ApprovalCenter() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const o = useOrchestrator();
  const openTask = useUi((s) => s.openTask);
  const legacy = useQuery({ queryKey: ["approvals", "pending"], queryFn: () => api.approvals.list("pending"), refetchInterval: 4000 });
  const v1 = useQuery({ queryKey: ["v1", "approvals", "pending"], queryFn: () => A.approvals.all("pending"), refetchInterval: 8000 });
  const tasks = useQuery({ queryKey: ["orch", "tasks", "awaiting_approval"], queryFn: () => orch.tasks("awaiting_approval"), enabled: o.available, refetchInterval: 5000 });
  const decideV1 = useMutation({
    mutationFn: ({ a, ok }: { a: A.SourcedApproval; ok: boolean }) => (ok ? A.approvals.approve(a.source, a.id) : A.approvals.deny(a.source, a.id)),
    onSettled: () => void qc.invalidateQueries({ queryKey: ["v1", "approvals"] }),
  });
  const decideLegacy = useMutation({
    mutationFn: ({ id, d }: { id: string; d: "approve" | "deny" }) => api.approvals.decide(id, d),
    onSettled: () => void qc.invalidateQueries({ queryKey: ["approvals"] }),
  });
  const [type, setType] = useState("");
  const rows: PendingRow[] = [
    ...(legacy.data?.approvals ?? []).map((a): PendingRow => ({ type: "spend", id: a.id, a, title: `${a.provider ?? ""} ${a.operation ?? a.kind}`.trim(), source: a.provider ?? a.kind, usd: a.amount_usd ?? 0, inr: a.amount_inr, risk: "spend", at: a.created_at })),
    ...(v1.data?.items ?? []).map((a): PendingRow => ({ type: "action", id: `${a.source}:${a.id}`, a, title: a.card.title, source: a.source, usd: a.card.cost.estimate_usd, inr: a.card.cost.estimate_inr, risk: a.card.risk.level, at: a.card.expires_at })),
    ...(tasks.data ?? []).map((tk): PendingRow => ({ type: "task", id: tk.id, a: tk, title: tk.request, source: t("dash.n_team"), usd: (tk.approval?.spend ?? []).reduce((x, y) => x + (y.amount_usd || 0), 0), risk: tk.approval?.kind || "plan", at: tk.updated_at })),
  ].filter((r) => !type || r.type === type);
  const n = (legacy.data?.approvals.length ?? 0) + (v1.data?.items.length ?? 0) + (tasks.data?.length ?? 0);
  const loading = legacy.isPending || v1.isPending;
  const busy = decideV1.isPending || decideLegacy.isPending;
  const decide = (r: PendingRow, ok: boolean) => {
    if (r.type === "spend") decideLegacy.mutate({ id: r.a.id, d: ok ? "approve" : "deny" });
    else if (r.type === "action") decideV1.mutate({ a: r.a, ok });
  };
  const cols: Col<PendingRow>[] = [
    { key: "type", header: t("dash.type"), sort: (r) => r.type, cell: (r) => <span className="badge"><Icon name={r.type === "spend" ? "dollar" : r.type === "task" ? "agents" : "hand"} size={11} />{t(`dash.at_${r.type}`)}</span> },
    { key: "title", header: t("dash.request"), sort: (r) => r.title.toLowerCase(), cell: (r) => <span className="line-clamp-1 max-w-[420px] font-medium">{r.title}</span> },
    { key: "source", header: t("dash.source"), hide: "md", sort: (r) => r.source, cell: (r) => <span className="text-[var(--muted)]">{r.source}</span> },
    { key: "risk", header: t("approvals.risk"), hide: "lg", sort: (r) => r.risk, cell: (r) => <span className={`status-pill ${r.risk === "high" ? "tone-bad" : r.risk === "medium" ? "tone-warn" : ""}`}><span className="dot" />{r.risk.replace(/_/g, " ")}</span> },
    { key: "amount", header: t("dash.amount"), align: "right", sort: (r) => r.usd, cell: (r) => <span className="font-medium">{fmtUsd(r.usd, 2)}{r.inr !== undefined && <span className="block text-[11px] font-normal text-[var(--faint)]">₹{r.inr.toFixed(2)}</span>}</span> },
    { key: "act", header: <span className="sr-only">{t("dash.decision")}</span>, align: "right", cell: (r) => r.type === "task"
      ? <button type="button" className="btn btn-sm" onClick={() => openTask(r.a.id)}><Icon name="panel" size={12} />{t("dash.review")}</button>
      : <span className="inline-flex gap-1.5"><button type="button" className="btn-primary btn-sm" disabled={busy} aria-label={`${t("common.approve")}: ${r.title}`} onClick={() => decide(r, true)}>{t("common.approve")}</button>
        <button type="button" className="btn btn-sm" disabled={busy} aria-label={`${t("common.deny")}: ${r.title}`} onClick={() => decide(r, false)}>{t("common.deny")}</button></span> },
  ];
  return (
    <Screen wide title={t("ui.approvalCenter")} subtitle={t("ui.approvalSubtitle")}>
      <Tabs label={t("nav.approvals")} tabs={[{ to: "/approvals", label: t("ui.pending"), icon: "shield", badge: n }, { to: "/approvals/history", label: t("ui.history"), icon: "book" }, { to: "/approvals/actions", label: t("ui.allActions"), icon: "hand" }]} />
      {legacy.data && (
        <div className="panel mb-4 flex flex-wrap items-center gap-x-8 gap-y-3 p-4">
          <div><p className="kpi-label">{t("dash.pendingApprovals")}</p><p className="tnum text-[20px] font-semibold">{n}</p></div>
          <div><p className="kpi-label">{t("usage.spent")}</p><p className="tnum text-[20px] font-semibold">{fmtUsd(legacy.data.spent_usd, 2)}</p></div>
          <div><p className="kpi-label">{t("usage.remaining")}</p><p className="tnum text-[20px] font-semibold">{fmtUsd(legacy.data.remaining_usd, 2)}</p></div>
          <div className="min-w-[200px] flex-1"><Meter pct={legacy.data.budget_usd ? (100 * legacy.data.spent_usd) / legacy.data.budget_usd : 0} label={t("dash.budgetUsed")} />
            <p className="mt-1 text-[11px] text-[var(--muted)]">{t("approval.spent", { spent: fmtUsd(legacy.data.spent_usd, 2), budget: fmtUsd(legacy.data.budget_usd, 2) })}</p></div>
        </div>
      )}
      <DataTable label={t("ui.pending")} rows={rows} rowKey={(r) => r.id} columns={cols} loading={loading} error={legacy.error ?? decideV1.error ?? decideLegacy.error}
        search={(r) => `${r.title} ${r.source} ${r.type}`} pageSize={20}
        toolbar={<FilterSelect label={t("dash.type")} value={type} onChange={setType} options={[{ value: "", label: t("ui.f_all") }, ...["spend", "action", "task"].map((v) => ({ value: v, label: t(`dash.at_${v}`) }))]} />}
        empty={<EmptyState icon="shield" title={t("ui.allClear")} body={t("ui.allClearBody")} />}
        detailTitle={(r) => r.title}
        detail={(r) => r.type === "spend" ? <ApprovalCard approval={r.a} remainingUsd={legacy.data?.remaining_usd} onDecide={(d) => decideLegacy.mutateAsync({ id: r.a.id, d }).then(() => undefined)} />
          : r.type === "action" ? <ApprovalCardView a={r.a} busy={decideV1.isPending} onApprove={() => decideV1.mutate({ a: r.a, ok: true })} onDeny={() => decideV1.mutate({ a: r.a, ok: false })} />
          : <div className="space-y-3"><div className="flex items-center gap-2"><StatusPill status={String(r.a.status)} /><button type="button" className="btn btn-sm ml-auto" onClick={() => openTask(r.a.id)}><Icon name="panel" size={13} />{t("ui.timeline")}</button></div><TaskApprovals task={r.a} /></div>} />
      {v1.data && v1.data.failed.length > 0 && <p className="muted mt-2 text-xs">{t("approvals.unavailable", { list: v1.data.failed.join(", ") })}</p>}
    </Screen>
  );
}

/* ================= Files & deliverables ================= */
export function FilesScreen() {
  const { t } = useTranslation();
  const o = useOrchestrator();
  const [tab, setTab] = useState<"documents" | "deliverables" | "media" | "library">("documents");
  const docs = useQuery({ queryKey: ["documents"], queryFn: documents.list, enabled: tab === "documents", retry: false });
  const [kind, setKind] = useState("all");
  const dels = useQuery({ queryKey: ["orch", "deliverables"], queryFn: () => orch.deliverables(undefined, 200), enabled: o.available && tab === "deliverables" });
  const media = useQuery({ queryKey: ["media", "all"], queryFn: () => api.media.list(300), enabled: tab === "media" });
  const lib = useQuery({ queryKey: ["v1", "library", "files"], queryFn: () => A.library.list({ recursive: true }), enabled: tab === "library", retry: false });
  const mediaItems = (media.data ?? []).filter((m) => kind === "all" || m.kind === kind);
  return (
    <Screen wide title={t("nav.files")} subtitle={t("ui.filesSubtitle")}>
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Segmented label={t("nav.files")} value={tab} onChange={setTab} options={[
          { value: "documents", label: t("ui.documents") },
          { value: "deliverables", label: t("ui.deliverables"), disabled: o.missing, title: o.missing ? t("ui.orchMissing") : undefined },
          { value: "media", label: t("ui.media") }, { value: "library", label: t("nav.library") }]} />
        {tab === "media" && <Segmented label={t("ui.filter")} value={kind} onChange={setKind} options={["all", "image", "video", "audio"].map((k) => ({ value: k, label: t(`ui.k_${k}`) }))} />}
      </div>
      {tab === "documents" && (docs.isPending ? <Skeleton lines={4} /> : docs.isError ? <NotAvailable path="/api/documents/deliverables" />
        : docs.data.length === 0 ? <EmptyState icon="file" title={t("ui.noDocuments")} body={t("ui.noDocumentsBody")} />
        : <DataTable label={t("ui.documents")} rows={docs.data} rowKey={(d) => d.id} pageSize={20} initialSort={{ key: "created", dir: "desc" }}
            search={(d) => `${d.name} ${d.file} ${d.format}`} searchPlaceholder={t("dash.searchFiles")}
            columns={[
              { key: "name", header: t("common.name"), sort: (d) => d.name.toLowerCase(), cell: (d) => { const fk = fileKind(d.file, d.format); return <span className="flex items-center gap-2.5"><span className="grid h-7 w-7 shrink-0 place-items-center rounded-md text-white" style={{ background: fk.color }}><Icon name={fk.icon} size={13} /></span><span className="min-w-0"><span className="block truncate font-medium">{d.name}</span><span className="block truncate text-[11px] text-[var(--faint)]">{d.file}</span></span></span>; } },
              { key: "format", header: t("dash.format"), sort: (d) => d.format, cell: (d) => <span className="badge uppercase">{d.format}</span> },
              { key: "ver", header: t("dash.version"), align: "right", hide: "md", sort: (d) => d.version, cell: (d) => `v${d.version}` },
              { key: "size", header: t("dash.size"), align: "right", hide: "sm", sort: (d) => d.size ?? 0, cell: (d) => fmtBytes(d.size) || "–" },
              { key: "valid", header: t("common.status"), hide: "md", sort: (d) => (d.validation?.ok === undefined ? 1 : d.validation.ok ? 2 : 0), cell: (d) => d.validation?.ok === undefined ? "–" : <StatusPill status={d.validation.ok ? "passed" : "failed"} /> },
              { key: "created", header: t("dash.created"), align: "right", sort: (d) => d.created_at ?? "", cell: (d) => <span className="whitespace-nowrap text-[var(--muted)]">{fmtAgo(d.created_at)}</span> },
              { key: "dl", header: <span className="sr-only">{t("ui.download")}</span>, align: "right", cell: (d) => <a className="btn btn-sm" href={safeUrl(d.download_url) ?? documents.downloadUrl(d.id)} download={d.file} aria-label={`${t("ui.download")}: ${d.name}`}><Icon name="download" size={12} /></a> },
            ]}
            detailTitle={(d) => d.name} detail={(d) => <div className="space-y-4"><DocumentCard rec={d} /><DetailList items={[[t("dash.format"), d.format], [t("dash.version"), `v${d.version}`], [t("dash.size"), fmtBytes(d.size) || "–"], [t("dash.created"), fmtWhen(d.created_at)], [t("dash.path"), <code key="p" className="break-all text-[12px]">{d.relative_path ?? d.file}</code>]]} /></div>} />)}
      {tab === "deliverables" && (o.missing ? <NotAvailable path="/api/v1/orchestrator/deliverables" description={t("ui.orchMissing")} />
        : dels.isPending ? <Skeleton lines={4} /> : dels.isError ? <ErrorLine error={dels.error} />
        : dels.data.length === 0 ? <EmptyState icon="folder" title={t("ui.noDeliverables")} body={t("ui.noDeliverablesBody")} />
        : <DataTable label={t("ui.deliverables")} rows={dels.data.map((d, i) => ({ ...d, _k: `${d.task_id}:${i}` }))} rowKey={(d) => d._k} pageSize={20} initialSort={{ key: "created", dir: "desc" }}
            search={(d) => `${d.title} ${d.path ?? ""} ${d.task_id}`} searchPlaceholder={t("dash.searchFiles")}
            columns={[
              { key: "title", header: t("common.name"), sort: (d) => d.title.toLowerCase(), cell: (d) => { const fk = fileKind(d.path ?? d.title, d.kind); return <span className="flex items-center gap-2.5"><span className="grid h-7 w-7 shrink-0 place-items-center rounded-md text-white" style={{ background: fk.color }}><Icon name={fk.icon} size={13} /></span><span className="line-clamp-1 font-medium">{d.title}</span></span>; } },
              { key: "kind", header: t("dash.type"), sort: (d) => d.kind, cell: (d) => <span className="badge">{d.kind}</span> },
              { key: "task", header: t("dash.task"), hide: "md", sort: (d) => d.task_id, cell: (d) => <code className="text-[11px] text-[var(--muted)]">{d.task_id}</code> },
              { key: "created", header: t("dash.created"), align: "right", sort: (d) => d.created_at ?? 0, cell: (d) => <span className="text-[var(--muted)]">{fmtAgo(d.created_at)}</span> },
            ]}
            detailTitle={(d) => d.title} detail={(d) => <DeliverableCard d={d} />} />)}
      {tab === "media" && (media.isPending ? <Skeleton lines={4} /> : media.isError ? <ErrorLine error={media.error} />
        : mediaItems.length === 0 ? <EmptyState icon="image" title={t("ui.noMedia")} />
        : <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">{mediaItems.map((m) => <MediaFileCard key={m.path} name={m.name} url={m.url} kind={m.kind} size={m.size} />)}</div>)}
      {tab === "library" && (lib.isPending ? <Skeleton lines={4} /> : lib.isError ? <NotAvailable path="/api/v1/library" />
        : (() => {
          const items = A.asList<A.LibItem>(lib.data, "items");
          return items.length === 0 ? <EmptyState icon="book" title={t("ui.noLibrary")} action={<Link className="btn" to="/library">{t("ui.openLibrary")}</Link>} />
            : <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">{items.map((it) => <MediaFileCard key={it.id} name={it.name} url={A.library.contentUrl(it.id)} kind={(it.mime ?? "").split("/")[0] ?? ""} size={it.size} />)}</div>;
        })())}
    </Screen>
  );
}

/* ================= System health ================= */
function Tile({ icon, title, ok, value, detail }: { icon: string; title: string; ok: boolean | null; value: string; detail?: ReactNode }) {
  return (
    <div className="card flex items-start gap-3">
      <span className={`grid h-10 w-10 shrink-0 place-items-center rounded-lg ${ok === null ? "bg-glass muted" : ok ? "bg-glass tone-ok" : "bg-glass tone-bad"}`}><Icon name={icon} /></span>
      <div className="min-w-0 flex-1">
        <p className="muted text-xs">{title}</p>
        <p className="font-semibold">{value}</p>
        {detail && <div className="muted mt-0.5 text-xs">{detail}</div>}
      </div>
    </div>
  );
}

export function HealthScreen() {
  const { t } = useTranslation();
  const health = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 10000, retry: false });
  const ollama = useQuery({ queryKey: ["ollama"], queryFn: () => api.system.ollama(), retry: false });
  const diag = useQuery({ queryKey: ["diagnostics"], queryFn: api.diagnostics.get, retry: false });
  const voice = useQuery({ queryKey: ["voiceMode"], queryFn: () => api.system.voiceMode(), retry: false });
  const desk = useQuery({ queryKey: ["desktop"], queryFn: api.desktop.get, retry: false });
  const jobs = useQuery({ queryKey: ["jobs"], queryFn: () => api.jobs.list(60), refetchInterval: 5000, retry: false });
  const o = useOrchestrator();
  const b = useQuery({ queryKey: ["budgets"], queryFn: api.budgets.get, retry: false });
  const running = (jobs.data ?? []).filter((j) => ["queued", "running"].includes(j.status)).length;
  const failed = (jobs.data ?? []).filter((j) => ["error", "failed"].includes(j.status)).length;
  const oll = ollama.data as { available?: boolean; models?: unknown[]; model?: string } | undefined;
  const v = voice.data as { stt?: { available?: boolean }; available?: boolean; ready?: boolean } | undefined;
  const app = b.data?.application;
  return (
    <Screen wide title={t("nav.health")} subtitle={t("ui.healthSubtitle")} actions={<button type="button" className="btn" onClick={() => { void health.refetch(); void ollama.refetch(); void diag.refetch(); }}><Icon name="refresh" size={15} />{t("common.refresh")}</button>}>
      <SettingsTabs />
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Tile icon="pulse" title={t("ui.server")} ok={health.data ? !!health.data.ok : health.isError ? false : null} value={health.data ? t("ui.online") : health.isError ? t("ui.offline") : "…"} detail={health.data && `${t("settings.mode")}: ${health.data.mode}`} />
        <Tile icon="brain" title={t("ui.localAi")} ok={oll ? !!oll.available : ollama.isError ? false : null} value={oll ? (oll.available ? t("ui.online") : t("ui.notRunning")) : "…"} detail={oll?.model ? String(oll.model) : undefined} />
        <Tile icon="agents" title={t("ui.orchestrator")} ok={o.available ? true : o.missing ? false : null} value={o.available ? t("ui.agentsCount", { n: o.agents.length }) : o.missing ? t("ui.notInstalled") : "…"} />
        <Tile icon="tasks" title={t("nav.jobs")} ok={jobs.data ? failed === 0 : null} value={t("ui.jobsSummary", { running, failed })} detail={<Link to="/jobs" className="underline">{t("ui.viewAll")}</Link>} />
        <Tile icon="mic" title={t("nav.voice")} ok={v ? !!(v.available ?? v.ready ?? v.stt?.available) : voice.isError ? false : null} value={v ? ((v.available ?? v.ready ?? v.stt?.available) ? t("ui.ready") : t("ui.notReady")) : "…"} />
        <Tile icon="monitor" title={t("ui.screenControl")} ok={desk.data ? desk.data.available : null} value={desk.data ? (desk.data.allow ? t("ui.allowed") : t("ui.off")) : desk.isError ? t("ui.unavailable") : "…"} />
        <Tile icon="dollar" title={t("ui.spend")} ok={app ? (app.remaining_usd === null || app.remaining_usd > 0) : null} value={app ? fmtUsd(app.spent_usd, 2) : "…"} detail={app && app.limit_usd !== null ? `${t("usage.limit")}: ${fmtUsd(app.limit_usd, 2)}` : undefined} />
      </div>
      {diag.data && (
        <div className="mt-5 grid gap-4 lg:grid-cols-2">
          <div className="card overflow-x-auto"><h2 className="mb-2 font-semibold">{t("ui.providers")}</h2>
            <table className="table-tm"><tbody>{diag.data.providers.map((p, i) => (
              <tr key={String(p.id ?? p.name ?? i)}><td>{String(p.name ?? p.id)}</td><td><StatusPill status={p.last_error ? "error" : p.enabled === false ? "cancelled" : "done"} /></td><td className="muted text-xs">{p.last_error ? String(p.last_error).slice(0, 80) : p.last_ok ? fmtAgo(p.last_ok) : ""}</td></tr>
            ))}</tbody></table></div>
          <div className="card overflow-x-auto"><h2 className="mb-2 font-semibold">{t("ui.ports")}</h2>
            <table className="table-tm"><tbody>{diag.data.ports.map((p) => (
              <tr key={p.port}><td className="font-mono">{p.port}</td><td>{p.service}</td><td><StatusPill status={p.in_use ? "running" : "cancelled"} /></td><td className="muted text-xs">{p.note}</td></tr>
            ))}</tbody></table></div>
        </div>
      )}
      <ErrorLine error={diag.error} />
      <p className="mt-4 text-sm"><Link className="underline" to="/diagnostics">{t("ui.fullDiagnostics")}</Link></p>
    </Screen>
  );
}

/* ================= Settings tab strip ================= */
export function SettingsTabs() {
  const { t } = useTranslation();
  return <Tabs label={t("nav.settings")} tabs={[
    { to: "/settings", label: t("ui.general"), icon: "settings" }, { to: "/usage", label: t("ui.budgetsVoice"), icon: "dollar" },
    { to: "/connectors", label: t("nav.connectors"), icon: "plug" }, { to: "/health", label: t("nav.health"), icon: "pulse" },
    { to: "/diagnostics", label: t("nav.diagnostics"), icon: "info" }, { to: "/updates", label: t("nav.updates"), icon: "download2" }]} />;
}
export function WithSettingsTabs({ children }: { children: ReactNode }) {
  return <div><div className="mx-auto max-w-5xl px-4 pt-4 md:px-6 md:pt-6"><SettingsTabs /></div><div className="-mt-6">{children}</div></div>;
}

/* ================= Studio + all tools ================= */
function HubCard({ to, icon, title, body, external = false }: { to: string; icon: string; title: string; body: string; external?: boolean }) {
  const inner = (<>
    <span className="grid h-10 w-10 shrink-0 place-items-center rounded-lg border border-line bg-[var(--panel-2)] text-[var(--text)]"><Icon name={icon} size={18} /></span>
    <span className="min-w-0"><span className="block font-semibold">{title}</span><span className="muted block text-sm">{body}</span></span>
    <Icon name={external ? "external" : "chevron"} className="muted ml-auto" />
  </>);
  return external ? <a href={to} className="card-hover flex items-center gap-3">{inner}</a> : <Link to={to} className="card-hover flex items-center gap-3">{inner}</Link>;
}

export function StudioHub() {
  const { t } = useTranslation();
  return (
    <Screen title={t("nav.studio")} subtitle={t("ui.studioSubtitle")}>
      <div className="grid gap-3 md:grid-cols-2">
        <HubCard to="/documentary" icon="film" title={t("ui.docStudio")} body={t("ui.docStudioBody")} />
        <HubCard to="/documentary" icon="slides" title={t("ui.timelineEditor")} body={t("ui.timelineBody")} />
        <HubCard to="/code" icon="code" title={t("ui.codeWorkspace")} body={t("ui.codeBody")} />
        <HubCard to="/coding" icon="agents" title={t("nav.coding")} body={t("ui.codingBody")} />
        <HubCard to="/pages" icon="file" title={t("nav.pages")} body={t("ui.pagesBody")} />
        <HubCard to="/files" icon="folder" title={t("nav.files")} body={t("ui.filesSubtitle")} />
        <HubCard to="/?legacy=1" icon="external" title={t("ui.classic")} body={t("ui.classicBody")} external />
      </div>
    </Screen>
  );
}

export function MoreHub() {
  const { t } = useTranslation();
  const groups: [string, string][] = [["work", t("ui.g_work")], ["knowledge", t("ui.g_knowledge")], ["create", t("ui.g_create")], ["system", t("ui.g_system")], ["more", t("ui.g_more")]];
  return (
    <Screen wide title={t("ui.allTools")}>
      <div className="space-y-6">
        {groups.map(([g, label]) => (
          <section key={g} aria-label={label}>
            <h2 className="muted mb-2 text-xs font-semibold uppercase tracking-wider">{label}</h2>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
              {ROUTES.filter((r) => r.group === g && r.path !== "/more").map((r) => (
                <NavLink key={r.path} to={r.path} className="card-hover flex items-center gap-2 !p-3 text-sm">
                  <Icon name={r.icon} className="text-[var(--muted)]" />{t(`nav.${r.key}`, { defaultValue: t(`dash.n_${r.key}`) })}
                </NavLink>
              ))}
            </div>
          </section>
        ))}
      </div>
    </Screen>
  );
}

/* ================= About ================= */
export function AboutCard() {
  const { t } = useTranslation();
  const u = useQuery({ queryKey: ["update"], queryFn: api.updates.check, retry: false, staleTime: 60000 });
  return (
    <div className="mx-auto max-w-5xl px-4 pb-6 md:px-6">
      <section className="card flex flex-wrap items-center gap-5" aria-labelledby="about-h">
        <BrandLockup width={150} />
        <div className="min-w-0 flex-1">
          <h2 id="about-h" className="font-semibold">{t("ui.about")}</h2>
          <p className="muted text-sm">{t("app.name")} · {t("app.tagline")}</p>
          <p className="muted mt-1 text-sm">{t("ui.version")}: {u.data?.current ?? "–"}{u.data?.available && u.data.latest ? ` · ${t("ui.updateAvailable", { v: u.data.latest })}` : ""}</p>
        </div>
        <Link to="/updates" className="btn"><Icon name="download2" size={15} />{t("nav.updates")}</Link>
      </section>
    </div>
  );
}
