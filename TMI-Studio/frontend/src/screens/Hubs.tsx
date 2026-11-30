/** Approval Center, Files & Deliverables, System Health, Studio / All-tools hubs and the Settings tab strip. */
import { useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, NavLink } from "react-router-dom";
import { api } from "../api/adapter";
import { orch, useOrchestrator } from "../api/orchestrator";
import * as A from "../api/v1";
import { ApprovalCard } from "../components/cards";
import { EmptyState, ErrorLine, NotAvailable, Screen, Segmented, Skeleton, StatusPill, Tabs, fmtAgo, fmtUsd } from "../components/common";
import { DeliverableCard, DocumentCard, MediaFileCard } from "../components/Deliverables";
import { documents } from "../api/documents";
import { BrandLockup } from "../components/Brand";
import { Icon } from "../components/Icon";
import { ROUTES } from "../routes";
import { useUi } from "../state/ui";
import { ApprovalCardView } from "./Features";
import { TaskApprovals } from "./TaskCenter";

/* ================= Approval Center ================= */
function Section({ title, icon, count, children }: { title: string; icon: string; count?: number; children: ReactNode }) {
  return (
    <section className="mb-6" aria-label={title}>
      <h2 className="mb-2 flex items-center gap-2 font-semibold"><Icon name={icon} size={16} className="accent-text" />{title}{!!count && <span className="count !ml-1">{count}</span>}</h2>
      {children}
    </section>
  );
}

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
  const decideLegacy = async (id: string, d: "approve" | "deny") => { await api.approvals.decide(id, d); await qc.invalidateQueries({ queryKey: ["approvals"] }); };
  const nL = legacy.data?.approvals.length ?? 0;
  const nV = v1.data?.items.length ?? 0;
  const nT = tasks.data?.length ?? 0;
  const loading = legacy.isPending || v1.isPending;
  return (
    <Screen title={t("ui.approvalCenter")} subtitle={t("ui.approvalSubtitle")}>
      <Tabs label={t("nav.approvals")} tabs={[{ to: "/approvals", label: t("ui.pending"), icon: "shield", badge: nL + nV + nT }, { to: "/approvals/history", label: t("ui.history"), icon: "book" }, { to: "/approvals/actions", label: t("ui.allActions"), icon: "hand" }]} />
      {legacy.data && <p className="muted mb-4 text-sm">{t("approval.spent", { spent: fmtUsd(legacy.data.spent_usd, 2), budget: fmtUsd(legacy.data.budget_usd, 2) })}</p>}
      {loading && <Skeleton lines={3} />}
      {!loading && nL + nV + nT === 0 && <EmptyState icon="shield" title={t("ui.allClear")} body={t("ui.allClearBody")} />}
      {nT > 0 && (
        <Section title={t("ui.agentTasksWaiting")} icon="agents" count={nT}>
          <div className="space-y-3">
            {tasks.data!.map((tk) => (
              <div key={tk.id} className="card space-y-2">
                <div className="flex flex-wrap items-center gap-2"><p className="min-w-0 flex-1 truncate font-medium">{tk.request}</p><StatusPill status={String(tk.status)} />
                  <button type="button" className="btn btn-sm" onClick={() => openTask(tk.id)}><Icon name="panel" size={13} />{t("ui.timeline")}</button></div>
                <TaskApprovals task={tk} />
              </div>
            ))}
          </div>
        </Section>
      )}
      {nL > 0 && (
        <Section title={t("ui.paidSteps")} icon="dollar" count={nL}>
          {legacy.data!.approvals.map((a) => <ApprovalCard key={a.id} approval={a} remainingUsd={legacy.data?.remaining_usd} onDecide={(d) => decideLegacy(a.id, d)} />)}
        </Section>
      )}
      {nV > 0 && (
        <Section title={t("ui.actionsToConfirm")} icon="hand" count={nV}>
          <div className="space-y-3">{v1.data!.items.map((a) => <ApprovalCardView key={`${a.source}:${a.id}`} a={a} busy={decideV1.isPending} onApprove={() => decideV1.mutate({ a, ok: true })} onDeny={() => decideV1.mutate({ a, ok: false })} />)}</div>
        </Section>
      )}
      <ErrorLine error={legacy.error ?? decideV1.error} />
      {v1.data && v1.data.failed.length > 0 && <p className="muted text-xs">{t("approvals.unavailable", { list: v1.data.failed.join(", ") })}</p>}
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
        : <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{docs.data.map((d) => <DocumentCard key={d.id} rec={d} />)}</div>)}
      {tab === "deliverables" && (o.missing ? <NotAvailable path="/api/v1/orchestrator/deliverables" description={t("ui.orchMissing")} />
        : dels.isPending ? <Skeleton lines={4} /> : dels.isError ? <ErrorLine error={dels.error} />
        : dels.data.length === 0 ? <EmptyState icon="folder" title={t("ui.noDeliverables")} body={t("ui.noDeliverablesBody")} />
        : <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{dels.data.map((d, i) => <DeliverableCard key={`${d.task_id}:${i}`} d={d} />)}</div>)}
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
      <span className={`grid h-10 w-10 shrink-0 place-items-center rounded-xl ${ok === null ? "bg-glass muted" : ok ? "bg-glass tone-ok" : "bg-glass tone-bad"}`}><Icon name={icon} /></span>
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
    <span className="grid h-11 w-11 place-items-center rounded-xl text-ink" style={{ background: "linear-gradient(135deg,var(--accent),var(--accent-2))" }}><Icon name={icon} size={20} /></span>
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
                  <Icon name={r.icon} className="accent-text" />{t(`nav.${r.key}`)}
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
