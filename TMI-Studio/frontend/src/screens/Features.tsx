import { useRef, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import * as A from "../api/v1";
import { asList } from "../api/v1";
import { Empty, ErrorLine, Screen, StatusPill, fmtAgo, fmtInr, fmtUsd, fmtWhen } from "../components/common";
import { DataTable, DetailList } from "../components/DataTable";
import { Icon } from "../components/Icon";
import { Field, QueryState, SecretInput, takeSecret } from "../components/feature";

const nonEmpty = (d: unknown) => asList(d).length === 0;
const json = (v: unknown) => JSON.stringify(v, null, 2);

function useInvalidate(key: string) {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ["v1", key] });
}

function Pre({ v }: { v: unknown }) {
  return <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded bg-glass p-2 text-xs">{typeof v === "string" ? v : json(v)}</pre>;
}

/* ================= Approvals inbox ================= */
export function ApprovalCardView({ a, onApprove, onDeny, busy }: { a: A.SourcedApproval; onApprove: () => void; onDeny: () => void; busy?: boolean }) {
  const { t } = useTranslation();
  const c = a.card;
  return (
    <article className="card space-y-2" aria-labelledby={`ap-${a.id}`} data-testid="approval-card">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id={`ap-${a.id}`} className="font-semibold">{c.title}</h2>
        <StatusPill status={a.status} /><span className="muted text-xs">{a.source} · {c.kind} · {t("approvals.risk")}: {c.risk.level}</span>
      </div>
      <section aria-label={t("approvals.whatHappens")}>
        <h3 className="text-sm font-medium">{t("approvals.whatHappens")}</h3>
        <p className="text-sm">{c.summary}</p>
        <p className="muted text-xs">{t("approvals.tool")}: <code>{c.action.tool}</code></p>
        <Pre v={c.action.args_preview} />
      </section>
      <p className="text-sm" data-testid="approval-cost"><b>{t("approvals.cost")}:</b> {fmtInr(c.cost.estimate_inr)} ({fmtUsd(c.cost.estimate_usd)})
        {c.cost.budget_remaining_inr !== null && <> · {t("approvals.budgetLeft")}: {fmtInr(c.cost.budget_remaining_inr)}</>}</p>
      {c.risk.reasons.length > 0 && <ul className="muted list-disc pl-5 text-xs">{c.risk.reasons.map((r) => <li key={r}>{r}</li>)}</ul>}
      <p className="muted text-xs">{t("approvals.expires")}: {fmtWhen(c.expires_at)}</p>
      {a.error && <p role="alert" className="text-sm text-danger">{a.error}</p>}
      {a.status === "pending" && (
        <div className="flex gap-2">
          <button type="button" className="btn-primary" disabled={busy} onClick={onApprove}>{t("common.approve")}</button>
          <button type="button" className="btn" disabled={busy} onClick={onDeny}>{t("common.deny")}</button>
        </div>
      )}
    </article>
  );
}

export function ApprovalsInbox() {
  const { t } = useTranslation();
  const [status, setStatus] = useState<string>("pending");
  const inv = useInvalidate("approvals");
  const q = useQuery({ queryKey: ["v1", "approvals", status], queryFn: () => A.approvals.all(status || null), refetchInterval: 10000 });
  const decide = useMutation({
    mutationFn: ({ a, ok }: { a: A.SourcedApproval; ok: boolean }) => (ok ? A.approvals.approve(a.source, a.id) : A.approvals.deny(a.source, a.id)),
    onSettled: () => void inv(),
  });
  return (
    <Screen title={t("nav.approvals")} actions={
      <label className="text-sm">{t("common.status")}{" "}
        <select className="input inline-block w-auto" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="pending">pending</option><option value="approved">approved</option><option value="denied">denied</option><option value="failed">failed</option><option value="">{t("approvals.all")}</option>
        </select></label>}>
      <ErrorLine error={decide.error} />
      <QueryState q={q} path="/*/approvals" isEmpty={(d) => d.items.length === 0} empty={t("approvals.empty")}>
        {(d) => (
          <div className="space-y-3">
            {d.failed.length > 0 && <p className="muted text-xs" role="status">{t("approvals.unavailable", { list: d.failed.join(", ") })}</p>}
            {d.items.map((a) => <ApprovalCardView key={`${a.source}:${a.id}`} a={a} busy={decide.isPending}
              onApprove={() => decide.mutate({ a, ok: true })} onDeny={() => decide.mutate({ a, ok: false })} />)}
          </div>
        )}
      </QueryState>
    </Screen>
  );
}

/* ================= Memory ================= */
export function MemoryScreen() {
  const { t } = useTranslation();
  const inv = useInvalidate("memory");
  const [cat, setCat] = useState("");
  const [text, setText] = useState("");
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const q = useQuery({ queryKey: ["v1", "memory", "facts", cat], queryFn: () => A.memory.facts({ category: cat || undefined }) });
  const add = useMutation({ mutationFn: () => A.memory.addFact({ text, category: "fact" }), onSuccess: () => { setText(""); void inv(); } });
  const patch = useMutation({ mutationFn: (v: { id: string; b: { text?: string; pinned?: boolean } }) => A.memory.patchFact(v.id, v.b), onSuccess: () => { setEditing(null); void inv(); } });
  const del = useMutation({ mutationFn: (id: string) => A.memory.deleteFact(id), onSuccess: () => void inv() });
  const exp = useMutation({
    mutationFn: () => A.memory.export(),
    onSuccess: (data) => {
      const url = URL.createObjectURL(new Blob([json(data)], { type: "application/json" }));
      const a = document.createElement("a"); a.href = url; a.download = "tmi-memory-export.json"; a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    },
  });
  const facts = asList<A.Fact>(q.data, "facts").slice().sort((a, b) => Number(b.pinned) - Number(a.pinned));
  return (
    <Screen wide title={t("nav.memory")} actions={<button type="button" className="btn" onClick={() => exp.mutate()} disabled={exp.isPending}><Icon name="download" size={14} />{t("memory.export")}</button>}>
      <ErrorLine error={add.error ?? patch.error ?? del.error ?? exp.error} />
      <form className="card mb-3 flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); if (text.trim()) add.mutate(); }}>
        <label htmlFor="mem-new" className="sr-only">{t("memory.newFact")}</label>
        <input id="mem-new" className="input min-w-0 flex-1" placeholder={t("memory.newFact")} value={text} onChange={(e) => setText(e.target.value)} />
        <button className="btn-primary" type="submit" disabled={add.isPending}>{t("common.add")}</button>
        <label htmlFor="mem-cat" className="sr-only">{t("memory.category")}</label>
        <input id="mem-cat" className="input w-40" placeholder={t("memory.category")} value={cat} onChange={(e) => setCat(e.target.value)} />
      </form>
      <QueryState q={q} path="/memory/facts" isEmpty={nonEmpty} empty={t("memory.empty")}>
        {() => (
          <DataTable<A.Fact> label={t("nav.memory")} rows={facts} rowKey={(f) => f.id} pageSize={20}
            search={(f) => `${f.text} ${f.category} ${f.scope}`} searchPlaceholder={t("dash.searchMemory")}
            detailTitle={() => t("common.details")}
            detail={(f) => <DetailList items={[[t("memory.text"), <span key="x" className="whitespace-pre-wrap">{f.text}</span>], [t("memory.category"), f.category], [t("memory.scope"), f.scope],
              [t("memory.source"), f.source ?? "–"], [t("memory.pinned"), f.pinned ? "✓" : "–"], [t("common.updated"), fmtWhen(f.updated_at ?? f.created_at)]]} />}
            columns={[
              { key: "text", header: t("memory.text"), sort: (f) => f.text.toLowerCase(), cell: (f) => editing?.id === f.id ? (
                <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); patch.mutate({ id: f.id, b: { text: editing.text } }); }}>
                  <label htmlFor={`edit-${f.id}`} className="sr-only">{t("memory.edit")}</label>
                  <input id={`edit-${f.id}`} className="input flex-1" value={editing.text} onChange={(e) => setEditing({ id: f.id, text: e.target.value })} autoFocus />
                  <button className="btn-primary btn-sm" type="submit">{t("common.save")}</button>
                  <button className="btn btn-sm" type="button" onClick={() => setEditing(null)}>{t("common.cancel")}</button>
                </form>
              ) : <span className="flex max-w-[560px] items-start gap-1.5">{f.pinned && <span aria-label={t("memory.pinned")} title={t("memory.pinned")} className="tone-ok">●</span>}<span className="line-clamp-2">{f.text}</span></span> },
              { key: "cat", header: t("memory.category"), hide: "sm", sort: (f) => f.category, cell: (f) => <span className="badge">{f.category}</span> },
              { key: "scope", header: t("memory.scope"), hide: "lg", sort: (f) => f.scope, cell: (f) => <span className="text-[var(--muted)]">{f.scope}</span> },
              { key: "upd", header: t("common.updated"), align: "right", hide: "md", sort: (f) => String(f.updated_at ?? f.created_at ?? ""), cell: (f) => <span className="whitespace-nowrap text-[var(--muted)]">{fmtAgo(f.updated_at ?? f.created_at)}</span> },
              { key: "act", header: <span className="sr-only">{t("common.actions", { defaultValue: "Actions" })}</span>, align: "right", cell: (f) => editing?.id === f.id ? null : (
                <span className="inline-flex gap-1">
                  <button type="button" className="btn btn-sm" aria-pressed={f.pinned} onClick={() => patch.mutate({ id: f.id, b: { pinned: !f.pinned } })}>{f.pinned ? t("memory.unpin") : t("memory.pin")}</button>
                  <button type="button" className="btn btn-sm" onClick={() => setEditing({ id: f.id, text: f.text })}>{t("memory.edit")}</button>
                  <button type="button" className="btn btn-sm text-danger" onClick={() => { if (window.confirm(t("common.confirmDelete"))) del.mutate(f.id); }}>{t("common.delete")}</button>
                </span>) },
            ]} />
        )}
      </QueryState>
    </Screen>
  );
}

/* ================= Skills (review queue + installed) ================= */
export function SkillsScreen() {
  const { t } = useTranslation();
  const inv = useInvalidate("skills");
  const drafts = useQuery({ queryKey: ["v1", "skills", "drafts"], queryFn: A.skills.drafts });
  const installed = useQuery({ queryKey: ["v1", "skills", "list"], queryFn: () => A.skills.list() });
  const [open, setOpen] = useState<string | null>(null);
  const detail = useQuery({ queryKey: ["v1", "skills", "draft", open], queryFn: () => A.skills.draft(open!), enabled: !!open });
  const [form, setForm] = useState({ name: "", description: "", body: "" });
  const decide = useMutation({ mutationFn: (v: { name: string; ok: boolean }) => (v.ok ? A.skills.approveDraft(v.name) : A.skills.rejectDraft(v.name)), onSuccess: () => { setOpen(null); void inv(); } });
  const propose = useMutation({ mutationFn: () => A.skills.propose(form), onSuccess: () => { setForm({ name: "", description: "", body: "" }); void inv(); } });
  const toggle = useMutation({ mutationFn: (s: A.Skill) => A.skills.setEnabled(s.name, !s.enabled), onSuccess: () => void inv() });
  return (
    <Screen wide title={t("nav.skills")}>
      <ErrorLine error={decide.error ?? propose.error ?? toggle.error} />
      <h2 className="mb-2 font-semibold">{t("skills.review")}</h2>
      <QueryState q={drafts} path="/skills/drafts" isEmpty={nonEmpty} empty={t("skills.noDrafts")}>
        {(d) => (
          <ul className="mb-4 space-y-2">
            {asList<A.Skill>(d, "drafts").map((s) => (
              <li key={s.name} className="card p-2">
                <div className="flex flex-wrap items-center gap-2">
                  <button type="button" className="flex-1 text-left font-medium" aria-expanded={open === s.name} onClick={() => setOpen(open === s.name ? null : s.name)}>{s.name}</button>
                  <button type="button" className="btn-primary btn-sm" onClick={() => decide.mutate({ name: s.name, ok: true })}>{t("common.approve")}</button>
                  <button type="button" className="btn btn-sm" onClick={() => decide.mutate({ name: s.name, ok: false })}>{t("skills.reject")}</button>
                </div>
                <p className="muted text-sm">{s.description}</p>
                {open === s.name && <div className="mt-2">{detail.isPending ? <span className="muted">{t("common.loading")}</span> : detail.isError ? <ErrorLine error={detail.error} /> : <Pre v={detail.data?.body ?? detail.data} />}</div>}
              </li>
            ))}
          </ul>
        )}
      </QueryState>
      <h2 className="mb-2 font-semibold">{t("skills.installed")}</h2>
      <QueryState q={installed} path="/skills" isEmpty={nonEmpty}>
        {(d) => (
          <div className="mb-6"><DataTable<A.Skill> label={t("skills.installed")} rows={asList<A.Skill>(d, "skills")} rowKey={(x) => x.name} pageSize={15} initialSort={{ key: "name", dir: "asc" }}
            search={(x) => `${x.name} ${x.description ?? ""}`}
            detailTitle={(x) => x.name} detail={(x) => <div className="space-y-3"><DetailList items={[[t("common.description"), x.description ?? "–"], [t("dash.version"), x.version ?? "–"], [t("common.status"), x.enabled ? t("common.enabled") : t("common.disabled")], ["Triggers", (x.triggers ?? []).join(", ") || "–"], [t("ui.tools"), (x.tools ?? []).join(", ") || "–"]]} />{x.body && <Pre v={x.body} />}</div>}
            columns={[
              { key: "name", header: t("common.name"), sort: (x) => x.name.toLowerCase(), cell: (x) => <span className="font-medium">{x.name}</span> },
              { key: "desc", header: t("common.description"), hide: "md", cell: (x) => <span className="line-clamp-1 max-w-[480px] text-[var(--muted)]">{x.description}</span> },
              { key: "ver", header: t("dash.version"), align: "right", hide: "lg", sort: (x) => x.version ?? 0, cell: (x) => (x.version ? `v${x.version}` : "–") },
              { key: "status", header: t("common.status"), sort: (x) => (x.enabled ? 1 : 0), cell: (x) => <StatusPill status={x.enabled ? "ready" : "cancelled"} /> },
              { key: "act", header: <span className="sr-only">{t("common.actions", { defaultValue: "Actions" })}</span>, align: "right", cell: (x) => <button type="button" className="btn btn-sm" aria-pressed={!!x.enabled} onClick={() => toggle.mutate(x)}>{x.enabled ? t("common.enabled") : t("common.disabled")}</button> },
            ]} /></div>
        )}
      </QueryState>
      <form className="card space-y-2" onSubmit={(e) => { e.preventDefault(); propose.mutate(); }}>
        <h2 className="font-semibold">{t("skills.propose")}</h2>
        <Field id="sk-name" label={t("common.name")}><input id="sk-name" className="input" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
        <Field id="sk-desc" label={t("common.description")}><input id="sk-desc" className="input" required value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></Field>
        <Field id="sk-body" label={t("skills.body")}><textarea id="sk-body" className="input min-h-24" required value={form.body} onChange={(e) => setForm({ ...form, body: e.target.value })} /></Field>
        <button type="submit" className="btn-primary" disabled={propose.isPending}>{t("common.create")}</button>
      </form>
    </Screen>
  );
}

/* ================= Routines editor with next-5 preview ================= */
export function parseTrigger(raw: string): unknown {
  const s = raw.trim();
  if (s.startsWith("{")) { try { return JSON.parse(s); } catch { return s; } }
  return s;
}

export function RoutinePreview({ trigger }: { trigger: string }) {
  const { t } = useTranslation();
  const q = useQuery({ queryKey: ["v1", "routines", "preview", trigger], queryFn: () => A.routines.preview(parseTrigger(trigger), 5), enabled: trigger.trim().length > 0, retry: false });
  if (!trigger.trim()) return <p className="muted text-sm">{t("routines.enterTrigger")}</p>;
  if (q.isPending) return <p className="muted text-sm" role="status">{t("common.loading")}</p>;
  if (q.isError) return <ErrorLine error={q.error} />;
  return (
    <div aria-live="polite"><h3 className="text-sm font-medium">{t("routines.next5")}</h3>
      {q.data.next.length === 0 ? <p className="muted text-sm">{t("routines.noFires")}</p>
        : <ol className="list-decimal pl-5 text-sm" data-testid="fire-times">{q.data.next.map((d) => <li key={d}>{fmtWhen(d)}</li>)}</ol>}</div>
  );
}

export function RoutinesScreen() {
  const { t } = useTranslation();
  const inv = useInvalidate("routines");
  const q = useQuery({ queryKey: ["v1", "routines", "list"], queryFn: A.routines.list });
  const blank = { id: "", name: "", trigger: "0 9 * * *", action: '{"type": "chat", "prompt": ""}', budget_inr: 0, missed_policy: "skip", overlap: "skip", enabled: true };
  const [f, setF] = useState(blank);
  const [err, setErr] = useState("");
  const save = useMutation({
    mutationFn: () => {
      let action: Record<string, unknown>;
      try { action = JSON.parse(f.action) as Record<string, unknown>; } catch { throw new Error(t("routines.badAction")); }
      const body: A.RoutineIn = { name: f.name, trigger: parseTrigger(f.trigger), action, budget_inr: Number(f.budget_inr), missed_policy: f.missed_policy, overlap: f.overlap, enabled: f.enabled };
      return f.id ? A.routines.patch(f.id, body) : A.routines.create(body);
    },
    onSuccess: () => { setF(blank); setErr(""); void inv(); },
    onError: (e) => setErr(e instanceof Error ? e.message : String(e)),
  });
  const act = useMutation({ mutationFn: (v: { r: A.Routine; op: "run" | "pause" | "resume" | "delete" }) => (v.op === "run" ? A.routines.runNow(v.r.id) : v.op === "pause" ? A.routines.pause(v.r.id) : v.op === "resume" ? A.routines.resume(v.r.id) : A.routines.remove(v.r.id)), onSuccess: () => void inv() });
  const edit = (r: A.Routine) => setF({ id: r.id, name: r.name, trigger: typeof r.trigger === "string" ? r.trigger : json(r.trigger), action: json(r.action), budget_inr: r.budget_inr, missed_policy: r.missed_policy, overlap: r.overlap, enabled: r.enabled });
  const onSubmit = (e: FormEvent) => { e.preventDefault(); save.mutate(); };
  return (
    <Screen wide title={t("nav.routines")} actions={<button type="button" className="btn-primary" onClick={() => setF(blank)}><Icon name="plus" size={14} />{t("routines.newTitle")}</button>}>
      <div className="grid gap-4 xl:grid-cols-[1fr_400px]">
        <QueryState q={q} path="/routines" isEmpty={nonEmpty} empty={t("routines.empty")}>
          {(d) => (
            <DataTable<A.Routine> label={t("nav.routines")} rows={asList<A.Routine>(d, "routines")} rowKey={(r) => r.id} pageSize={15} initialSort={{ key: "name", dir: "asc" }}
              search={(r) => `${r.name} ${typeof r.trigger === "string" ? r.trigger : json(r.trigger)}`} onRowClick={edit} selectedKey={f.id || null}
              columns={[
                { key: "name", header: t("common.name"), sort: (r) => r.name.toLowerCase(), cell: (r) => <span className="font-medium">{r.name}</span> },
                { key: "trigger", header: t("routines.trigger"), hide: "md", cell: (r) => <code className="line-clamp-1 max-w-[220px] text-[12px] text-[var(--muted)]">{typeof r.trigger === "string" ? r.trigger : json(r.trigger)}</code> },
                { key: "next", header: t("dash.nextRun"), hide: "lg", sort: (r) => r.next_fire ?? "", cell: (r) => <span className="whitespace-nowrap text-[var(--muted)]">{r.next_fire ? fmtWhen(r.next_fire) : "–"}</span> },
                { key: "budget", header: t("routines.budget"), align: "right", hide: "lg", sort: (r) => r.budget_inr, cell: (r) => fmtInr(r.budget_inr) },
                { key: "status", header: t("common.status"), sort: (r) => (r.paused ? 1 : r.enabled ? 2 : 0), cell: (r) => <StatusPill status={r.paused ? "paused" : r.enabled ? "running" : "cancelled"} /> },
                { key: "act", header: <span className="sr-only">{t("common.actions", { defaultValue: "Actions" })}</span>, align: "right", cell: (r) => (
                  <span className="inline-flex gap-1">
                    <button type="button" className="btn btn-sm" onClick={() => act.mutate({ r, op: "run" })} aria-label={`${t("common.run")}: ${r.name}`}><Icon name="play" size={12} /></button>
                    <button type="button" className="btn btn-sm" onClick={() => act.mutate({ r, op: r.paused ? "resume" : "pause" })}>{r.paused ? t("routines.resume") : t("routines.pause")}</button>
                    <button type="button" className="btn btn-sm text-danger" aria-label={`${t("common.delete")}: ${r.name}`} onClick={() => { if (window.confirm(t("common.confirmDelete"))) act.mutate({ r, op: "delete" }); }}><Icon name="trash" size={12} /></button>
                  </span>) },
              ]} />
          )}
        </QueryState>
        <form className="panel h-fit space-y-3 p-4" onSubmit={onSubmit} aria-label={t("routines.editor")}>
          <h2 className="text-[14px] font-semibold">{f.id ? t("routines.editTitle") : t("routines.newTitle")}</h2>
          <Field id="rt-name" label={t("common.name")}><input id="rt-name" className="input" required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field id="rt-trigger" label={t("routines.trigger")}><input id="rt-trigger" className="input font-mono" required value={f.trigger} onChange={(e) => setF({ ...f, trigger: e.target.value })} aria-describedby="rt-trigger-help" /></Field>
          <p id="rt-trigger-help" className="muted text-xs">{t("routines.triggerHelp")}</p>
          <RoutinePreview trigger={f.trigger} />
          <Field id="rt-action" label={t("routines.action")}><textarea id="rt-action" className="input min-h-20 font-mono text-xs" value={f.action} onChange={(e) => setF({ ...f, action: e.target.value })} /></Field>
          <div className="grid grid-cols-2 gap-2">
            <Field id="rt-budget" label={t("routines.budget")}><input id="rt-budget" type="number" min={0} step="0.01" className="input" value={f.budget_inr} onChange={(e) => setF({ ...f, budget_inr: Number(e.target.value) })} /></Field>
            <Field id="rt-missed" label={t("routines.missed")}><select id="rt-missed" className="input" value={f.missed_policy} onChange={(e) => setF({ ...f, missed_policy: e.target.value })}><option>skip</option><option>run_once</option><option>run_all</option></select></Field>
          </div>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={f.enabled} onChange={(e) => setF({ ...f, enabled: e.target.checked })} />{t("common.enabled")}</label>
          {err && <p role="alert" className="text-sm text-danger">{err}</p>}
          <ErrorLine error={act.error} />
          <div className="flex gap-2"><button type="submit" className="btn-primary" disabled={save.isPending}>{t("common.save")}</button>
            {f.id && <button type="button" className="btn" onClick={() => setF(blank)}>{t("common.cancel")}</button>}</div>
        </form>
      </div>
    </Screen>
  );
}

/* ================= Generic list/detail/create helper ================= */
function ListDetail<T extends { id?: string; name?: string; title?: string }>({ title, qkey, path, fetch, listKey, render, create, detail }: {
  title: string; qkey: string; path: string; fetch: () => Promise<unknown>; listKey: string;
  render?: (item: T) => React.ReactNode; create?: React.ReactNode; detail?: (item: T) => React.ReactNode;
}) {
  const { t } = useTranslation();
  const q = useQuery({ queryKey: ["v1", qkey, "list"], queryFn: fetch });
  const [sel, setSel] = useState<T | null>(null);
  return (
    <Screen title={title}>
      {create}
      <div className="grid gap-3 md:grid-cols-2">
        <QueryState q={q} path={path} isEmpty={nonEmpty}>
          {(d) => (
            <ul className="space-y-2">{asList<T>(d, listKey).map((it, i) => (
              <li key={it.id ?? it.name ?? i}><button type="button" className={`card w-full p-2 text-left text-sm ${sel === it ? "ring-1 ring-accent" : ""}`} onClick={() => setSel(it)}>
                {render ? render(it) : <b>{it.title ?? it.name ?? it.id}</b>}</button></li>))}</ul>
          )}
        </QueryState>
        <aside className="card" aria-label={t("common.details")}>{sel ? (detail ? detail(sel) : <Pre v={sel} />) : <Empty>{t("common.selectItem")}</Empty>}</aside>
      </div>
    </Screen>
  );
}

function Inline({ label, onSubmit, fields, busy, error }: { label: string; onSubmit: (v: Record<string, string>) => void; fields: { id: string; label: string; type?: string }[]; busy?: boolean; error?: unknown }) {
  const { t } = useTranslation();
  const [v, setV] = useState<Record<string, string>>({});
  return (
    <form className="card mb-3 space-y-2" onSubmit={(e) => { e.preventDefault(); onSubmit(v); setV({}); }}>
      <h2 className="font-semibold">{label}</h2>
      <div className="grid gap-2 sm:grid-cols-2">{fields.map((f) => (
        <Field key={f.id} id={`in-${f.id}`} label={f.label}>
          {f.type === "textarea" ? <textarea id={`in-${f.id}`} className="input" value={v[f.id] ?? ""} onChange={(e) => setV({ ...v, [f.id]: e.target.value })} />
            : <input id={`in-${f.id}`} className="input" value={v[f.id] ?? ""} onChange={(e) => setV({ ...v, [f.id]: e.target.value })} />}
        </Field>))}</div>
      <ErrorLine error={error} />
      <button type="submit" className="btn-primary" disabled={busy}>{t("common.create")}</button>
    </form>
  );
}

/* ================= Library ================= */
export function LibraryScreen() {
  const { t } = useTranslation();
  const inv = useInvalidate("library");
  const up = useMutation({ mutationFn: (file: File) => A.library.upload(file), onSuccess: () => void inv() });
  const del = useMutation({ mutationFn: (id: string) => A.library.remove(id), onSuccess: () => void inv() });
  return <ListDetail<A.LibItem> title={t("nav.library")} qkey="library" path="/library" fetch={() => A.library.list()} listKey="items"
    render={(i) => <><b>{i.name}</b> <span className="muted">{i.folder} {i.mime}</span></>}
    create={<div className="card mb-3"><label htmlFor="lib-up" className="text-sm">{t("library.upload")}</label>
      <input id="lib-up" type="file" className="mt-1 block text-sm" onChange={(e) => { const f = e.target.files?.[0]; if (f) up.mutate(f); }} /><ErrorLine error={up.error ?? del.error} /></div>}
    detail={(i) => <div className="space-y-2"><Pre v={i} /><a className="btn btn-sm" href={A.library.contentUrl(i.id)} target="_blank" rel="noopener noreferrer">{t("common.open")}</a>
      <button type="button" className="btn btn-sm text-danger" onClick={() => { if (window.confirm(t("common.confirmDelete"))) del.mutate(i.id); }}>{t("common.delete")}</button></div>} />;
}

/* ================= Notifications screen ================= */
export function NotificationsScreen() {
  const { t } = useTranslation();
  const inv = useInvalidate("notifications");
  const q = useQuery({ queryKey: ["v1", "notifications"], queryFn: () => A.notifications.list(false, 100) });
  const act = useMutation({ mutationFn: (v: { id?: string; op: "read" | "del" | "all" }) => (v.op === "all" ? A.notifications.readAll() : v.op === "read" ? A.notifications.read(v.id!) : A.notifications.remove(v.id!)), onSuccess: () => void inv() });
  return (
    <Screen title={t("notify.title")} actions={<button type="button" className="btn" onClick={() => act.mutate({ op: "all" })}>{t("notify.readAll")}</button>}>
      <ErrorLine error={act.error} />
      <QueryState q={q} path="/notifications" isEmpty={nonEmpty} empty={t("notify.empty")}>
        {(d) => <ul className="space-y-2">{asList<A.Notification>(d, "notifications").map((n) => (
          <li key={n.id} className={`card p-2 text-sm ${n.read ? "opacity-70" : ""}`}><div className="flex flex-wrap gap-2"><b className="flex-1">{n.title}</b><StatusPill status={n.level} /></div>
            <p>{n.body}</p><p className="muted text-xs">{n.event} · {fmtWhen(n.created_at)}</p>
            <div className="mt-1 flex gap-1">{!n.read && <button type="button" className="btn btn-sm" onClick={() => act.mutate({ id: n.id, op: "read" })}>{t("notify.markRead")}</button>}
              <button type="button" className="btn btn-sm text-danger" onClick={() => act.mutate({ id: n.id, op: "del" })}>{t("common.delete")}</button></div></li>))}</ul>}
      </QueryState>
    </Screen>
  );
}

/* ================= Pages ================= */
export function PagesScreen() {
  const { t } = useTranslation();
  const inv = useInvalidate("pages");
  const create = useMutation({ mutationFn: (v: Record<string, string>) => A.pages.create(v.title ?? "", v.body ? [{ type: "markdown", text: v.body }] : []), onSuccess: () => void inv() });
  const share = useMutation({ mutationFn: (id: string) => A.pages.share(id) });
  return <ListDetail<A.Page> title={t("nav.pages")} qkey="pages" path="/pages" fetch={A.pages.list} listKey="pages"
    create={<Inline label={t("pages.new")} busy={create.isPending} error={create.error} onSubmit={(v) => create.mutate(v)} fields={[{ id: "title", label: t("common.title") }, { id: "body", label: t("pages.body"), type: "textarea" }]} />}
    detail={(p) => <div className="space-y-2"><h2 className="font-semibold">{p.title}</h2><p className="muted text-xs">v{p.version} · {fmtWhen(p.updated_at)}</p><Pre v={p.blocks} />
      <a className="btn btn-sm" href={A.pages.htmlUrl(p.id)} target="_blank" rel="noopener noreferrer">{t("common.open")}</a>
      <button type="button" className="btn btn-sm" onClick={() => share.mutate(p.id)}>{t("pages.share")}</button>{share.data && <Pre v={share.data} />}<ErrorLine error={share.error} /></div>} />;
}

/* ================= Box ================= */
export function BoxScreen() {
  const { t } = useTranslation();
  const [boxId, setBox] = useState("");
  const [sid, setSid] = useState("");
  const [cmd, setCmd] = useState("");
  const [out, setOut] = useState<unknown>(null);
  const mk = useMutation({ mutationFn: async () => { const b = await A.box.create(); const s = await A.box.session(b.id); setBox(b.id); setSid(String(s.session_id ?? s.id ?? "")); } });
  const run = useMutation({ mutationFn: () => A.box.run(boxId, sid, cmd), onSuccess: setOut });
  const files = useQuery({ queryKey: ["v1", "box", boxId, "files"], queryFn: () => A.box.files(boxId), enabled: !!boxId });
  return (
    <Screen title={t("nav.box")}>
      <ErrorLine error={mk.error ?? run.error} />
      {!boxId ? <button type="button" className="btn-primary" onClick={() => mk.mutate()} disabled={mk.isPending}>{t("box.create")}</button> : (
        <div className="grid gap-3 md:grid-cols-2">
          <form className="card space-y-2" onSubmit={(e) => { e.preventDefault(); run.mutate(); }}>
            <p className="muted text-xs">{boxId} / {sid}</p>
            <Field id="box-cmd" label={t("box.command")}><input id="box-cmd" className="input font-mono" value={cmd} onChange={(e) => setCmd(e.target.value)} /></Field>
            <div className="flex gap-2"><button type="submit" className="btn-primary">{t("common.run")}</button><button type="button" className="btn" onClick={() => void A.box.stop(boxId).then(() => setBox(""))}>{t("box.stop")}</button></div>
            {out !== null && <Pre v={out} />}
          </form>
          <div className="card"><h2 className="font-semibold">{t("box.files")}</h2><QueryState q={files} path="/box/{id}/files" isEmpty={nonEmpty}>{(d) => <ul className="text-sm">{asList<string>(d).map((f) => <li key={f}><code>{f}</code></li>)}</ul>}</QueryState></div>
        </div>
      )}
    </Screen>
  );
}

/* ================= Machines ================= */
export function MachinesScreen() {
  const { t } = useTranslation();
  const inv = useInvalidate("machines");
  const pairing = useMutation({ mutationFn: A.machines.pairing });
  const revoke = useMutation({ mutationFn: (id: string) => A.machines.revoke(id), onSuccess: () => void inv() });
  const action = useMutation({ mutationFn: (v: { id: string; action: string }) => A.machines.action(v.id, v.action) });
  return <ListDetail<A.Machine> title={t("nav.machines")} qkey="machines" path="/machines" fetch={A.machines.list} listKey="machines"
    render={(m) => <><b>{m.name}</b> <span className="muted">{m.platform}</span></>}
    create={<div className="card mb-3 space-y-2"><button type="button" className="btn-primary" onClick={() => pairing.mutate()}>{t("machines.pair")}</button>
      {pairing.data && <p className="text-sm">{t("machines.code")}: <code className="text-lg">{pairing.data.code}</code></p>}<ErrorLine error={pairing.error ?? revoke.error ?? action.error} /></div>}
    detail={(m) => <div className="space-y-2"><Pre v={m} />
      <button type="button" className="btn btn-sm" onClick={() => action.mutate({ id: m.id, action: "screenshot" })}>{t("machines.requestAction")}</button>
      {action.data && <p className="muted text-xs">{t("approvals.queued")}</p>}
      <button type="button" className="btn btn-sm text-danger" onClick={() => { if (window.confirm(t("machines.revokeConfirm"))) revoke.mutate(m.id); }}>{t("machines.revoke")}</button></div>} />;
}

/* ================= Comms ================= */
export function CommsScreen() {
  const { t } = useTranslation();
  const inv = useInvalidate("comms");
  const qc = useQueryClient();
  const create = useMutation({ mutationFn: (v: Record<string, string>) => A.comms.draft({ channel: v.channel || "email", to: v.to ?? "", subject: v.subject ?? "", body: v.body ?? "" }), onSuccess: () => void inv() });
  const send = useMutation({ mutationFn: (id: string) => A.comms.requestSend(id), onSuccess: () => { void inv(); void qc.invalidateQueries({ queryKey: ["v1", "approvals"] }); } });
  const inbox = useQuery({ queryKey: ["v1", "comms", "inbox"], queryFn: () => A.comms.inbox() });
  return (
    <>
      <ListDetail<A.Draft> title={t("nav.email")} qkey="comms" path="/comms/drafts" fetch={A.comms.drafts} listKey="drafts"
        render={(d) => <><b>{d.subject || "–"}</b> <span className="muted">→ {d.to}</span> {d.status && <StatusPill status={d.status} />}</>}
        create={<Inline label={t("comms.newDraft")} busy={create.isPending} error={create.error ?? send.error} onSubmit={(v) => create.mutate(v)}
          fields={[{ id: "channel", label: t("comms.channel") }, { id: "to", label: t("comms.to") }, { id: "subject", label: t("comms.subject") }, { id: "body", label: t("comms.body"), type: "textarea" }]} />}
        detail={(d) => <div className="space-y-2"><Pre v={d.body} /><button type="button" className="btn-primary btn-sm" onClick={() => send.mutate(d.id)}>{t("comms.requestSend")}</button>
          {send.isSuccess && <p className="muted text-xs" role="status">{t("approvals.queued")}</p>}</div>} />
      <section className="mx-auto max-w-5xl px-4 pb-6 md:px-6"><h2 className="mb-2 font-semibold">{t("comms.inbox")}</h2>
        <QueryState q={inbox} path="/comms/inbox" isEmpty={nonEmpty}>{(d) => <Pre v={d} />}</QueryState></section>
    </>
  );
}

/* ================= Voice ================= */
export function VoiceScreen() {
  const { t } = useTranslation();
  const q = useQuery({ queryKey: ["v1", "voice", "memos"], queryFn: A.voice.memos });
  const [text, setText] = useState("");
  const tts = useMutation({ mutationFn: () => A.voice.tts(text) });
  return (
    <Screen title={t("nav.voice")}>
      <form className="card mb-3 flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); if (text.trim()) tts.mutate(); }}>
        <label htmlFor="tts" className="sr-only">{t("voice.speak")}</label>
        <input id="tts" className="input flex-1" value={text} onChange={(e) => setText(e.target.value)} placeholder={t("voice.speak")} />
        <button type="submit" className="btn-primary">{t("voice.speak")}</button>
      </form>
      <ErrorLine error={tts.error} />{tts.isSuccess && <p className="muted text-sm" role="status">{t("common.saved")}</p>}
      <h2 className="mb-2 font-semibold">{t("voice.memos")}</h2>
      <QueryState q={q} path="/voice/memos" isEmpty={nonEmpty}>{(d) => <ul className="space-y-2">{asList<Record<string, unknown>>(d).map((m, i) => <li key={String(m.id ?? i)} className="card p-2 text-sm"><b>{String(m.title ?? m.id ?? "")}</b><p>{String(m.transcript ?? m.text ?? "")}</p></li>)}</ul>}</QueryState>
    </Screen>
  );
}

/* ================= Teammates ================= */
export function TeammatesScreen() {
  const { t } = useTranslation();
  const inv = useInvalidate("teammates");
  const create = useMutation({ mutationFn: (v: Record<string, string>) => A.teammates.createBot(v.name ?? "", v.instructions ?? ""), onSuccess: () => void inv() });
  const share = useMutation({ mutationFn: (v: { id: string; user: string }) => A.teammates.share(v.id, v.user), onSuccess: () => void inv() });
  const [user, setUser] = useState("");
  return <ListDetail<A.Bot> title={t("nav.rooms")} qkey="teammates" path="/teammates/bots" fetch={A.teammates.bots} listKey="bots"
    create={<Inline label={t("team.newBot")} busy={create.isPending} error={create.error ?? share.error} onSubmit={(v) => create.mutate(v)} fields={[{ id: "name", label: t("common.name") }, { id: "instructions", label: t("team.instructions"), type: "textarea" }]} />}
    detail={(b) => <div className="space-y-2"><Pre v={b} /><form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); share.mutate({ id: b.id, user }); setUser(""); }}>
      <label htmlFor="share-user" className="sr-only">{t("team.shareWith")}</label><input id="share-user" className="input flex-1" placeholder={t("team.shareWith")} value={user} onChange={(e) => setUser(e.target.value)} />
      <button type="submit" className="btn btn-sm">{t("pages.share")}</button></form></div>} />;
}

/* ================= Coding ================= */
export function CodingScreen() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [job, setJob] = useState<Record<string, unknown> | null>(null);
  const launch = useMutation({ mutationFn: (v: Record<string, string>) => A.coding.launch(v.repo ?? "", v.task ?? ""), onSuccess: setJob });
  const pr = useMutation({ mutationFn: (title: string) => A.coding.requestPr(String(job?.id), title), onSuccess: () => void qc.invalidateQueries({ queryKey: ["v1", "approvals"] }) });
  return (
    <Screen title={t("nav.coding")}>
      <Inline label={t("coding.launch")} busy={launch.isPending} error={launch.error ?? pr.error} onSubmit={(v) => launch.mutate(v)} fields={[{ id: "repo", label: t("coding.repo") }, { id: "task", label: t("coding.task"), type: "textarea" }]} />
      {job ? <div className="card space-y-2"><Pre v={job} /><button type="button" className="btn-primary btn-sm" onClick={() => pr.mutate(String(job.task ?? "TMI change"))}>{t("coding.requestPr")}</button>
        {pr.isSuccess && <p className="muted text-xs" role="status">{t("approvals.queued")}</p>}</div> : <Empty>{t("coding.noJob")}</Empty>}
    </Screen>
  );
}

/* ================= Commerce ================= */
export function CommerceScreen() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [cart] = useState(() => `cart_${Math.random().toString(36).slice(2, 10)}`);
  const res = useQuery({ queryKey: ["v1", "commerce", "search", q], queryFn: () => A.commerce.search(q), enabled: q.length > 1 });
  const add = useMutation({ mutationFn: (sku: string) => A.commerce.addItem(cart, sku) });
  const checkout = useMutation({ mutationFn: () => A.commerce.checkout(cart), onSuccess: () => void qc.invalidateQueries({ queryKey: ["v1", "approvals"] }) });
  return (
    <Screen title={t("nav.commerce")}>
      <label htmlFor="shop-q" className="sr-only">{t("common.search")}</label>
      <input id="shop-q" type="search" className="input mb-3" placeholder={t("common.search")} value={q} onChange={(e) => setQ(e.target.value)} />
      <ErrorLine error={add.error ?? checkout.error} />
      {q.length > 1 && <QueryState q={res} path="/commerce/search" isEmpty={nonEmpty}>{(d) => <ul className="space-y-2">{asList<A.Product>(d, "results").map((p) => (
        <li key={p.sku} className="card flex items-center gap-2 p-2 text-sm"><span className="flex-1">{p.title ?? p.name ?? p.sku}</span>{p.price !== undefined && <span>{fmtInr(p.price)}</span>}
          <button type="button" className="btn btn-sm" onClick={() => add.mutate(p.sku)}>{t("commerce.add")}</button></li>))}</ul>}</QueryState>}
      {add.data !== undefined && <div className="card mt-3 space-y-2"><h2 className="font-semibold">{t("commerce.cart")}</h2><Pre v={add.data} />
        <button type="button" className="btn-primary" onClick={() => checkout.mutate()}>{t("commerce.checkout")}</button><p className="muted text-xs">{t("commerce.needsApproval")}</p>
        {checkout.isSuccess && <p className="muted text-xs" role="status">{t("approvals.queued")}</p>}</div>}
    </Screen>
  );
}

/* ================= Account: auth + billing (secret fields masked) ================= */
export function AccountScreen() {
  const { t } = useTranslation();
  const me = useQuery({ queryKey: ["v1", "auth", "me"], queryFn: A.auth.me, retry: false });
  const plans = useQuery({ queryKey: ["v1", "billing", "plans"], queryFn: A.billing.plans });
  const pwRef = useRef<HTMLInputElement>(null);
  const newPwRef = useRef<HTMLInputElement>(null);
  const [email, setEmail] = useState("");
  const [newEmail, setNewEmail] = useState("");
  const [tokenName, setTokenName] = useState("");
  const [tokenShown, setTokenShown] = useState(false);
  const login = useMutation({ mutationFn: (pw: string) => A.auth.login(email, pw), onSuccess: () => void me.refetch() });
  const addUser = useMutation({ mutationFn: (pw: string) => A.auth.createUser(newEmail, pw), onSuccess: () => setNewEmail("") });
  // The created token is shown once via a DOM node, not kept in React state.
  const tokenOut = useRef<HTMLOutputElement>(null);
  const token = useMutation({
    mutationFn: () => A.auth.createToken(tokenName),
    onSuccess: (r) => { if (tokenOut.current) tokenOut.current.textContent = String(r.token ?? ""); setTokenShown(true); setTokenName(""); },
  });
  return (
    <Screen title={t("nav.account")}>
      <div className="grid gap-3 md:grid-cols-2">
        <div className="card"><h2 className="font-semibold">{t("account.me")}</h2>
          {me.isPending ? <p className="muted">{t("common.loading")}</p> : me.isError ? <ErrorLine error={me.error} /> : <dl className="text-sm"><dt className="muted">Email</dt><dd>{me.data.email}</dd><dt className="muted">{t("account.role")}</dt><dd>{me.data.role}</dd></dl>}</div>
        <form className="card space-y-2" onSubmit={(e) => { e.preventDefault(); login.mutate(takeSecret(pwRef.current)); }}>
          <h2 className="font-semibold">{t("account.login")}</h2>
          <Field id="li-email" label="Email"><input id="li-email" type="email" className="input" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
          <SecretInput ref={pwRef} id="li-pw" label={t("account.password")} required />
          <ErrorLine error={login.error} /><button type="submit" className="btn-primary" disabled={login.isPending}>{t("account.login")}</button>
        </form>
        <form className="card space-y-2" onSubmit={(e) => { e.preventDefault(); addUser.mutate(takeSecret(newPwRef.current)); }}>
          <h2 className="font-semibold">{t("account.newUser")}</h2>
          <Field id="nu-email" label="Email"><input id="nu-email" type="email" className="input" required value={newEmail} onChange={(e) => setNewEmail(e.target.value)} /></Field>
          <SecretInput ref={newPwRef} id="nu-pw" label={t("account.password")} required />
          <ErrorLine error={addUser.error} />{addUser.isSuccess && <p className="muted text-xs" role="status">{t("common.saved")}</p>}
          <button type="submit" className="btn-primary">{t("common.create")}</button>
        </form>
        <form className="card space-y-2" onSubmit={(e) => { e.preventDefault(); token.mutate(); }}>
          <h2 className="font-semibold">{t("account.tokens")}</h2>
          <Field id="tk-name" label={t("common.name")}><input id="tk-name" className="input" required value={tokenName} onChange={(e) => setTokenName(e.target.value)} /></Field>
          <button type="submit" className="btn-primary">{t("common.create")}</button><ErrorLine error={token.error} />
          <div hidden={!tokenShown}><p className="muted text-xs">{t("account.tokenOnce")}</p><output ref={tokenOut} className="block break-all rounded bg-glass p-2 font-mono text-xs" />
            <button type="button" className="btn btn-sm mt-1" onClick={() => { if (tokenOut.current) tokenOut.current.textContent = ""; setTokenShown(false); }}>{t("common.close")}</button></div>
        </form>
        <div className="card md:col-span-2"><h2 className="font-semibold">{t("account.plans")}</h2><QueryState q={plans} path="/billing/plans">{(d) => <Pre v={d} />}</QueryState>
          <p className="muted text-xs">{t("account.planNote")}</p></div>
      </div>
    </Screen>
  );
}
