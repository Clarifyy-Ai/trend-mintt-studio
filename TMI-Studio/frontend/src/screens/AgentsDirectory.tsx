/** AI teammates directory (orchestrator agents): browse built-ins, create / edit / delete custom agents. */
import { useState, type FormEvent } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router-dom";
import { api } from "../api/adapter";
import { orch, useOrchestrator, type AgentInput, type OrchAgent } from "../api/orchestrator";
import { Avatar, DisabledHint, EmptyState, ErrorLine, Loading, Screen, Segmented, Skeleton, fmtUsd } from "../components/common";
import { DataTable } from "../components/DataTable";
import { Icon } from "../components/Icon";
import { useUi } from "../state/ui";

const COLORS = ["#2563eb", "#7c3aed", "#db2777", "#ea580c", "#0d9488", "#16a34a", "#ca8a04", "#0891b2", "#4f46e5", "#be123c"];

function AgentForm({ initial, onClose }: { initial: OrchAgent | null; onClose: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const tools = useQuery({ queryKey: ["orch", "tools"], queryFn: orch.tools, staleTime: 60000 });
  const [picked, setPicked] = useState<string[]>(initial?.tools ?? []);
  const [color, setColor] = useState(initial?.color ?? COLORS[0]!);
  const save = useMutation({
    mutationFn: (b: AgentInput) => (initial ? orch.updateAgent(initial.id, b) : orch.createAgent(b)),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["orch", "agents"] }); onClose(); },
  });
  const onSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const s = (k: string) => String(f.get(k) ?? "").trim();
    save.mutate({
      name: s("name"), role: s("role") || undefined, description: s("description"), instructions: s("instructions"), avatar: s("avatar") || undefined,
      color, model: s("model") || "auto", memory_scope: s("memory_scope") || "shared", budget_usd: Number(s("budget_usd") || 0),
      max_steps: Number(s("max_steps") || 8), tools: picked,
    });
  };
  return (
    <form onSubmit={onSubmit} className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-[80px_1fr]">
        <label className="text-sm">{t("ui.avatar")}<input name="avatar" className="input mt-1 text-center text-lg" maxLength={4} defaultValue={initial?.avatar ?? "🤖"} /></label>
        <label className="text-sm">{t("common.name")}<input name="name" required className="input mt-1" defaultValue={initial?.name ?? ""} /></label>
      </div>
      <fieldset>
        <legend className="mb-1 text-sm">{t("ui.color")}</legend>
        <div className="flex flex-wrap gap-1.5">
          {COLORS.map((c) => <button key={c} type="button" aria-label={c} aria-pressed={color === c} onClick={() => setColor(c)}
            className={`h-7 w-7 rounded-full ${color === c ? "ring-2 ring-offset-2 ring-offset-[var(--bg-2)]" : ""}`} style={{ background: c, ["--tw-ring-color" as string]: "var(--accent)" }} />)}
        </div>
      </fieldset>
      <label className="block text-sm">{t("ui.role")}<input name="role" className="input mt-1" defaultValue={initial?.role ?? ""} placeholder="research, writer, analyst…" /></label>
      <label className="block text-sm">{t("common.description")}<input name="description" className="input mt-1" defaultValue={initial?.description ?? ""} /></label>
      <label className="block text-sm">{t("ui.instructions")}<textarea name="instructions" rows={5} className="input mt-1" defaultValue={initial?.instructions ?? ""} /></label>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="text-sm">{t("ui.model")}
          <input name="model" className="input mt-1" list="model-hints" defaultValue={initial?.model ?? "auto"} />
          <datalist id="model-hints"><option value="auto" /><option value="local" /><option value="ollama" /><option value="openai" /><option value="gemini" /><option value="anthropic" /></datalist>
        </label>
        <label className="text-sm">{t("ui.memoryScope")}
          <select name="memory_scope" className="input mt-1" defaultValue={initial?.memory_scope ?? "shared"}>
            <option value="shared">{t("ui.ms_shared")}</option><option value="agent">{t("ui.ms_agent")}</option><option value="none">{t("ui.ms_none")}</option>
          </select>
        </label>
        <label className="text-sm">{t("ui.budget")}<input name="budget_usd" type="number" min={0} step="0.01" className="input mt-1" defaultValue={initial?.budget_usd ?? 0} /></label>
        <label className="text-sm">{t("ui.maxSteps")}<input name="max_steps" type="number" min={1} max={30} className="input mt-1" defaultValue={initial?.max_steps ?? 8} /></label>
      </div>
      <fieldset>
        <legend className="mb-1 text-sm">{t("ui.tools")} <span className="muted text-xs">({picked.length})</span></legend>
        {tools.isPending ? <Loading /> : tools.isError ? <ErrorLine error={tools.error} /> : (
          <div className="grid max-h-48 gap-1 overflow-y-auto rounded-lg border border-line p-2 sm:grid-cols-2">
            {(tools.data ?? []).map((tl) => (
              <label key={tl.name} className="flex items-start gap-2 rounded px-1 py-0.5 text-xs hover:bg-[var(--hover)]" title={tl.description}>
                <input type="checkbox" className="mt-0.5" checked={picked.includes(tl.name)} onChange={(e) => setPicked((p) => (e.target.checked ? [...p, tl.name] : p.filter((x) => x !== tl.name)))} />
                <span><code>{tl.name}</code>{tl.description && <span className="muted block">{tl.description}</span>}</span>
              </label>
            ))}
          </div>
        )}
      </fieldset>
      <p className="muted text-xs">{t("ui.agentSafety")}</p>
      <ErrorLine error={save.error} />
      <div className="flex justify-end gap-2">
        <button type="button" className="btn" onClick={onClose}>{t("common.cancel")}</button>
        <button type="submit" className="btn-primary" disabled={save.isPending}>{t("common.save")}</button>
      </div>
    </form>
  );
}

function AgentActions({ a, onEdit }: { a: OrchAgent; onEdit: () => void }) {
  const { t } = useTranslation();
  const nav = useNavigate();
  const qc = useQueryClient();
  const { setTaskAgent, setChatMode } = useUi();
  const del = useMutation({ mutationFn: () => orch.deleteAgent(a.id), onSuccess: () => void qc.invalidateQueries({ queryKey: ["orch", "agents"] }) });
  return (
    <div className="flex flex-wrap justify-end gap-1.5">
      <button type="button" className="btn btn-sm" onClick={() => { setTaskAgent(a.id); setChatMode("task"); nav("/chat"); }}><Icon name="chat" size={13} />{t("ui.assignTask")}</button>
      <button type="button" className="btn btn-sm" onClick={onEdit} aria-label={`${a.builtin ? t("common.details") : t("ui.edit")}: ${a.name}`}><Icon name={a.builtin ? "info" : "edit"} size={13} />{a.builtin ? t("common.details") : t("ui.edit")}</button>
      {!a.builtin && <button type="button" className="btn-danger btn-sm" disabled={del.isPending} aria-label={`${t("common.delete")}: ${a.name}`} onClick={() => { if (window.confirm(t("common.confirmDelete"))) del.mutate(); }}><Icon name="trash" size={13} /></button>}
      <ErrorLine error={del.error} />
    </div>
  );
}

function BuiltinDetails({ a }: { a: OrchAgent }) {
  const { t } = useTranslation();
  return (
    <div className="space-y-2 text-sm">
      <p>{a.description}</p>
      {a.instructions && <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-lg bg-glass p-2 text-xs">{a.instructions}</pre>}
      <p><b>{t("ui.tools")}:</b> {(a.tools ?? []).join(", ") || t("ui.noTools")}</p>
      <p><b>{t("ui.permissions")}:</b> {(a.permissions ?? []).join(", ") || "–"}</p>
      <p><b>{t("ui.memoryScope")}:</b> {a.memory_scope} · <b>{t("ui.maxSteps")}:</b> {a.max_steps}</p>
      <p className="muted text-xs">{t("ui.builtinReadOnly")}</p>
    </div>
  );
}

/** Chat personas (/api/agents) used when the orchestrator is not mounted. */
function LegacyAgents() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const a = useQuery({ queryKey: ["agents"], queryFn: api.agents.list });
  const sel = useMutation({ mutationFn: api.agents.select, onSuccess: () => { useUi.getState().setConversation(null); void qc.invalidateQueries(); } });
  if (a.isPending) return <Skeleton lines={3} />;
  if (a.isError) return <ErrorLine error={a.error} />;
  return (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
      {a.data.agents.map((x) => (
        <article key={x.id} className="card flex items-center gap-3">
          <Avatar name={x.name} size={40} />
          <div className="min-w-0 flex-1"><p className="font-semibold">{x.name}</p><p className="muted truncate text-xs">{x.provider}{x.model ? ` · ${x.model}` : ""}</p></div>
          {a.data.active === x.id ? <span className="badge accent-text">{t("ui.active")}</span>
            : <button type="button" className="btn btn-sm" onClick={() => sel.mutate(x.id)}>{t("ui.useForChat")}</button>}
        </article>
      ))}
    </div>
  );
}

export default function AgentsDirectory() {
  const { t } = useTranslation();
  const o = useOrchestrator();
  const [editing, setEditing] = useState<OrchAgent | "new" | null>(null);
  const [kind, setKind] = useState<"all" | "builtin" | "custom">("all");
  const [q, setQ] = useState("");
  const list = o.agents.filter((a) => (kind === "all" || (kind === "builtin") === a.builtin) && (!q || `${a.name} ${a.role} ${a.description}`.toLowerCase().includes(q.toLowerCase())));
  const ed = editing === "new" ? null : editing;
  return (
    <Screen wide title={t("nav.agents")} subtitle={t("ui.agentsSubtitle")}
      actions={o.available ? <button type="button" className="btn-primary" onClick={() => setEditing("new")}><Icon name="plus" size={15} />{t("ui.newAgent")}</button>
        : <DisabledHint icon="plus" label={t("ui.newAgent")} reason={t("ui.orchMissing")} />}>
      {o.loading && <Skeleton lines={4} />}
      {o.missing && (
        <>
          <div className="card mb-4 flex items-start gap-3 !border-[var(--warn)]" role="status">
            <Icon name="info" className="mt-0.5" />
            <p className="text-sm">{t("ui.orchMissingAgents")}</p>
          </div>
          <h2 className="mb-2 font-semibold">{t("ui.chatPersonas")}</h2>
          <LegacyAgents />
        </>
      )}
      <ErrorLine error={o.error} />
      {o.available && (
        <>
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <Segmented label={t("ui.filter")} value={kind} onChange={setKind} options={[{ value: "all", label: t("ui.f_all") }, { value: "builtin", label: t("ui.builtin") }, { value: "custom", label: t("ui.custom") }]} />
            <label className="sr-only" htmlFor="agent-q">{t("common.search")}</label>
            <input id="agent-q" type="search" className="input max-w-xs" placeholder={t("common.search")} value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          <DataTable label={t("nav.agents")} rows={list} rowKey={(a) => a.id} pageSize={20} initialSort={{ key: "name", dir: "asc" }} onRowClick={(a) => setEditing(a)}
            empty={<EmptyState icon="agents" title={t("ui.noAgents")} action={<button type="button" className="btn-primary" onClick={() => setEditing("new")}>{t("ui.newAgent")}</button>} />}
            columns={[
              { key: "name", header: t("common.name"), sort: (a) => a.name.toLowerCase(), cell: (a) => (
                <span className="flex items-center gap-3"><Avatar name={a.name} emoji={a.avatar} color={a.color} size={30} />
                  <span className="min-w-0"><span className="block font-medium">{a.name}</span><span className="block max-w-[360px] truncate text-[12px] text-[var(--muted)]">{a.description || a.role}</span></span></span>) },
              { key: "role", header: t("dash.role"), hide: "lg", sort: (a) => a.role ?? "", cell: (a) => <span className="text-[var(--muted)]">{a.role || "–"}</span> },
              { key: "type", header: t("dash.type"), sort: (a) => (a.builtin ? 0 : 1), cell: (a) => <span className="badge">{a.builtin ? t("ui.builtin") : t("ui.custom")}</span> },
              { key: "model", header: t("ui.model"), hide: "md", sort: (a) => a.model ?? "auto", cell: (a) => <code className="text-[12px]">{a.model ?? "auto"}</code> },
              { key: "tools", header: t("ui.tools"), align: "right", hide: "md", sort: (a) => (a.tools ?? []).length, cell: (a) => (a.tools ?? []).length },
              { key: "budget", header: t("ui.budget"), align: "right", hide: "lg", sort: (a) => a.budget_usd ?? 0, cell: (a) => fmtUsd(a.budget_usd ?? 0, 2) },
              { key: "act", header: <span className="sr-only">{t("common.actions", { defaultValue: "Actions" })}</span>, align: "right", cell: (a) => <AgentActions a={a} onEdit={() => setEditing(a)} /> },
            ]} />
        </>
      )}
      <Dialog.Root open={editing !== null} onOpenChange={(v) => { if (!v) setEditing(null); }}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-40 bg-black/50" />
          <Dialog.Content className="fixed left-1/2 top-1/2 z-50 max-h-[90vh] w-[min(620px,calc(100vw-24px))] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-tm border border-line bg-bg2 p-5 shadow-tm" aria-describedby={undefined}>
            <Dialog.Title className="mb-4 flex items-center gap-3 text-lg font-bold">
              {ed && <Avatar name={ed.name} emoji={ed.avatar} color={ed.color} />}
              {editing === "new" ? t("ui.newAgent") : ed?.name}
            </Dialog.Title>
            {ed?.builtin ? <><BuiltinDetails a={ed} /><Dialog.Close className="btn mt-4 w-full">{t("common.close")}</Dialog.Close></>
              : editing !== null && <AgentForm initial={ed} onClose={() => setEditing(null)} />}
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </Screen>
  );
}
