/** Spend & Budgets: bank-statement ledger (filters, CSV export, detail drawer) + budget levels with limit editing. */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { api } from "../api/adapter";
import { dashboard, downloadText, toCsv, type LedgerRow } from "../api/dashboard";
import type { BudgetRow } from "../api/types";
import { KpiCard, Meter } from "../components/charts";
import { DataTable, DetailList, FilterSelect, type Col } from "../components/DataTable";
import { ErrorLine, Screen, StatusPill, fmtInr, fmtWhen } from "../components/common";
import { Icon } from "../components/Icon";
import { Panel, money } from "./Home";

const PERIODS = ["all", "today", "7d", "30d", "month"] as const;
type Period = (typeof PERIODS)[number];

function inPeriod(ts: string, p: Period): boolean {
  if (p === "all") return true;
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return false;
  const now = new Date();
  if (p === "today") return d.toDateString() === now.toDateString();
  if (p === "month") return d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth();
  return now.getTime() - d.getTime() <= (p === "7d" ? 7 : 30) * 86400000;
}

const LEVELS = ["provider", "project", "episode", "task"] as const;
type Level = "application" | (typeof LEVELS)[number];

function LimitEditor({ level, id, row, onSaved }: { level: Level; id: string; row: BudgetRow; onSaved: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [v, setV] = useState(row.limit_usd === null ? "" : String(row.limit_usd));
  const save = useMutation({
    mutationFn: () => {
      const n = v.trim() === "" ? null : Number(v);
      if (n !== null && (Number.isNaN(n) || n < 0)) throw new Error(t("dash.badLimit"));
      return api.budgets.save(level === "application" ? { application_usd: n } : { [level]: { [id]: n } });
    },
    onSuccess: (d) => { qc.setQueryData(["budgets"], d); setEditing(false); onSaved(); },
  });
  if (!editing) {
    return <button type="button" className="btn btn-sm" onClick={() => setEditing(true)} aria-label={`${t("dash.editLimit")}: ${id}`}><Icon name="edit" size={12} />{t("dash.editLimit")}</button>;
  }
  return (
    <form className="flex items-center justify-end gap-1.5" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      <label className="sr-only" htmlFor={`lim-${level}-${id}`}>{t("usage.limit")} (USD)</label>
      <span className="text-[var(--muted)]">$</span>
      <input id={`lim-${level}-${id}`} className="input !h-7 !w-24 text-right tnum" inputMode="decimal" placeholder={t("common.none")} value={v} onChange={(e) => setV(e.target.value)} autoFocus />
      <button type="submit" className="btn-primary btn-sm" disabled={save.isPending}>{t("common.save")}</button>
      <button type="button" className="btn btn-sm" onClick={() => setEditing(false)}>{t("common.cancel")}</button>
      {save.error && <ErrorLine error={save.error} />}
    </form>
  );
}

interface BRow { level: Level; id: string; row: BudgetRow }

export default function Spend() {
  const { t } = useTranslation();
  const led = useQuery({ queryKey: ["dash", "ledger"], queryFn: () => dashboard.ledger(2000), refetchInterval: 20000 });
  const b = useQuery({ queryKey: ["budgets"], queryFn: api.budgets.get });
  const sum = useQuery({ queryKey: ["dash", "summary"], queryFn: dashboard.summary, refetchInterval: 20000 });
  const [provider, setProvider] = useState("");
  const [status, setStatus] = useState("");
  const [period, setPeriod] = useState<Period>("all");
  const rate = led.data?.inr_per_usd ?? 84;
  const rows = useMemo(() => (led.data?.rows ?? []).filter((r) => (!provider || r.provider === provider) && (!status || r.status === status) && inPeriod(r.ts, period)), [led.data, provider, status, period]);
  const providers = useMemo(() => Array.from(new Set((led.data?.rows ?? []).map((r) => r.provider).filter(Boolean))).sort(), [led.data]);
  const total = rows.reduce((a, r) => a + r.charged_usd, 0);

  const cols: Col<LedgerRow>[] = [
    { key: "ts", header: t("dash.date"), sort: (r) => r.ts, cell: (r) => <span className="whitespace-nowrap tnum">{fmtWhen(r.ts)}</span> },
    { key: "provider", header: t("dash.provider"), sort: (r) => r.provider, cell: (r) => <span className="flex items-center gap-1.5 font-medium">{r.provider || "–"}{r.local && <span className="badge">{t("dash.local")}</span>}</span> },
    { key: "model", header: t("ui.model"), hide: "xl", sort: (r) => r.model, cell: (r) => <span className="text-[var(--muted)]">{r.model || "–"}</span> },
    { key: "op", header: t("dash.operation"), sort: (r) => r.operation, cell: (r) => r.operation || "–" },
    { key: "est", header: t("dash.estimate"), align: "right", hide: "md", sort: (r) => r.estimated_usd ?? -1, cell: (r) => <span className="text-[var(--muted)]">{money(r.estimated_usd)}</span> },
    { key: "act", header: t("dash.actual"), align: "right", sort: (r) => r.charged_usd, cell: (r) => <span className="font-medium">{r.mock ? <span className="text-[var(--muted)]">{money(0)}</span> : money(r.actual_usd ?? r.estimated_usd)}</span> },
    { key: "appr", header: t("dash.approval"), hide: "xl", sort: (r) => r.approval_status, cell: (r) => r.approval_status ? <StatusPill status={r.approval_status} /> : <span className="text-[var(--faint)]">–</span> },
    { key: "status", header: t("common.status"), sort: (r) => r.status, cell: (r) => <StatusPill status={r.status === "settled" ? "done" : r.status === "reserved" ? "pending" : "mock"} /> },
  ];

  const exportCsv = () => {
    const csv = toCsv(["date", "provider", "model", "operation", "estimate_usd", "actual_usd", "charged_usd", "charged_inr", "mock", "approval_id", "approval_status", "status", "episode_id"],
      rows.map((r) => [r.ts, r.provider, r.model, r.operation, r.estimated_usd, r.actual_usd, r.charged_usd, Math.round(r.charged_usd * rate * 100) / 100, r.mock, r.approval_id, r.approval_status, r.status, r.episode_id]));
    downloadText(`tmi-ledger-${new Date().toISOString().slice(0, 10)}.csv`, csv);
  };

  const budgetRows: BRow[] = b.data ? [
    { level: "application" as Level, id: t("usage.application"), row: b.data.application },
    ...LEVELS.flatMap((lv) => Object.entries(b.data![lv] ?? {}).map(([id, row]) => ({ level: lv as Level, id, row }))),
  ] : [];
  const bcols: Col<BRow>[] = [
    { key: "level", header: t("usage.level"), sort: (r) => r.level, cell: (r) => <span className="badge capitalize">{t(`dash.lv_${r.level}`)}</span> },
    { key: "id", header: t("common.name"), sort: (r) => r.id, cell: (r) => <span className="font-medium">{r.id}</span> },
    { key: "spent", header: t("usage.spent"), align: "right", sort: (r) => r.row.spent_usd, cell: (r) => <span>{money(r.row.spent_usd)}<span className="block text-[11px] text-[var(--faint)]">{fmtInr(r.row.spent_inr ?? r.row.spent_usd * rate)}</span></span> },
    { key: "use", header: t("dash.utilisation"), hide: "sm", sort: (r) => (r.row.limit_usd ? r.row.spent_usd / r.row.limit_usd : -1), className: "w-[220px]",
      cell: (r) => r.row.limit_usd ? <div className="space-y-1"><Meter pct={(100 * r.row.spent_usd) / r.row.limit_usd} label={r.id} /><span className="text-[11px] text-[var(--muted)] tnum">{Math.round((100 * r.row.spent_usd) / r.row.limit_usd)}%</span></div> : <span className="text-[12px] text-[var(--faint)]">{t("dash.noLimitShort")}</span> },
    { key: "limit", header: t("usage.limit"), align: "right", sort: (r) => r.row.limit_usd ?? -1, cell: (r) => r.row.limit_usd === null ? <span className="text-[var(--faint)]">{t("common.none")}</span> : money(r.row.limit_usd) },
    { key: "rem", header: t("usage.remaining"), align: "right", hide: "md", sort: (r) => r.row.remaining_usd ?? -1, cell: (r) => r.row.remaining_usd === null ? "–" : money(r.row.remaining_usd) },
    { key: "edit", header: <span className="sr-only">{t("dash.editLimit")}</span>, align: "right", cell: (r) => <LimitEditor level={r.level} id={r.level === "application" ? "application" : r.id} row={r.row} onSaved={() => void sum.refetch()} /> },
  ];

  const s = sum.data;
  return (
    <Screen wide title={t("dash.spendTitle")} subtitle={t("dash.spendSubtitle")}
      actions={<><Link to="/usage" className="btn"><Icon name="settings" size={14} />{t("dash.moreLimits")}</Link>
        <button type="button" className="btn-primary" onClick={exportCsv} disabled={!rows.length}><Icon name="download" size={14} />{t("dash.exportCsv")}</button></>}>
      <div className="mb-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard loading={sum.isPending} icon="dollar" label={t("dash.spendToday")} value={money(s?.spend.today_usd)} sub={s && fmtInr(s.spend.today_usd * s.inr_per_usd)} spark={s?.spend.spark} />
        <KpiCard loading={sum.isPending} icon="book" label={t("dash.spendMonth")} value={money(s?.spend.month_usd)} sub={s && fmtInr(s.spend.month_usd * s.inr_per_usd)} />
        <KpiCard loading={sum.isPending} icon="pulse" label={t("dash.allTime")} value={money(s?.spend.total_usd)}
          footer={s?.spend.limit_usd ? <div className="space-y-1"><Meter pct={s.spend.used_pct ?? 0} label={t("dash.budgetUsed")} /><p className="text-[11px] text-[var(--muted)] tnum">{t("dash.usedOf", { used: money(s.spend.total_usd), limit: money(s.spend.limit_usd) })}</p></div> : undefined} />
        <KpiCard loading={sum.isPending} icon="shield" label={t("dash.remaining")} value={s?.spend.remaining_usd === null || s?.spend.remaining_usd === undefined ? "–" : money(s.spend.remaining_usd)}
          sub={s && <span>{t("dash.awaitingUsd", { v: money(s.approvals.pending_usd) })}</span>} />
      </div>

      <h2 className="mb-2 mt-6 text-[15px] font-semibold">{t("dash.ledger")}</h2>
      <DataTable label={t("dash.ledger")} rows={rows} loading={led.isPending} error={led.error} onRetry={() => void led.refetch()}
        rowKey={(r) => String(r.id)} columns={cols} initialSort={{ key: "ts", dir: "desc" }} pageSize={20}
        search={(r) => `${r.provider} ${r.model} ${r.operation} ${r.note} ${r.approval_id}`} searchPlaceholder={t("dash.searchLedger")}
        toolbar={<>
          <FilterSelect label={t("dash.period")} value={period} onChange={(v) => setPeriod(v as Period)} options={PERIODS.map((p) => ({ value: p, label: t(`dash.p_${p}`) }))} />
          <FilterSelect label={t("dash.provider")} value={provider} onChange={setProvider} options={[{ value: "", label: t("ui.f_all") }, ...providers.map((p) => ({ value: p, label: p }))]} />
          <FilterSelect label={t("common.status")} value={status} onChange={setStatus} options={[{ value: "", label: t("ui.f_all") }, ...["settled", "reserved", "mock"].map((v) => ({ value: v, label: t(`dash.s_${v}`) }))]} />
        </>}
        footer={<span className="tnum">{t("dash.filteredTotal")}: <b className="text-[var(--text)]">{money(total)}</b> · {fmtInr(total * rate)}</span>}
        empty={t("dash.noLedger")}
        detailTitle={(r) => `${r.provider || "–"} · ${r.operation || "–"}`}
        detail={(r) => (
          <div className="space-y-5">
            <div className="rounded-tm border border-line p-4 text-center">
              <p className="text-[12px] text-[var(--muted)]">{t("dash.charged")}</p>
              <p className="tnum text-[28px] font-semibold">{money(r.charged_usd)}</p>
              <p className="text-[12px] text-[var(--muted)] tnum">{fmtInr(r.charged_usd * rate)}</p>
              <div className="mt-2 flex justify-center"><StatusPill status={r.status === "settled" ? "done" : r.status === "reserved" ? "pending" : "mock"} /></div>
            </div>
            <DetailList items={[
              [t("dash.date"), fmtWhen(r.ts)], [t("dash.provider"), r.provider], [t("ui.model"), r.model || "–"], [t("dash.operation"), r.operation],
              [t("dash.estimate"), money(r.estimated_usd)], [t("dash.actual"), r.actual_usd === null ? t("dash.notFinal") : money(r.actual_usd)],
              [t("dash.mode"), r.mock ? t("dash.mockRun") : r.local ? t("dash.local") : t("dash.cloud")],
              [t("dash.approval"), r.approval_id ? <span className="flex items-center gap-2"><code className="text-[12px]">{r.approval_id}</code>{r.approval_status && <StatusPill status={r.approval_status} />}</span> : "–"],
              [t("dash.episode"), r.episode_id || "–"], [t("dash.reference"), <code key="id" className="text-[12px]">#{r.id}</code>],
              [t("dash.note"), <span key="n" className="whitespace-pre-wrap text-[var(--muted)]">{r.note || "–"}</span>],
            ]} />
          </div>
        )} />

      <h2 className="mb-2 mt-8 text-[15px] font-semibold">{t("dash.budgets")}</h2>
      <DataTable label={t("dash.budgets")} rows={budgetRows} loading={b.isPending} error={b.error} onRetry={() => void b.refetch()}
        rowKey={(r) => `${r.level}:${r.id}`} columns={bcols} pageSize={12} empty={t("dash.noBudgets")} />
      <p className="mt-2 text-[12px] text-[var(--muted)]">{t("dash.limitNote")}</p>
      {s && (
        <div className="mt-6 grid gap-3 md:grid-cols-2">
          <Panel title={t("dash.modelMix")}>
            <div className="space-y-3 text-[13px]">
              {([["local", t("dash.local")], ["cloud", t("dash.cloud")], ["mock", t("dash.mockRun")]] as const).map(([k, label]) => {
                const n = s.models[k]; const tot = s.models.local + s.models.cloud + s.models.mock || 1;
                return <div key={k}><div className="mb-1 flex justify-between"><span>{label}</span><span className="tnum">{n} · {Math.round((100 * n) / tot)}%</span></div><Meter pct={(100 * n) / tot} label={label} /></div>;
              })}
            </div>
          </Panel>
          <Panel title={t("dash.pendingApprovals")} action={<Link to="/approvals" className="text-[12px] text-[var(--muted)] hover:text-[var(--text)]">{t("ui.viewAll")}</Link>}>
            <p className="tnum text-[24px] font-semibold">{s.approvals.pending}</p>
            <p className="text-[12px] text-[var(--muted)]">{t("dash.awaitingUsd", { v: money(s.approvals.pending_usd) })}</p>
          </Panel>
        </div>
      )}
    </Screen>
  );
}
