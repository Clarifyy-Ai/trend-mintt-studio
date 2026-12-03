/** Active Tasks + Task timeline (plan graph, subtasks per agent, tool calls, approvals, deliverables, controls). */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { NavLink } from "react-router-dom";
import { api } from "../api/adapter";
import {
  isTaskLive, orch, streamTask, TERMINAL_TASK, useOrchestrator, type OrchAgent, type OrchEvent, type OrchTask, type Subtask, type TaskApproval,
} from "../api/orchestrator";
import { ApprovalCard, ConfirmCard, SecretCard } from "../components/cards";
import {
  Avatar, EmptyState, ErrorLine, Loading, Markdown, NotAvailable, Screen, Segmented, Skeleton, StatusPill, Tabs, fmtAgo, fmtUsd, fmtWhen,
} from "../components/common";
import { DataTable, type Col } from "../components/DataTable";
import { DeliverableCard } from "../components/Deliverables";
import { Icon } from "../components/Icon";
import { CONTROL_TOOL, useActivity, useUi } from "../state/ui";

/* ---------- shared live stream per task ---------- */
type Listener = (ev: OrchEvent) => void;
const hubs = new Map<string, { listeners: Set<Listener>; events: OrchEvent[]; close: (() => void) | null }>();

function feedActivity(taskId: string, ev: OrchEvent) {
  const act = useActivity.getState();
  if (ev.type === "tool.call" || ev.type === "tool.result") {
    const tool = String(ev.tool ?? "tool");
    const key = `task:${taskId}:${String(ev.subtask_id ?? "")}:${tool}:${ev.type === "tool.call" ? ev.seq : "r"}`;
    // A result closes the most recent open call for the same tool in the same subtask.
    if (ev.type === "tool.result") {
      const open = act.items.find((x) => x.source === "task" && x.sourceId === taskId && x.tool === tool && x.status === "running");
      const media = Array.isArray(ev.media) ? (ev.media as string[]) : [];
      if (open) { act.push({ ...open, status: String(ev.status ?? "done"), detail: String(ev.result ?? open.detail), media }); return; }
      act.push({ key, source: "task", sourceId: taskId, tool, status: String(ev.status ?? "done"), detail: String(ev.result ?? ""), media });
    } else {
      act.push({ key, source: "task", sourceId: taskId, tool, status: "running", detail: String(ev.args ?? ""), media: [] });
    }
  }
  if (ev.type === "done") act.setTaskLive(taskId, false);
}

export function useTaskLive(task: OrchTask | undefined) {
  const qc = useQueryClient();
  const [events, setEvents] = useState<OrchEvent[]>([]);
  const id = task?.id;
  const status = String(task?.status ?? "");
  const live = !!id && !TERMINAL_TASK.includes(status);
  useEffect(() => { if (id && !isTaskLive(status)) useActivity.getState().setTaskLive(id, false); }, [id, status]);
  // Finished / idle tasks: load the stored event log once (the SSE stream is only opened while live).
  useEffect(() => {
    if (!id || live) return;
    let off = false;
    void orch.events(id, 0).then((evs) => { if (!off) setEvents(evs); }).catch(() => undefined);
    return () => { off = true; };
  }, [id, live]);
  useEffect(() => {
    if (!id || !live) return;
    let hub = hubs.get(id);
    if (!hub) { hub = { listeners: new Set(), events: [], close: null }; hubs.set(id, hub); }
    let pending: ReturnType<typeof setTimeout> | null = null;
    const listener: Listener = (ev) => {
      setEvents(hub!.events.slice());
      if (!pending) pending = setTimeout(() => { pending = null; void qc.invalidateQueries({ queryKey: ["orch", "task", id] }); void qc.invalidateQueries({ queryKey: ["orch", "tasks"] }); }, 400);
      if (ev.type === "approval.requested") void qc.invalidateQueries({ queryKey: ["orch", "approvals", id] });
    };
    hub.listeners.add(listener);
    setEvents(hub.events.slice());
    if (!hub.close) {
      const h = hub;
      if (isTaskLive(status)) useActivity.getState().setTaskLive(id, true);
      const after = h.events.at(-1)?.seq ?? 0;
      h.close = streamTask(id, after, (ev) => {
        if (h.events.some((x) => x.seq === ev.seq)) return;
        h.events.push(ev);
        feedActivity(id, ev);
        h.listeners.forEach((fn) => fn(ev));
      }, () => { h.close = null; void qc.invalidateQueries({ queryKey: ["orch", "task", id] }); });
    }
    return () => {
      hub!.listeners.delete(listener);
      if (pending) clearTimeout(pending);
      if (hub!.listeners.size === 0) { hub!.close?.(); hub!.close = null; }
    };
  // Re-subscribe when the task leaves an idle state (e.g. after Resume / Approve).
  }, [id, live, status, qc]);
  return events;
}

export function useTask(id: string | null) {
  return useQuery({
    queryKey: ["orch", "task", id],
    queryFn: () => orch.task(id!),
    enabled: !!id,
    refetchInterval: (q) => (q.state.data && isTaskLive(String(q.state.data.status)) ? 4000 : false),
  });
}

/* ---------- plan graph ---------- */
function levels(subs: Subtask[]): Subtask[][] {
  const depth = new Map<string, number>();
  const byId = new Map(subs.map((s) => [s.id, s]));
  const d = (s: Subtask, seen: Set<string> = new Set()): number => {
    if (depth.has(s.id)) return depth.get(s.id)!;
    if (seen.has(s.id)) return 0;
    seen.add(s.id);
    const v = Math.max(-1, ...(s.depends_on ?? []).map((x) => (byId.get(x) ? d(byId.get(x)!, seen) : -1))) + 1;
    depth.set(s.id, v);
    return v;
  };
  subs.forEach((s) => d(s));
  const out: Subtask[][] = [];
  subs.forEach((s) => { const l = depth.get(s.id) ?? 0; (out[l] ??= []).push(s); });
  return out.filter(Boolean);
}

function SubtaskNode({ s, agent, compact }: { s: Subtask; agent?: OrchAgent; compact?: boolean }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(s.status === "running" || s.status === "awaiting_approval" || s.status === "failed");
  const name = agent?.name ?? s.agent_name ?? s.agent_id;
  return (
    <div className={`graph-node ${s.status === "running" ? "!border-[var(--run)]" : s.status === "awaiting_approval" ? "!border-[var(--warn)]" : s.status === "failed" ? "!border-[var(--danger)]" : ""}`}>
      <button type="button" className="flex w-full items-start gap-2 text-left" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Avatar name={name} emoji={agent?.avatar} color={agent?.color} size={28} live={s.status === "running"} />
        <span className="min-w-0 flex-1">
          <span className="block font-medium leading-snug">{s.title}</span>
          <span className="muted block text-xs">{name}{s.model ? ` · ${s.provider ?? ""}/${s.model}` : ""}{(s.attempts ?? 0) > 1 ? ` · ${t("ui.attempt", { n: s.attempts })}` : ""}</span>
        </span>
        <StatusPill status={String(s.status)} />
      </button>
      {open && (
        <div className="mt-2 space-y-2 border-t border-line pt-2">
          {(s.depends_on ?? []).length > 0 && <p className="muted text-xs">{t("ui.dependsOn")}: {s.depends_on.join(", ")}</p>}
          {!compact && s.inputs && <p className="muted whitespace-pre-wrap text-xs">{s.inputs}</p>}
          {(s.steps ?? []).length > 0 && (
            <ol className="space-y-1">
              {s.steps!.map((st, i) => (
                <li key={i}>
                  <details className="rounded-lg bg-glass px-2 py-1 text-xs">
                    <summary className="flex cursor-pointer list-none items-center gap-1.5">
                      <Icon name={CONTROL_TOOL.test(st.name) ? "monitor" : "wrench"} size={12} />
                      <code className="font-semibold">{st.name}</code><span className="muted truncate">{st.args?.slice(0, 60)}</span>
                      <span className="ml-auto"><StatusPill status={st.status} /></span>
                    </summary>
                    {st.args && <pre className="mt-1 whitespace-pre-wrap break-all font-mono">{st.args}</pre>}
                    {st.result && <p className="muted mt-1 whitespace-pre-wrap">{st.result}</p>}
                  </details>
                </li>
              ))}
            </ol>
          )}
          {s.output && <div className="max-h-64 overflow-y-auto text-sm"><Markdown text={s.output} /></div>}
          {s.error && <p role="alert" className="text-xs text-danger">{s.error}</p>}
          {(s.evidence ?? []).length > 0 && (
            <ul className="flex flex-wrap gap-1">{s.evidence!.map((ev) => <li key={ev.id} className={`chip ${ev.passed ? "tone-ok" : "tone-bad"}`} title={ev.detail}>{ev.passed ? "✓" : "✕"} {ev.id}</li>)}</ul>
          )}
          {s.usage && (s.usage.input_tokens + s.usage.output_tokens > 0) && <p className="muted text-[11px]">{t("ui.tokens", { n: s.usage.input_tokens + s.usage.output_tokens })} · {fmtUsd(s.usage.cost_usd)}</p>}
        </div>
      )}
    </div>
  );
}

export function PlanGraph({ task, agents, compact = false }: { task: OrchTask; agents: OrchAgent[]; compact?: boolean }) {
  const { t } = useTranslation();
  const subs = task.plan?.subtasks ?? [];
  const byAgent = useMemo(() => new Map(agents.map((a) => [a.id, a])), [agents]);
  const lv = useMemo(() => levels(subs), [subs]);
  if (!subs.length) return <div className="card"><Skeleton lines={2} /><p className="muted mt-2 text-sm">{t("ui.planning")}</p></div>;
  return (
    <ol className="space-y-2" aria-label={t("ui.plan")}>
      {lv.map((row, i) => (
        <li key={i}>
          <div className="muted mb-1 flex items-center gap-2 text-[11px] font-semibold uppercase tracking-wider">
            <span className="grid h-5 w-5 place-items-center rounded-full bg-glass">{i + 1}</span>{row.length > 1 ? t("ui.parallel", { n: row.length }) : t("ui.step")}
          </div>
          <div className={`grid gap-2 ${!compact && row.length > 1 ? "md:grid-cols-2" : ""}`}>
            {row.map((s) => <SubtaskNode key={s.id} s={s} agent={byAgent.get(s.agent_id)} compact={compact} />)}
          </div>
          {i < lv.length - 1 && <div className="ml-2.5 h-3 border-l-2 border-dashed border-line" aria-hidden="true" />}
        </li>
      ))}
    </ol>
  );
}

/* ---------- approvals ---------- */
export function TaskApprovals({ task }: { task: OrchTask }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const waiting = task.status === "awaiting_approval";
  const q = useQuery({ queryKey: ["orch", "approvals", task.id], queryFn: () => orch.approvals(task.id), enabled: waiting, refetchInterval: waiting ? 5000 : false });
  const after = () => { void qc.invalidateQueries({ queryKey: ["orch"] }); };
  const plan = useMutation({ mutationFn: (d: "approve" | "deny") => orch.approvePlan(task.id, d), onSuccess: after });
  if (!waiting) return null;
  const isPlan = task.approval?.kind === "plan" && task.approval.state === "pending";
  return (
    <section className="space-y-2" aria-label={t("nav.approvals")}>
      {isPlan && (
        <div className="card !border-[var(--warn)]" data-testid="plan-approval">
          <p className="font-semibold">{t("ui.approvePlanTitle")}</p>
          {task.approval?.reason && <p className="muted mt-1 text-sm">{task.approval.reason}</p>}
          {(task.approval?.spend ?? []).map((sp) => <p key={sp.approval_id} className="mt-1 text-sm">{sp.provider}: <b>{fmtUsd(sp.amount_usd, 2)}</b></p>)}
          <div className="mt-3 flex gap-2">
            <button type="button" className="btn-primary" disabled={plan.isPending} onClick={() => plan.mutate("approve")}>{t("common.approve")}</button>
            <button type="button" className="btn" disabled={plan.isPending} onClick={() => plan.mutate("deny")}>{t("common.deny")}</button>
          </div>
          <ErrorLine error={plan.error} />
        </div>
      )}
      {(q.data ?? []).map((a) => <ToolApproval key={`${a.subtask_id}:${a.approval_id ?? a.kind}`} taskId={task.id} a={a} onDone={after} />)}
    </section>
  );
}

function ToolApproval({ taskId, a, onDone }: { taskId: string; a: TaskApproval; onDone: () => void }) {
  const decide = async (d: "approve" | "deny", v?: string) => { await orch.resolve(taskId, a.subtask_id, d, v); onDone(); };
  if (a.kind === "secret") return <SecretCard keyName={a.key_name ?? "API key"} title={a.title} reason={a.detail} onDecide={decide} />;
  if (a.kind === "spend" && a.approval) {
    return <ApprovalCard approval={{ id: a.approval_id ?? a.subtask_id, kind: "spend", provider: a.approval.provider, operation: a.approval.operation ?? a.tool, amount_usd: a.approval.amount_usd, amount_inr: a.approval.amount_inr, note: a.title, status: "pending" }} onDecide={decide} />;
  }
  return <ConfirmCard title={a.title ?? a.tool} detail={a.detail} onDecide={decide} />;
}

/* ---------- controls ---------- */
export function TaskControls({ task, small = false }: { task: OrchTask; small?: boolean }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const act = useMutation({
    mutationFn: (a: "pause" | "resume" | "cancel" | "retry") => orch[a](task.id),
    onSuccess: (tk) => { qc.setQueryData(["orch", "task", task.id], tk); void qc.invalidateQueries({ queryKey: ["orch", "tasks"] }); },
  });
  const s = String(task.status);
  const terminal = TERMINAL_TASK.includes(s);
  const b = `btn ${small ? "btn-sm" : ""}`;
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {isTaskLive(s) && <button type="button" className={b} disabled={act.isPending} onClick={() => act.mutate("pause")}><Icon name="pause" size={13} />{t("ui.pause")}</button>}
      {(s === "paused" || (task.resumable && !terminal && !isTaskLive(s) && s !== "awaiting_approval")) && <button type="button" className={b} disabled={act.isPending} onClick={() => act.mutate("resume")}><Icon name="play" size={13} />{t("ui.resume")}</button>}
      {["failed", "cancelled", "blocked"].includes(s) && <button type="button" className={b} disabled={act.isPending} onClick={() => act.mutate("retry")}><Icon name="refresh" size={13} />{t("common.retry")}</button>}
      {!terminal && <button type="button" className={`btn-danger ${small ? "btn-sm" : ""}`} disabled={act.isPending} onClick={() => act.mutate("cancel")}><Icon name="stop" size={13} />{t("common.cancel")}</button>}
      <ErrorLine error={act.error} />
    </div>
  );
}

/* ---------- full timeline ---------- */
export function TaskTimeline({ id, compact = false }: { id: string; compact?: boolean }) {
  const { t } = useTranslation();
  const q = useTask(id);
  const { agents } = useOrchestrator();
  const events = useTaskLive(q.data);
  const [view, setView] = useState<"plan" | "log">("plan");
  if (q.isPending) return <Skeleton lines={5} />;
  if (q.isError) return <ErrorLine error={q.error} />;
  const task = q.data;
  const final = task.outputs?.final;
  return (
    <div className="space-y-4">
      <header className="space-y-3 rounded-tm border border-line bg-[var(--panel-2)] p-4">
        <div className="flex flex-wrap items-center gap-2">
          <StatusPill status={String(task.status)} />
          <span className="badge">{task.mode || "auto"}</span>
          <span className="ml-auto text-[11px] text-[var(--muted)] tnum">{fmtWhen(task.created_at)}</span>
        </div>
        <p className="text-[15px] font-semibold leading-snug">{task.request}</p>
        <dl className="grid grid-cols-3 gap-3 border-y border-line py-3 text-[12px]">
          <div><dt className="text-[var(--muted)]">{t("dash.cost")}</dt><dd className="tnum text-[15px] font-semibold">{fmtUsd(task.usage?.cost_usd ?? 0)}</dd></div>
          <div><dt className="text-[var(--muted)]">{t("dash.tokens")}</dt><dd className="tnum text-[15px] font-semibold">{((task.usage?.input_tokens ?? 0) + (task.usage?.output_tokens ?? 0)).toLocaleString()}</dd></div>
          <div><dt className="text-[var(--muted)]">{t("dash.steps")}</dt><dd className="tnum text-[15px] font-semibold">{(task.plan?.subtasks ?? []).filter((x) => x.status === "done").length} / {(task.plan?.subtasks ?? []).length}</dd></div>
        </dl>
        {task.plan?.summary && <p className="muted text-sm">{task.plan.summary}</p>}
        <div className="progress" role="progressbar" aria-label={t("jobs.progress")} aria-valuenow={Math.round(task.progress * 100)} aria-valuemin={0} aria-valuemax={100}>
          <div style={{ width: `${Math.round(task.progress * 100)}%` }} />
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <TaskControls task={task} small />
          <code className="text-[11px] text-[var(--faint)]">{task.id}</code>
        </div>
        {task.notice && <p className="muted text-xs">{task.notice}</p>}
        {task.status === "needs_user_input" && <p className="text-sm">{t("ui.needsInput")}</p>}
      </header>
      <TaskApprovals task={task} />
      <Segmented label={t("ui.view")} value={view} onChange={setView} options={[{ value: "plan", label: t("ui.plan") }, { value: "log", label: t("ui.eventLog", { n: events.length }) }]} />
      {view === "plan" ? <PlanGraph task={task} agents={agents} compact={compact} /> : (
        <ol className="max-h-[50vh] space-y-1 overflow-y-auto font-mono text-xs" aria-live="polite">
          {events.length === 0 && <li className="muted">{TERMINAL_TASK.includes(String(task.status)) ? t("ui.logClosed") : t("ui.waitingEvents")}</li>}
          {[...events].reverse().map((ev) => (
            <li key={ev.seq} className="flex gap-2 rounded px-1 py-0.5 hover:bg-[var(--hover)]">
              <span className="muted">{new Date(ev.ts * 1000).toLocaleTimeString()}</span>
              <span className="accent-text">{ev.type}</span>
              <span className="min-w-0 flex-1 truncate">{String(ev.text ?? ev.tool ?? ev.status ?? ev.title ?? ev.error ?? "")}{ev.subtask_id ? ` · ${String(ev.subtask_id)}` : ""}</span>
            </li>
          ))}
        </ol>
      )}
      {(task.errors ?? []).length > 0 && (
        <div className="card !border-[var(--danger)]"><p className="mb-1 text-sm font-semibold text-danger">{t("ui.errors")}</p>
          <ul className="space-y-1 text-xs">{task.errors!.map((e, i) => <li key={i}>{e.subtask_id && <b>{e.subtask_id}: </b>}{e.error}</li>)}</ul></div>
      )}
      {task.qa && Array.isArray(task.qa.checks) && task.qa.checks.length > 0 && (
        <div className="card !p-3"><p className="mb-1 text-sm font-semibold">{t("ui.qa")} <StatusPill status={task.qa.passed ? "passed" : "failed"} /></p>
          <ul className="flex flex-wrap gap-1">{task.qa.checks.map((c) => <li key={c.id} className={`chip ${c.passed ? "tone-ok" : "tone-bad"}`} title={c.detail}>{c.passed ? "✓" : "✕"} {c.id}</li>)}</ul></div>
      )}
      {final && <section className="card"><h3 className="mb-1 font-semibold">{t("ui.result")}</h3><Markdown text={final} /></section>}
      {(task.deliverables ?? []).length > 0 && (
        <section><h3 className="mb-2 font-semibold">{t("ui.deliverables")}</h3>
          <div className={`grid gap-2 ${compact ? "" : "md:grid-cols-2"}`}>{task.deliverables!.map((d, i) => <DeliverableCard key={i} d={d} />)}</div></section>
      )}
    </div>
  );
}

/* ---------- task list row ---------- */
function TaskRow({ task, active, onClick, agents }: { task: OrchTask; active: boolean; onClick: () => void; agents: OrchAgent[] }) {
  const ag = (task.agents ?? []).map((id) => agents.find((a) => a.id === id)).filter((a): a is OrchAgent => !!a);
  return (
    <button type="button" className={`list-row !items-start border border-transparent ${active ? "active" : ""}`} onClick={onClick} aria-current={active ? "true" : undefined}>
      <span className="flex -space-x-2 pt-0.5">{ag.slice(0, 3).map((a) => <Avatar key={a.id} name={a.name} emoji={a.avatar} color={a.color} size={26} />)}{ag.length === 0 && <Avatar name="Task" emoji="✨" size={26} />}</span>
      <span className="min-w-0 flex-1">
        <span className="line-clamp-2 text-sm font-medium">{task.request}</span>
        <span className="mt-1 flex items-center gap-2"><StatusPill status={String(task.status)} /><span className="muted text-[11px]">{fmtAgo(task.updated_at)}</span></span>
        {task.progress > 0 && task.progress < 1 && <span className="progress mt-1.5 block"><span className="block h-full" style={{ width: `${Math.round(task.progress * 100)}%`, background: "var(--accent)" }} /></span>}
      </span>
    </button>
  );
}

const FILTERS = ["active", "waiting", "done", "all"] as const;
type Filter = (typeof FILTERS)[number];
const match = (f: Filter, s: string) => f === "all" || (f === "active" ? isTaskLive(s) : f === "waiting" ? ["awaiting_approval", "paused", "blocked", "needs_user_input"].includes(s) : TERMINAL_TASK.includes(s));

const TASK_TABS = (t: (k: string) => string) => [{ to: "/tasks", label: t("ui.agentTasks"), icon: "agents" }, { to: "/tasks/history", label: t("ui.history"), icon: "book" }, { to: "/jobs", label: t("nav.jobs"), icon: "tasks" }];

export function TaskCenter() {
  const { t } = useTranslation();
  const o = useOrchestrator();
  const { activeTask, openTask, setChatMode } = useUi();
  const [filter, setFilter] = useState<Filter>("all");
  const tasks = useQuery({ queryKey: ["orch", "tasks", ""], queryFn: () => orch.tasks("", 200), enabled: o.available, refetchInterval: 5000 });
  const list = (tasks.data ?? []).filter((x) => match(filter, String(x.status)));
  const byId = new Map(o.agents.map((a) => [a.id, a]));
  const cols: Col<OrchTask>[] = [
    { key: "request", header: t("dash.task"), sort: (x) => x.request.toLowerCase(), cell: (x) => (
      <span className="block max-w-[520px]"><span className="line-clamp-1 font-medium">{x.request}</span><code className="text-[11px] text-[var(--faint)]">{x.id}</code></span>) },
    { key: "status", header: t("common.status"), sort: (x) => String(x.status), cell: (x) => <StatusPill status={String(x.status)} /> },
    { key: "agents", header: t("nav.agents"), hide: "md", sort: (x) => (x.agents ?? []).length, cell: (x) => {
      const ag = (x.agents ?? []).map((id) => byId.get(id)).filter((a): a is OrchAgent => !!a);
      return <span className="flex -space-x-1.5">{ag.slice(0, 4).map((a) => <span key={a.id} title={a.name}><Avatar name={a.name} emoji={a.avatar} color={a.color} size={22} /></span>)}{ag.length === 0 && <span className="text-[var(--faint)]">–</span>}</span>;
    } },
    { key: "progress", header: t("jobs.progress"), hide: "lg", sort: (x) => x.progress, className: "w-[140px]", cell: (x) => (
      <span className="flex items-center gap-2"><span className="meter"><span className="block h-full rounded-full" style={{ width: `${Math.round(x.progress * 100)}%`, background: "var(--chart-1)" }} /></span><span className="tnum w-8 text-right text-[11px] text-[var(--muted)]">{Math.round(x.progress * 100)}%</span></span>) },
    { key: "cost", header: t("dash.cost"), align: "right", hide: "sm", sort: (x) => x.usage?.cost_usd ?? 0, cell: (x) => fmtUsd(x.usage?.cost_usd ?? 0) },
    { key: "updated", header: t("common.updated"), align: "right", sort: (x) => x.updated_at ?? 0, cell: (x) => <span className="whitespace-nowrap text-[var(--muted)]">{fmtAgo(x.updated_at)}</span> },
  ];
  return (
    <Screen wide title={t("nav.tasks")} subtitle={t("ui.tasksSubtitle")}
      actions={<NavLink to="/chat" className="btn-primary" onClick={() => setChatMode("task")}><Icon name="plus" size={15} />{t("ui.newTask")}</NavLink>}>
      <Tabs label={t("nav.tasks")} tabs={TASK_TABS(t)} />
      {o.loading ? <Loading /> : o.missing ? <NotAvailable path="/api/v1/orchestrator/tasks" description={t("ui.orchMissing")} /> : (
        <DataTable label={t("nav.tasks")} rows={list} rowKey={(x) => x.id} columns={cols} loading={tasks.isPending} error={tasks.error} onRetry={() => void tasks.refetch()}
          initialSort={{ key: "updated", dir: "desc" }} pageSize={20} selectedKey={activeTask}
          search={(x) => `${x.request} ${x.id} ${x.status}`} searchPlaceholder={t("dash.searchTasks")}
          toolbar={<Segmented label={t("common.status")} value={filter} onChange={setFilter} options={FILTERS.map((f) => ({ value: f, label: t(`ui.f_${f}`) }))} />}
          empty={<EmptyState icon="tasks" title={t("ui.noTasks")} body={t("ui.noTasksBody")} />}
          detailTitle={(x) => <span className="flex items-center gap-2"><Icon name="tasks" size={15} />{t("ui.agentTask")}<code className="text-[11px] font-normal text-[var(--faint)]">{x.id}</code></span>}
          detailActions={(x) => <button type="button" className="btn btn-sm" onClick={() => openTask(x.id)}><Icon name="panel" size={13} />{t("ui.openInPanel")}</button>}
          detail={(x) => <TaskTimeline id={x.id} compact />} />
      )}
    </Screen>
  );
}

/** Legacy task records (/api/tasks) kept as history. */
export function TaskHistory() {
  const { t } = useTranslation();
  const tasks = useQuery({ queryKey: ["tasks"], queryFn: api.tasks.list, refetchInterval: 8000 });
  type Rec = NonNullable<typeof tasks.data>[number];
  return (
    <Screen wide title={t("nav.tasks")} subtitle={t("ui.historySubtitle")}>
      <Tabs label={t("nav.tasks")} tabs={TASK_TABS(t)} />
      <DataTable<Rec> label={t("ui.history")} rows={tasks.data} rowKey={(x) => x.id} loading={tasks.isPending} error={tasks.error} onRetry={() => void tasks.refetch()}
        initialSort={{ key: "when", dir: "desc" }} pageSize={20} search={(x) => `${x.kind} ${x.request} ${x.provider}`} searchPlaceholder={t("dash.searchTasks")}
        empty={t("tasks.empty")}
        columns={[
          { key: "kind", header: t("dash.type"), sort: (x) => x.kind, cell: (x) => <span className="font-medium">{x.kind}</span> },
          { key: "req", header: t("dash.task"), sort: (x) => x.request, cell: (x) => <span className="line-clamp-1 max-w-[480px] text-[var(--muted)]">{x.request}</span> },
          { key: "provider", header: t("dash.provider"), hide: "md", sort: (x) => x.provider ?? "", cell: (x) => x.provider || "–" },
          { key: "status", header: t("common.status"), sort: (x) => x.status ?? "", cell: (x) => (x.status ? <StatusPill status={x.status} /> : "–") },
          { key: "when", header: t("common.updated"), align: "right", sort: (x) => String(x.updated ?? x.created ?? ""), cell: (x) => <span className="whitespace-nowrap text-[var(--muted)]">{fmtAgo(x.updated ?? x.created)}</span> },
        ]}
        detailTitle={(x) => x.kind}
        detail={(x) => <TaskRecordDetail id={x.id} />} />
    </Screen>
  );
}

function TaskRecordDetail({ id }: { id: string }) {
  const detail = useQuery({ queryKey: ["task", id], queryFn: () => api.tasks.get(id) });
  if (detail.isPending) return <Loading />;
  if (detail.isError) return <ErrorLine error={detail.error} />;
  return <pre className="overflow-auto whitespace-pre-wrap rounded-lg border border-line bg-[var(--panel-2)] p-3 font-mono text-xs">{JSON.stringify(detail.data, null, 2)}</pre>;
}

/** Right-hand panel: the selected task, or the list of live ones. */
export function TaskPanel() {
  const { t } = useTranslation();
  const { activeTask, setPanel } = useUi();
  const o = useOrchestrator();
  const tasks = useQuery({ queryKey: ["orch", "tasks", ""], queryFn: () => orch.tasks("", 30), enabled: o.available && !activeTask, refetchInterval: 6000 });
  return (
    <div className="flex h-full flex-col">
      <div className="flex h-14 shrink-0 items-center gap-2 border-b border-line px-3">
        {activeTask && <button type="button" className="icon-btn" aria-label={t("ui.allTasks")} onClick={() => useUi.setState({ activeTask: null })}><Icon name="chevron" className="rotate-180" /></button>}
        <Icon name="tasks" />
        <h2 className="flex-1 font-semibold">{t("ui.taskPanel")}</h2>
        <button type="button" className="icon-btn" aria-label={t("common.close")} onClick={() => setPanel(null)}><Icon name="close" /></button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {o.missing ? <NotAvailable path="/api/v1/orchestrator" description={t("ui.orchMissing")} />
          : activeTask ? <TaskTimeline id={activeTask} compact />
          : tasks.isPending ? <Skeleton lines={4} />
          : (tasks.data ?? []).length === 0 ? <EmptyState icon="tasks" title={t("ui.noTasks")} body={t("ui.noTasksBody")} />
          : <ul className="space-y-1">{tasks.data!.map((x) => <li key={x.id}><TaskRow task={x} agents={o.agents} active={false} onClick={() => useUi.getState().openTask(x.id)} /></li>)}</ul>}
      </div>
    </div>
  );
}

/** Compact card shown inline in the chat for a task started from the composer. */
export function TaskInlineCard({ id }: { id: string }) {
  const { t } = useTranslation();
  const q = useTask(id);
  const { agents } = useOrchestrator();
  useTaskLive(q.data);
  const openTask = useUi((s) => s.openTask);
  if (q.isPending) return <div className="card"><Skeleton lines={2} /></div>;
  if (q.isError) return <ErrorLine error={q.error} />;
  const task = q.data;
  const subs = task.plan?.subtasks ?? [];
  const running = subs.find((s) => s.status === "running");
  const byId = new Map(agents.map((a) => [a.id, a]));
  return (
    <div className="card space-y-3" data-testid="task-card">
      <div className="flex flex-wrap items-center gap-2">
        <Icon name="tasks" size={16} className="accent-text" />
        <span className="text-sm font-semibold">{t("ui.agentTask")}</span>
        <StatusPill status={String(task.status)} />
        <button type="button" className="btn btn-sm ml-auto" onClick={() => openTask(id)}><Icon name="panel" size={13} />{t("ui.timeline")}</button>
      </div>
      <div className="progress" role="progressbar" aria-label={t("jobs.progress")} aria-valuenow={Math.round(task.progress * 100)} aria-valuemin={0} aria-valuemax={100}><div style={{ width: `${Math.round(task.progress * 100)}%` }} /></div>
      {subs.length === 0 && isTaskLive(String(task.status)) && <p className="muted flex items-center gap-2 text-sm"><span className="thinking flex gap-1" aria-hidden="true"><span /><span /><span /></span>{t("ui.planning")}</p>}
      {subs.length > 0 && (
        <ul className="space-y-1">
          {subs.map((s) => {
            const a = byId.get(s.agent_id);
            return (
              <li key={s.id} className="flex items-center gap-2 text-sm">
                <Avatar name={a?.name ?? s.agent_id} emoji={a?.avatar} color={a?.color} size={22} live={s.status === "running"} />
                <span className="min-w-0 flex-1 truncate">{s.title}</span>
                <StatusPill status={String(s.status)} />
              </li>
            );
          })}
        </ul>
      )}
      {running && <p className="muted text-xs">{t("ui.isWorking", { name: byId.get(running.agent_id)?.name ?? running.agent_id })}</p>}
      <TaskApprovals task={task} />
      {task.outputs?.final && <Markdown text={task.outputs.final} />}
      {(task.errors ?? []).length > 0 && TERMINAL_TASK.includes(String(task.status)) && <ul className="space-y-0.5 text-xs text-danger" role="alert">{task.errors!.slice(-3).map((e, i) => <li key={i}>{e.subtask_id ? `${e.subtask_id}: ` : ""}{e.error}</li>)}</ul>}
      {task.qa && Array.isArray(task.qa.checks) && task.qa.checks.length > 0 && <p className="flex flex-wrap items-center gap-1 text-xs"><b>{t("ui.qa")}</b><StatusPill status={task.qa.passed ? "passed" : "failed"} />{task.qa.checks.filter((c) => !c.passed).slice(0, 3).map((c) => <span key={c.id} className="chip tone-bad" title={c.detail}>✕ {c.id}</span>)}</p>}
      {(task.deliverables ?? []).length > 0 && <div className="grid gap-2 sm:grid-cols-2">{task.deliverables!.map((d, i) => <DeliverableCard key={i} d={d} />)}</div>}
      <TaskControls task={task} small />
    </div>
  );
}
