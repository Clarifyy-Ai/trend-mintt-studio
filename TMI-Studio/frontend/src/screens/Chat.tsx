import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api, isTerminal, streamRun, type StreamHandle } from "../api/adapter";
import type { Approval, ChatMessage, RunEvent } from "../api/types";
import { ApprovalCard, MediaCard, PendingCard, ToolStepChip } from "../components/cards";
import { ErrorLine, Markdown } from "../components/common";
import { initialRun, isMockText, runReducer, type LiveRun } from "../state/chatReducer";
import { useUi } from "../state/ui";

type LiveItem =
  | { id: string; kind: "user"; text: string }
  | { id: string; kind: "pre-approval"; text: string; approval: Approval }
  | { id: string; kind: "run"; run: LiveRun }
  | { id: string; kind: "job"; jobId: string }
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
  return (
    <article className={`flex ${user ? "justify-end" : "justify-start"}`} aria-label={user ? t("chat.you") : t("chat.assistant")}>
      <div className={`max-w-[min(760px,92%)] rounded-tm border border-line px-4 py-2 ${user ? "bg-user" : "bg-panel"}`}>
        {!user && <div className="muted mb-1 text-xs font-semibold">{t("chat.assistant")}{mock && <MockBadge />}</div>}
        {children}
      </div>
    </article>
  );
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
        {live && !run.pending && !run.text && <p className="muted text-sm">{t("chat.thinking")}</p>}
        {run.final !== null ? <Markdown text={run.final} /> : run.text ? <Markdown text={run.text} streaming={live} /> : null}
        {run.status === "cancelled" && <p className="muted text-sm">{t("chat.stopped")}</p>}
        {run.error && <p role="alert" className="text-sm text-danger">{t("chat.errorPrefix", { message: run.error })}</p>}
        {run.notice && <p className="muted text-xs">{t("chat.notice")}: {run.notice}</p>}
        <MediaCard urls={run.media} />
      </div>
      {live && <button type="button" className="btn btn-sm mt-2" onClick={onStop}>■ {t("chat.stop")}</button>}
    </Bubble>
  );
}

export default function Chat() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const conv = useUi((s) => s.activeConversation);
  const [items, setItems] = useState<LiveItem[]>([]);
  const [text, setText] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const streams = useRef<StreamHandle[]>([]);
  const bottom = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const history = useQuery({ queryKey: ["messages", conv], queryFn: () => api.conversations.messages(conv!), enabled: !!conv });

  useEffect(() => {
    setItems([]);
    return () => { streams.current.forEach((s) => s.close()); streams.current = []; };
  }, [conv]);
  useEffect(() => { bottom.current?.scrollIntoView?.({ block: "end" }); }, [items, history.data]);

  const updateRun = useCallback((runId: string, ev: RunEvent) => {
    setItems((cur) => cur.map((it) => (it.kind === "run" && it.run.runId === runId ? { ...it, run: runReducer(it.run, ev) } : it)));
    if (ev.type === "done") {
      void qc.invalidateQueries({ queryKey: ["conversations"] });
      void qc.invalidateQueries({ queryKey: ["jobs"] });
    }
  }, [qc]);

  const startRun = useCallback((runId: string) => {
    setItems((cur) => [...cur, { id: nextId(), kind: "run", run: initialRun(runId) }]);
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

  const send = useCallback(async (msg: string, approvalId = "", echo = true) => {
    if (!conv) return;
    setErr(null);
    setBusy(true);
    try {
      if (echo) setItems((cur) => [...cur, { id: nextId(), kind: "user", text: msg }]);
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
  }, [conv, startRun, waitJob]);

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

  const onAttach = async (f: File | undefined) => {
    if (!f || !conv) return;
    try { await api.conversations.attach(conv, f); setItems((cur) => [...cur, { id: nextId(), kind: "user", text: t("chat.attached", { name: f.name }) }]); } catch (e) { setErr(e); }
  };

  if (!conv) return <div className="grid h-full place-items-center p-6 text-center"><p className="muted">{t("chat.selectChat")}</p></div>;

  const empty = !history.data?.length && !items.length;
  return (
    <div className="flex h-full flex-col">
      <div className="flex-1 space-y-3 overflow-y-auto p-4" role="log" aria-label={t("nav.chat")}>
        {empty && (
          <div className="mx-auto mt-[10vh] max-w-md text-center">
            <h1 className="text-2xl font-bold">{t("chat.emptyTitle")}</h1>
            <p className="muted mt-2">{t("chat.emptyBody")}</p>
          </div>
        )}
        {history.data?.map((m, i) => <HistoryMessage key={m.id ?? i} m={m} />)}
        {items.map((it) => {
          switch (it.kind) {
            case "user": return <Bubble key={it.id} role="user"><p className="whitespace-pre-wrap">{it.text}</p></Bubble>;
            case "pre-approval": return <Bubble key={it.id} role="assistant"><ApprovalCard approval={it.approval} onDecide={(d) => decidePre(it, d)} /></Bubble>;
            case "run": return <RunBubble key={it.id} run={it.run} onStop={() => void api.runs.cancel(it.run.runId).catch(setErr)} onDecide={(d, v) => api.runs.resolve(it.run.runId, d, v)} />;
            case "job": return <Bubble key={it.id} role="assistant"><p className="muted text-sm" aria-live="polite">{t("chat.thinking")}</p></Bubble>;
            case "error": return <Bubble key={it.id} role="assistant"><p role="alert" className="text-danger">{t("chat.errorPrefix", { message: it.message })}</p></Bubble>;
            default: return null;
          }
        })}
        <div ref={bottom} />
      </div>
      <form className="border-t border-line p-3" onSubmit={(e) => { e.preventDefault(); onSubmit(); }}>
        <ErrorLine error={err} />
        <div className="flex items-end gap-2">
          <input ref={fileRef} type="file" className="hidden" onChange={(e) => { void onAttach(e.target.files?.[0]); e.target.value = ""; }} aria-hidden="true" tabIndex={-1} />
          <button type="button" className="btn" aria-label={t("chat.attach")} onClick={() => fileRef.current?.click()}>📎</button>
          <label htmlFor="composer" className="sr-only">{t("chat.placeholder")}</label>
          <textarea id="composer" className="input max-h-48 min-h-[44px] flex-1 resize-y" rows={1} placeholder={t("chat.placeholder")} value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); onSubmit(); } }} />
          <button type="button" id="voiceModeBtn" className="btn vm-toggle" aria-pressed="false" title="Hands-free voice mode (Ctrl+Space = push to talk)">🎙 Voice mode</button>
          <button type="submit" className="btn-primary" disabled={busy || !text.trim()}>{t("chat.send")}</button>
        </div>
      </form>
    </div>
  );
}
