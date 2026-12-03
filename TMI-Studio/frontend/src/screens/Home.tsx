/** Home dashboard: KPIs, spend + task charts, "needs your attention", recent activity, quick actions. */
import { useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/adapter";
import { dashboard, type ActivityItem, type AttentionItem, type Range } from "../api/dashboard";
import { AreaChart, BarList, Delta, KpiCard, Legend, Meter, Ring, StackedBars, type StackSeries } from "../components/charts";
import { ErrorLine, Segmented, StatusPill, fmtAgo, fmtInr } from "../components/common";
import { Icon } from "../components/Icon";
import { useUi } from "../state/ui";

/** USD with sensible precision for small AI spends; tabular in the UI. */
export const money = (n: number | null | undefined): string => {
  if (n === null || n === undefined || Number.isNaN(n)) return "–";
  const a = Math.abs(n);
  const d = a === 0 || a >= 1 ? 2 : a >= 0.01 ? 3 : 4;
  return `$${n.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d })}`;
};

export function Panel({ title, action, children, className = "", bodyClass = "p-4" }: { title: ReactNode; action?: ReactNode; children: ReactNode; className?: string; bodyClass?: string }) {
  return (
    <section className={`panel flex min-w-0 flex-col ${className}`}>
      <header className="panel-head"><h2 className="panel-title flex-1">{title}</h2>{action}</header>
      <div className={`min-h-0 flex-1 ${bodyClass}`}>{children}</div>
    </section>
  );
}

const KIND_ICON: Record<string, string> = { approval: "shield", task_approval: "shield", task_failed: "alert", task_blocked: "pause", routine: "repeat", budget: "dollar", spend: "dollar", task: "tasks" };

function AttentionRow({ it }: { it: AttentionItem }) {
  const { t } = useTranslation();
  return (
    <li>
      <Link to={it.link} className="flex items-center gap-3 px-4 py-2.5 transition hover:bg-[var(--hover)]">
        <span className={`grid h-7 w-7 shrink-0 place-items-center rounded-md ${it.severity === "bad" ? "tone-bad bg-[var(--danger-soft)]" : "tone-warn bg-[var(--warn-soft)]"}`}><Icon name={KIND_ICON[it.kind] ?? "info"} size={14} /></span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px] font-medium">{it.title}</span>
          <span className="block truncate text-[12px] text-[var(--muted)]">{t(`dash.k_${it.kind}`, { defaultValue: it.kind })}{it.detail ? ` · ${it.detail}` : ""}</span>
        </span>
        {!!it.amount_usd && <span className="tnum text-[13px] font-medium">{money(it.amount_usd)}</span>}
        <span className="w-10 text-right text-[11px] text-[var(--faint)]">{fmtAgo(it.at ?? undefined)}</span>
        <Icon name="chevron" size={14} className="text-[var(--faint)]" />
      </Link>
    </li>
  );
}

function ActivityRow({ it }: { it: ActivityItem }) {
  return (
    <li>
      <Link to={it.link} className="flex items-center gap-3 px-4 py-2.5 transition hover:bg-[var(--hover)]">
        <span className="grid h-7 w-7 shrink-0 place-items-center rounded-md border border-line text-[var(--muted)]"><Icon name={KIND_ICON[it.kind] ?? "info"} size={13} /></span>
        <span className="min-w-0 flex-1 truncate text-[13px]">{it.title}</span>
        {it.status && <StatusPill status={it.status === "settled" ? "done" : it.status === "reserved" ? "pending" : it.status} />}
        {it.amount_usd !== undefined && it.kind === "spend" && <span className="tnum w-20 text-right text-[13px]">{money(it.amount_usd)}</span>}
        <span className="w-10 text-right text-[11px] text-[var(--faint)]">{fmtAgo(it.at)}</span>
      </Link>
    </li>
  );
}

function ListSkeleton({ n = 4 }: { n?: number }) {
  return <ul aria-hidden="true">{Array.from({ length: n }, (_, i) => <li key={i} className="flex items-center gap-3 px-4 py-3"><div className="skeleton h-7 w-7" /><div className="flex-1 space-y-1.5"><div className="skeleton h-3 w-2/3" /><div className="skeleton h-2.5 w-1/3" /></div></li>)}</ul>;
}

function greeting(t: (k: string) => string): string {
  const h = new Date().getHours();
  return h < 12 ? t("dash.morning") : h < 17 ? t("dash.afternoon") : t("dash.evening");
}

export default function Home() {
  const { t } = useTranslation();
  const nav = useNavigate();
  const { setChatMode, setConversation, setPanel } = useUi();
  const [range, setRange] = useState<Range>("30d");
  const sum = useQuery({ queryKey: ["dash", "summary"], queryFn: dashboard.summary, refetchInterval: 15000 });
  const spend = useQuery({ queryKey: ["dash", "spend", range], queryFn: () => dashboard.spend(range), refetchInterval: 30000 });
  const tasks = useQuery({ queryKey: ["dash", "tasks", range], queryFn: () => dashboard.tasks(range), refetchInterval: 30000 });
  const att = useQuery({ queryKey: ["dash", "attention"], queryFn: () => dashboard.attention(12), refetchInterval: 10000 });
  const act = useQuery({ queryKey: ["dash", "activity"], queryFn: () => dashboard.activity(12), refetchInterval: 15000 });
  const s = sum.data;
  const L = sum.isPending;
  const inr = (usd: number) => fmtInr(usd * (s?.inr_per_usd ?? 84));
  const series: StackSeries[] = [
    { key: "completed", label: t("dash.completed"), color: "var(--chart-1)" },
    { key: "other", label: t("dash.other"), color: "var(--chart-neutral)" },
    { key: "failed", label: t("dash.failed"), color: "var(--chart-bad)" },
  ];
  const spendTotal = (spend.data?.points ?? []).reduce((a, p) => a + p.value, 0);
  const taskTotals = (tasks.data?.points ?? []).reduce((a, p) => ({ c: a.c + p.completed, f: a.f + p.failed }), { c: 0, f: 0 });
  const rate = taskTotals.c + taskTotals.f ? (100 * taskTotals.c) / (taskTotals.c + taskTotals.f) : null;
  const newChat = () => { void api.conversations.create().then((c) => { setConversation(c.id); setChatMode("chat"); nav("/chat"); }).catch(() => nav("/chat")); };

  return (
    <section className="mx-auto w-full max-w-[1400px] px-4 py-5 md:px-8 md:py-7" aria-labelledby="screen-title">
      <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-[12px] text-[var(--muted)]">{new Date().toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })}</p>
          <h1 id="screen-title" className="text-[22px] font-semibold tracking-tight">{greeting(t)}</h1>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className="btn" onClick={newChat}><Icon name="chat" size={14} />{t("sidebar.newChat")}</button>
          <button type="button" className="btn" onClick={() => { setChatMode("task"); nav("/chat"); }}><Icon name="tasks" size={14} />{t("ui.newTask")}</button>
          <button type="button" className="btn" onClick={() => setPanel("computer")}><Icon name="monitor" size={14} />{t("ui.screen")}</button>
          <Link to="/spend" className="btn-primary"><Icon name="dollar" size={14} />{t("dash.viewSpend")}</Link>
        </div>
      </div>

      {sum.isError && <div className="panel mb-4 p-4"><ErrorLine error={sum.error} /></div>}

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard loading={L} icon="dollar" label={t("dash.spendToday")} value={money(s?.spend.today_usd)} spark={s?.spend.spark}
          delta={s && <Delta now={s.spend.today_usd} prev={s.spend.yesterday_usd} goodWhenUp={false} />} sub={s && <span>{t("dash.vsYesterday")} · {inr(s.spend.today_usd)}</span>} />
        <KpiCard loading={L} icon="book" label={t("dash.spendMonth")} value={money(s?.spend.month_usd)} to={() => nav("/spend")}
          delta={s && <Delta now={s.spend.month_usd} prev={s.spend.prev_month_usd} goodWhenUp={false} />} sub={<span>{t("dash.vsLastMonth")}</span>}
          footer={s && (s.spend.limit_usd ? <div className="space-y-1.5"><Meter pct={s.spend.used_pct ?? 0} label={t("dash.budgetUsed")} />
            <div className="flex justify-between text-[11px] text-[var(--muted)] tnum"><span>{t("dash.usedOf", { used: money(s.spend.total_usd), limit: money(s.spend.limit_usd) })}</span><span>{Math.round(s.spend.used_pct ?? 0)}%</span></div></div>
            : <p className="text-[11px] text-[var(--muted)]">{t("dash.noLimit")}</p>)} />
        <KpiCard loading={L} icon="tasks" label={t("dash.tasks7d")} value={s?.tasks.completed_7d ?? "–"} spark={s?.tasks.spark} to={() => nav("/tasks")}
          delta={s && <Delta now={s.tasks.completed_7d} prev={s.tasks.completed_prev_7d} />}
          sub={s && <span className={s.tasks.failed_7d ? "tone-bad" : ""}>{t("dash.failedN", { n: s.tasks.failed_7d })}</span>} />
        <KpiCard loading={L} icon="shield" label={t("dash.pendingApprovals")} value={s?.approvals.pending ?? "–"} to={() => nav("/approvals")}
          sub={s && <span>{s.approvals.pending ? t("dash.pendingBreakdown", { spend: s.approvals.spend, actions: s.approvals.actions, tasks: s.approvals.tasks }) : t("ui.allClear")}</span>}
          footer={s && s.approvals.pending_usd > 0 ? <p className="text-[11px] text-[var(--muted)] tnum">{t("dash.awaitingUsd", { v: money(s.approvals.pending_usd) })}</p> : undefined} />
      </div>

      <div className="mt-3 grid grid-cols-1 gap-px overflow-hidden rounded-tm border border-line bg-[var(--line)] sm:grid-cols-2 xl:grid-cols-4">
        {([
          ["agents", t("dash.activeAgents"), s ? `${s.agents.active} / ${s.agents.total}` : "–", t("dash.runningNow", { n: s?.tasks.active ?? 0 }), "/agents"],
          ["repeat", t("dash.routines"), s ? `${s.routines.enabled} / ${s.routines.total}` : "–", s && s.routines.failing ? t("dash.failingN", { n: s.routines.failing }) : t("dash.enabledLabel"), "/routines"],
          ["brain", t("dash.localShare"), s?.models.local_share !== null && s?.models.local_share !== undefined ? `${s.models.local_share}%` : "–", s ? t("dash.calls", { local: s.models.local, cloud: s.models.cloud, mock: s.models.mock }) : "", "/spend"],
          ["book", t("dash.memoryFacts"), s ? String(s.memory.facts) : "–", t("dash.jobsRunning", { n: s?.jobs.running ?? 0 }), "/memory"],
        ] as [string, string, string, string, string][]).map(([icon, label, value, sub, to]) => (
          <Link key={label} to={to} className="flex items-center gap-3 bg-panel px-4 py-3 transition hover:bg-[var(--panel-2)]">
            <Icon name={icon} size={16} className="text-[var(--muted)]" />
            <span className="min-w-0 flex-1"><span className="block text-[12px] text-[var(--muted)]">{label}</span><span className="block truncate text-[11px] text-[var(--faint)]">{sub}</span></span>
            <span className="tnum text-[17px] font-semibold">{L ? <span className="skeleton inline-block h-4 w-10" /> : value}</span>
          </Link>
        ))}
      </div>

      <div className="mt-3 grid gap-3 xl:grid-cols-3">
        <Panel className="xl:col-span-2" title={<span className="flex items-baseline gap-3">{t("dash.spendOverTime")}<span className="tnum text-[18px] font-semibold">{money(spendTotal)}</span></span>}
          action={<Segmented label={t("dash.range")} value={range} onChange={setRange} options={[{ value: "7d", label: "7D" }, { value: "30d", label: "30D" }, { value: "90d", label: "90D" }]} />}>
          {spend.isPending ? <div className="skeleton h-[200px]" /> : spend.isError ? <ErrorLine error={spend.error} />
            : <AreaChart points={spend.data.points} format={(v) => money(v)} label={t("dash.spendOverTime")} />}
        </Panel>
        <Panel title={t("dash.byProvider")} action={<Link to="/spend" className="text-[12px] text-[var(--muted)] hover:text-[var(--text)]">{t("ui.viewAll")}</Link>}>
          {spend.isPending ? <div className="space-y-3">{[1, 2, 3].map((i) => <div key={i} className="skeleton h-6" />)}</div>
            : <BarList items={(spend.data?.by_provider ?? []).slice(0, 6).map((p) => ({ label: p.name, value: p.value }))} format={money} empty={<p className="text-[13px] text-[var(--muted)]">{t("dash.noSpend")}</p>} />}
        </Panel>
      </div>

      <div className="mt-3 grid gap-3 xl:grid-cols-3">
        <Panel className="xl:col-span-2" title={t("dash.tasksPerDay")} action={<Legend series={series} />}>
          {tasks.isPending ? <div className="skeleton h-[200px]" /> : tasks.isError ? <ErrorLine error={tasks.error} />
            : <StackedBars points={tasks.data.points as never} series={series} label={t("dash.tasksPerDay")} emptyText={t("ui.noTasks")} />}
        </Panel>
        <Panel title={t("dash.byAgent")}>
          <div className="mb-4 flex items-center gap-4">
            <Ring pct={rate} label={t("dash.successRate")} />
            <div className="text-[13px]">
              <p className="font-medium">{t("dash.successRate")}</p>
              <p className="text-[12px] text-[var(--muted)] tnum">{t("dash.successDetail", { c: taskTotals.c, f: taskTotals.f })}</p>
            </div>
          </div>
          <BarList items={(tasks.data?.by_agent ?? []).slice(0, 5).map((a) => ({ label: a.name, value: a.completed + a.failed + a.other, bad: a.failed }))}
            format={(v) => String(v)} empty={<p className="text-[13px] text-[var(--muted)]">{t("ui.noTasks")}</p>} />
        </Panel>
      </div>

      <div className="mt-3 grid gap-3 lg:grid-cols-2">
        <Panel title={<span className="flex items-center gap-2">{t("dash.attention")}{!!att.data?.total && <span className="count !ml-0">{att.data.total}</span>}</span>} bodyClass="">
          {att.isPending ? <ListSkeleton /> : att.isError ? <div className="p-4"><ErrorLine error={att.error} /></div>
            : att.data.items.length === 0 ? <div className="flex items-center gap-3 p-4 text-[13px] text-[var(--muted)]"><span className="grid h-7 w-7 place-items-center rounded-md bg-[var(--ok-soft)] tone-ok"><Icon name="check" size={14} /></span>{t("dash.nothingNeeded")}</div>
            : <ul className="divide-y divide-[var(--line)]">{att.data.items.map((it) => <AttentionRow key={`${it.kind}:${it.id}`} it={it} />)}</ul>}
        </Panel>
        <Panel title={t("dash.recentActivity")} bodyClass="">
          {act.isPending ? <ListSkeleton /> : act.isError ? <div className="p-4"><ErrorLine error={act.error} /></div>
            : act.data.items.length === 0 ? <p className="p-4 text-[13px] text-[var(--muted)]">{t("dash.noActivity")}</p>
            : <ul className="divide-y divide-[var(--line)]">{act.data.items.map((it) => <ActivityRow key={`${it.kind}:${it.id}`} it={it} />)}</ul>}
        </Panel>
      </div>
    </section>
  );
}
