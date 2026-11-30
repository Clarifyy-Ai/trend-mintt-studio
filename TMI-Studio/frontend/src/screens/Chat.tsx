import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api, isTerminal, streamRun, type StreamHandle } from "../api/adapter";
import { orch, useOrchestrator } from "../api/orchestrator";
import type { Approval, ChatMessage, RunEvent } from "../api/types";
import { ApprovalCard, MediaCard, PendingCard, ToolStepChip } from "../components/cards";
import { Avatar, ErrorLine, Markdown, Segmented } from "../components/common";
import { BrandLockup } from "../components/Brand";
import { Icon } from "../components/Icon";
import { initialRun, isMockText, runReducer, type LiveRun } from "../state/chatReducer";
import { useActivity, useUi } from "../state/ui";
import { TaskInlineCard } from "./TaskCenter";

type LiveItem =
  | { id: string; kind: "user"; text: string; files?: string[] }
  | { id: string; kind: "pre-approval"; text: string; approval: Approval }
  | { id: string; kind: "run"; run: LiveRun }
  | { id: string; kind: "job"; jobId: string }
  | { id: string; kind: "task"; taskId: string }
  | { id: string; kind: "suggest"; text: string; reasons: string[] }
  | { id: string; kind: "error"; message: string };

/** Hands-free voice mode (/static/voice_mode.js, loaded by index.html) observes runs through these hooks. */
type VoiceHook = Record<string, ((...a: unknown[]) => void) | undefined>;
const vhook = (name: string, ...args: unknown[]) => {
  try { (window as unknown as { TMIVoiceHook?: VoiceHook }).TMIVoiceHook?.[name]?.(...args); } catch (e) { console.error(e); }
};

let seq = 0;
const nextId = () => `li${++seq}`;

function MockBadge() {
  const { t } = useTranslation();
  return <span className="badge-mock ml-2" title={t("chat.mockHint")} aria-label={t("chat.mockHint")}>{t("chat.mock")}</span>;
}

function Bubble({ role, mock, children }: { role: "user" | "assistant"; mock?: boolean; children: React.ReactNode }) {
  const { t } = useTranslation();
  const user = role === "user";
  if (user) {
    return (
      <article className="flex justify-end" aria-label={t("chat.you")}>
        <div className="max-w-[min(680px,88%)] rounded-2xl rounded-br-md bg-user px-4 py-2.5">{children}</div>
      </article>
    );
  }
  return (
    <article className="flex gap-3" aria-label={t("chat.assistant")}>
      <span className="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-full text-ink" style={{ background: "linear-gradient(135deg,var(--accent),var(--accent-2))" }} aria-hidden="true">
        <Icon name="sparkle" size={16} />
      </span>
      <div className="min-w-0 max-w-[min(760px,100%)] flex-1">
        <div className="muted mb-0.5 text-xs font-semibold">{t("chat.assistant")}{mock && <MockBadge />}</div>
        {children}
      </div>
    </article>
  );
}

function Thinking({ label }: { label: string }) {
  return <p className="muted flex items-center gap-2 text-sm" role="status"><span className="thinking flex gap-1" aria-hidden="true"><span /><span /><span /></span>{label}</p>;
}

function HistoryMessage({ m }: { m: ChatMessage }) {
  if (m.role !== "user" && m.role !== "assistant") return null;
  const mock = Boolean(m.mock) || (m.role === "assistant" && isMockText(m.content));
  return <Bubble role={m.role} mock={mock}>{m.role === "user" ? <p className="whitespace-pre-wrap">{m.content}</p> : <Markdown text={m.content} />}</Bubble>;
}

function RunBubble({ run, onStop, onDecide }: { run: LiveRun; onStop: () => void; onDecide: (d: "approve" | "deny", v?: string) => Promise<unknown> }) {
  const { t } = useTranslation();
  const live = !run.done && !isTerminal(run.status);
  return (
    <Bubble role="assistant">
      <div aria-live="polite" aria-busy={live}>
        {run.steps.map((s) => <ToolStepChip key={s.index} step={s} />)}
        {run.pending && <PendingCard pending={run.pending} onDecide={onDecide} />}
        {live && !run.pending && !run.text && <Thinking label={t("ui.thinking")} />}
        {run.final !== null ? <Markdown text={run.final} /> : run.text ? <Markdown text={run.text} streaming={live} /> : null}
        {run.status === "cancelled" && <p className="muted text-sm">{t("chat.stopped")}</p>}
        {run.error && <p role="alert" className="text-sm text-danger">{t("chat.errorPrefix", { message: run.error })}</p>}
        {run.notice && <p className="muted text-xs">{t("chat.notice")}: {run.notice}</p>}
        <MediaCard urls={run.media} />
      </div>
      {live && <button type="button" className="btn btn-sm mt-2" onClick={onStop}><Icon name="stop" size={12} />{t("chat.stop")}</button>}
    </Bubble>
  );
}

/** Mirror chat-run tool steps into the Computer panel activity log. */
function feedRun(run: LiveRun) {
  const act = useActivity.getState();
  run.steps.forEach((s) => {
    if (!s) return;
    act.push({ key: `run:${run.runId}:${s.index}`, source: "run", sourceId: run.runId, tool: s.name, status: String(s.status), detail: s.result || s.args, media: s.media ?? [] });
  });
  act.setRunLive(run.runId, !run.done && !isTerminal(run.status));
}

const STARTERS = ["ui.s1", "ui.s2", "ui.s3", "ui.s4"];

export default function Chat() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const conv = useUi((s) => s.activeConversation);
  const { chatMode, setChatMode, taskAgent, setTaskAgent, openTask } = useUi();
  const o = useOrchestrator();
  const [items, setItems] = useState<LiveItem[]>([]);
  const [text, setText] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [uploading, setUploading] = useState<string[]>([]);
  const [attached, setAttached] = useState<string[]>([]);
  const streams = useRef<StreamHandle[]>([]);
  const bottom = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const history = useQuery({ queryKey: ["messages", conv], queryFn: () => api.conversations.messages(conv!), enabled: !!conv });
  const convTasks = useQuery({
    queryKey: ["orch", "tasks", "conv", conv],
    queryFn: () => orch.tasks("", 50).then((ts) => ts.filter((x) => x.conv_id === conv)),
    enabled: !!conv && o.available,
  });

  useEffect(() => {
    setItems([]);
    setAttached([]);
    return () => { streams.current.forEach((s) => s.close()); streams.current = []; };
  }, [conv]);
  useEffect(() => { bottom.current?.scrollIntoView?.({ block: "end" }); }, [items, history.data]);
  useEffect(() => { if (chatMode === "task" && !o.available && !o.loading) setChatMode("chat"); }, [chatMode, o.available, o.loading, setChatMode]);

  const updateRun = useCallback((runId: string, ev: RunEvent) => {
    setItems((cur) => cur.map((it) => {
      if (it.kind !== "run" || it.run.runId !== runId) return it;
      const run = runReducer(it.run, ev);
      feedRun(run);
      return { ...it, run };
    }));
    if (ev.type === "done") {
      void qc.invalidateQueries({ queryKey: ["conversations"] });
      void qc.invalidateQueries({ queryKey: ["jobs"] });
      void qc.invalidateQueries({ queryKey: ["media", "screenshots"] });
    }
  }, [qc]);

  const startRun = useCallback((runId: string) => {
    setItems((cur) => [...cur, { id: nextId(), kind: "run", run: initialRun(runId) }]);
    useActivity.getState().setRunLive(runId, true);
    vhook("run", runId);
    streams.current.push(streamRun(runId, (ev) => updateRun(runId, ev)));
  }, [updateRun]);

  const waitJob = useCallback(async (jobId: string, itemId: string) => {
    vhook("run", `job:${jobId}`);
    let failed = "";
    for (let i = 0; i < 1800; i++) {
      const j = await api.jobs.get(jobId);
      if (["done", "error", "failed", "cancelled", "interrupted"].includes(j.status)) {
        if (j.status !== "done") failed = `${j.status}${j.error ? `: ${j.error}` : ""}`;
        if (j.status !== "done") setItems((cur) => [...cur, { id: nextId(), kind: "error", message: `${j.status}${j.error ? `: ${j.error}` : ""}` }]);
        break;
      }
      await new Promise((r) => setTimeout(r, i < 20 ? 300 : 1000));
    }
    await qc.invalidateQueries({ queryKey: ["messages", conv] });
    setItems((cur) => cur.filter((it) => it.id !== itemId && it.kind !== "user"));
    let reply = failed ? `Error: ${failed}` : "";
    if (!failed && conv) {
      try { const ms = await api.conversations.messages(conv); reply = [...ms].reverse().find((m) => m.role === "assistant")?.content ?? ""; } catch { /* spoken reply is best-effort */ }
    }
    vhook("done", `job:${jobId}`, reply);
    void qc.invalidateQueries({ queryKey: ["conversations"] });
  }, [qc, conv]);

  const startTask = useCallback(async (msg: string, force = false) => {
    if (!conv) return;
    const tk = await orch.create({ request: msg, conv_id: conv, mode: taskAgent ? "single" : force ? "orchestrate" : "auto", agent_id: taskAgent ?? undefined });
    setItems((cur) => [...cur, { id: nextId(), kind: "task", taskId: tk.id }]);
    useActivity.getState().setTaskLive(tk.id, true);
    openTask(tk.id);
    void qc.invalidateQueries({ queryKey: ["orch", "tasks"] });
  }, [conv, taskAgent, openTask, qc]);

  const send = useCallback(async (msg: string, approvalId = "", echo = true) => {
    if (!conv) return;
    setErr(null);
    setBusy(true);
    try {
      if (echo) setItems((cur) => [...cur, { id: nextId(), kind: "user", text: msg, files: attached }]);
      setAttached([]);
      if (useUi.getState().chatMode === "task") { await startTask(msg); return; }
      // Escalation: the orchestrator decides whether this needs an agent team. Slash commands and
      // approval re-sends always go straight to the single-agent Auto flow.
      if (o.available && !approvalId && !msg.startsWith("/")) {
        const rt = await orch.route(msg, conv, true).catch(() => null);
        if (rt && rt.mode === "orchestrator" && rt.task) {
          const tk = rt.task;
          setItems((cur) => [...cur, { id: nextId(), kind: "task", taskId: tk.id }]);
          useActivity.getState().setTaskLive(tk.id, true);
          void qc.invalidateQueries({ queryKey: ["orch", "tasks"] });
          return;
        }
      }
      const r = await api.conversations.send(conv, msg, approvalId);
      if (r.status === "approval_required") {
        setItems((cur) => [...cur, { id: nextId(), kind: "pre-approval", text: msg, approval: r.approval }]);
      } else if (r.run_id) {
        startRun(r.run_id);
      } else if (r.job_id) {
        const id = nextId();
        setItems((cur) => [...cur, { id, kind: "job", jobId: r.job_id! }]);
        void waitJob(r.job_id, id).catch(setErr);
      }
    } catch (e) {
      setErr(e);
    } finally {
      setBusy(false);
    }
  }, [conv, startRun, waitJob, startTask, attached, o.available, qc]);

  const decidePre = async (item: Extract<LiveItem, { kind: "pre-approval" }>, d: "approve" | "deny") => {
    await api.approvals.decide(item.approval.id, d);
    setItems((cur) => cur.filter((it) => it.id !== item.id));
    if (d === "approve") await send(item.text, item.approval.id, false);
  };

  // Voice mode: report pending approvals / finished runs / pre-run spend cards, and accept spoken messages.
  const voiceSeen = useRef(new Map<string, string>());
  useEffect(() => {
    const seen = voiceSeen.current;
    const live = new Set<string>();
    for (const it of items) {
      if (it.kind === "run") {
        const r = it.run;
        const key = r.done || isTerminal(r.status) ? "done" : JSON.stringify(r.pending);
        if (seen.get(it.id) === key) continue;
        seen.set(it.id, key);
        if (key === "done") vhook("done", r.runId, r.error ? `Error: ${r.error}` : (r.final ?? r.text));
        else vhook("pending", r.runId, r.pending, (d: "approve" | "deny") => api.runs.resolve(r.runId, d));
      } else if (it.kind === "pre-approval") {
        live.add(it.approval.id);
        if (!seen.has(it.id)) { seen.set(it.id, "card"); vhook("card", it.approval, (d: "approve" | "deny") => decidePreRef.current(it, d)); }
      }
    }
    for (const [k, v] of seen) if (v.startsWith("card:") && !live.has(v.slice(5))) { vhook("cardGone", v.slice(5)); seen.delete(k); }
    for (const it of items) if (it.kind === "pre-approval") seen.set(it.id, "card:" + it.approval.id);
  }, [items]);
  const decidePreRef = useRef(decidePre);
  decidePreRef.current = decidePre;
  useEffect(() => {
    (window as unknown as { TMIApp?: unknown }).TMIApp = { sendVoice: (m: string) => send(m), busy: () => busy, toast: () => undefined };
  }, [send, busy]);

  const onSubmit = () => {
    const msg = text.trim();
    if (!msg || busy) return;
    setText("");
    void send(msg);
  };

  const onAttach = async (files: FileList | null) => {
    if (!files || !conv) return;
    for (const f of Array.from(files)) {
      setUploading((u) => [...u, f.name]);
      try { await api.conversations.attach(conv, f); setAttached((a) => [...a, f.name]); }
      catch (e) { setErr(e); }
      finally { setUploading((u) => u.filter((x) => x !== f.name)); }
    }
  };

  // Auto-grow composer.
  useEffect(() => { const el = inputRef.current; if (el) { el.style.height = "auto"; el.style.height = `${Math.min(el.scrollHeight, 220)}px`; } }, [text]);

  if (!conv) return <div className="grid h-full place-items-center p-6 text-center"><p className="muted">{t("chat.selectChat")}</p></div>;

  const agent = o.agents.find((a) => a.id === taskAgent);
  const shownTaskIds = new Set(items.filter((i) => i.kind === "task").map((i) => (i as { taskId: string }).taskId));
  const pastTasks = (convTasks.data ?? []).filter((x) => !shownTaskIds.has(x.id)).reverse();
  const empty = !history.data?.length && !items.length && !pastTasks.length;
  const orchTitle = o.missing ? t("ui.orchMissing") : undefined;

  return (
    <div className="flex h-full flex-col">
      <div className="flex-1 overflow-y-auto" role="log" aria-label={t("nav.chat")}>
        <div className="mx-auto w-full max-w-3xl space-y-5 px-4 py-6">
          {empty && (
            <div className="mx-auto mt-[8vh] max-w-xl text-center">
              {agent ? <div className="mb-3 flex justify-center"><Avatar name={agent.name} emoji={agent.avatar} color={agent.color} size={56} /></div>
                : <div className="mb-5 flex justify-center"><BrandLockup width={168} /></div>}
              <h1 className="text-2xl font-bold tracking-tight">{agent ? t("ui.talkTo", { name: agent.name }) : t("chat.emptyTitle")}</h1>
              <p className="muted mt-2">{agent?.description ?? t("chat.emptyBody")}</p>
              <div className="mt-6 grid gap-2 sm:grid-cols-2">
                {STARTERS.map((k) => (
                  <button key={k} type="button" className="card-hover !p-3 text-left text-sm" onClick={() => { setText(t(k)); inputRef.current?.focus(); }}>{t(k)}</button>
                ))}
              </div>
            </div>
          )}
          {history.data?.map((m, i) => <HistoryMessage key={m.id ?? i} m={m} />)}
          {pastTasks.map((x) => (
            <div key={x.id} className="space-y-5">
              <Bubble role="user"><p className="whitespace-pre-wrap">{x.request}</p></Bubble>
              <Bubble role="assistant"><TaskInlineCard id={x.id} /></Bubble>
            </div>
          ))}
          {items.map((it) => {
            switch (it.kind) {
              case "user": return (
                <Bubble key={it.id} role="user">
                  <p className="whitespace-pre-wrap">{it.text}</p>
                  {!!it.files?.length && <div className="mt-1 flex flex-wrap gap-1">{it.files.map((f) => <span key={f} className="chip"><Icon name="paperclip" size={11} />{f}</span>)}</div>}
                </Bubble>
              );
              case "pre-approval": return <Bubble key={it.id} role="assistant"><ApprovalCard approval={it.approval} onDecide={(d) => decidePre(it, d)} /></Bubble>;
              case "run": return <RunBubble key={it.id} run={it.run} onStop={() => void api.runs.cancel(it.run.runId).catch(setErr)} onDecide={(d, v) => api.runs.resolve(it.run.runId, d, v)} />;
              case "job": return <Bubble key={it.id} role="assistant"><Thinking label={t("ui.thinking")} /></Bubble>;
              case "task": return <Bubble key={it.id} role="assistant"><TaskInlineCard id={it.taskId} /></Bubble>;
              case "suggest": return (
                <div key={it.id} className="ml-11 flex flex-wrap items-center gap-2 rounded-xl border border-dashed border-line px-3 py-2 text-sm">
                  <Icon name="agents" size={15} className="accent-text" />
                  <span className="flex-1">{t("ui.suggestTeam")}</span>
                  <button type="button" className="btn-primary btn-sm" onClick={() => { setItems((c) => c.filter((x) => x.id !== it.id)); void startTask(it.text, true).catch(setErr); }}>{t("ui.runAsTask")}</button>
                  <button type="button" className="btn-ghost text-xs" onClick={() => setItems((c) => c.filter((x) => x.id !== it.id))}>{t("ui.dismiss")}</button>
                </div>
              );
              case "error": return <Bubble key={it.id} role="assistant"><p role="alert" className="text-danger">{t("chat.errorPrefix", { message: it.message })}</p></Bubble>;
              default: return null;
            }
          })}
          <div ref={bottom} />
        </div>
      </div>
      <form className="px-3 pb-3 pt-1 md:px-4" onSubmit={(e) => { e.preventDefault(); onSubmit(); }}>
        <div className="mx-auto w-full max-w-3xl">
          <ErrorLine error={err} />
          <div className="rounded-2xl border border-line bg-bg2 p-2 shadow-tm focus-within:border-accent">
            {(attached.length > 0 || uploading.length > 0) && (
              <div className="flex flex-wrap gap-1 px-1 pb-1">
                {attached.map((f) => <span key={f} className="chip"><Icon name="paperclip" size={11} />{f}</span>)}
                {uploading.map((f) => <span key={f} className="chip"><span className="spinner !h-3 !w-3" />{f}</span>)}
              </div>
            )}
            {chatMode === "task" && (
              <div className="flex items-center gap-2 px-1 pb-1 text-xs">
                {agent ? <Avatar name={agent.name} emoji={agent.avatar} color={agent.color} size={20} /> : <Icon name="agents" size={14} className="accent-text" />}
                <span className="muted">{agent ? t("ui.taskFor", { name: agent.name }) : t("ui.taskAuto")}</span>
                {agent && <button type="button" className="btn-ghost !px-1 text-xs" onClick={() => setTaskAgent(null)} aria-label={t("ui.clearAgent")}><Icon name="close" size={12} /></button>}
              </div>
            )}
            <label htmlFor="composer" className="sr-only">{t("chat.placeholder")}</label>
            <textarea id="composer" ref={inputRef} className="max-h-[220px] min-h-[44px] w-full resize-none bg-transparent px-2 py-2 text-[15px] outline-none focus-visible:outline-none" rows={1}
              placeholder={chatMode === "task" ? t("ui.taskPlaceholder") : t("chat.placeholder")} value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); onSubmit(); } }} />
            <div className="flex flex-wrap items-center gap-1.5">
              <input ref={fileRef} type="file" multiple className="hidden" onChange={(e) => { void onAttach(e.target.files); e.target.value = ""; }} aria-hidden="true" tabIndex={-1} />
              <button type="button" className="icon-btn" aria-label={t("chat.attach")} title={t("chat.attach")} onClick={() => fileRef.current?.click()}><Icon name="paperclip" /></button>
              <Segmented label={t("ui.mode")} value={chatMode} onChange={setChatMode} options={[
                { value: "chat", label: t("ui.modeChat"), icon: "chat" },
                { value: "task", label: t("ui.modeTask"), icon: "agents", disabled: !o.available, title: orchTitle ?? t("ui.modeTaskHint") },
              ]} />
              <span className="flex-1" />
              <button type="button" id="voiceModeBtn" className="btn vm-toggle" aria-pressed="false" title="Hands-free voice mode (Ctrl+Space = push to talk)">
                <Icon name="mic" size={15} /><span className="hidden sm:inline">{t("ui.voice")}</span>
              </button>
              <button type="submit" className="btn-primary !rounded-full !px-3" disabled={busy || !text.trim()} aria-label={t("chat.send")}>
                {busy ? <span className="spinner" aria-hidden="true" /> : <Icon name="send" size={16} />}<span className="hidden sm:inline">{t("chat.send")}</span>
              </button>
            </div>
          </div>
          <p className="muted mt-1.5 text-center text-[11px]">{t("ui.composerHint")}</p>
        </div>
      </form>
    </div>
  );
}
