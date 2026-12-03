/**
 * THE adapter: every backend path and payload mapping lives in this file.
 * Today it targets the legacy /api/* routes used by tmi/web/static/*.js.
 * Moving to /api/v1 (§7.1) + the /ws socket (§7.3) is a change to this file only.
 */
import { ApiError, apiUrl, request } from "./http";
import { features } from "./features";
import { WsClient } from "./ws";
import type {
  Agent, Approval, ApprovalsList, BudgetSummary, ChatMessage, CodeEdit, Connector, Conversation, DiagnosticsReport,
  Job, MediaItem, MemoryItem, Pending, Project, RunEvent, RunStatus, RunStep, RunView, Schedule, SendResult,
  SettingsView, TaskRecord, TimelineDoc, TimelineMeta, TimelineOp, UpdateInfo, V1Item, VoicePrivacy,
} from "./types";

const enc = encodeURIComponent;
const TERMINAL: RunStatus[] = ["done", "error", "cancelled"];
export const isTerminal = (s: string): boolean => (TERMINAL as string[]).includes(s);

/** Strip anything secret-looking the server might include (e.g. masked key previews). */
export function toSettingsView(raw: Record<string, unknown>): SettingsView {
  const keysRaw = (raw.keys ?? {}) as Record<string, { set?: boolean }>;
  const keys: SettingsView["keys"] = {};
  for (const [name, v] of Object.entries(keysRaw)) keys[name] = { set: Boolean(v && v.set) };
  return {
    provider_mode: String(raw.provider_mode ?? "mock"),
    budget_usd: Number(raw.budget_usd ?? 0),
    budget_inr: raw.budget_inr === undefined ? undefined : Number(raw.budget_inr),
    data_dir: raw.data_dir === undefined ? undefined : String(raw.data_dir),
    models: (raw.models as Record<string, string>) ?? {},
    ollama_model: raw.ollama_model === undefined ? undefined : String(raw.ollama_model),
    ollama_fallback: raw.ollama_fallback === undefined ? undefined : Boolean(raw.ollama_fallback),
    chat_provider: raw.chat_provider === undefined ? undefined : String(raw.chat_provider),
    supabase_url: raw.supabase_url === undefined ? undefined : String(raw.supabase_url),
    supabase_mode: raw.supabase_mode === undefined ? undefined : String(raw.supabase_mode),
    keys,
  };
}

type RawBudgets = { limits: Record<string, unknown>; spend: Omit<BudgetSummary, "limits">; inr_per_usd?: number };
const toBudgets = (r: RawBudgets): BudgetSummary => ({ ...r.spend, limits: r.limits });

/** Map a legacy SSE event (name + parsed data) to a RunEvent. Unknown events are ignored. */
export function mapSseEvent(name: string, data: Record<string, unknown>): RunEvent | null {
  switch (name) {
    case "token":
      return { type: "token", turn: Number(data.turn ?? 0), text: String(data.text ?? "") };
    case "step": {
      const { index, ...rest } = data;
      return { type: "step", step: { ...(rest as Omit<RunStep, "index">), index: Number(index ?? 0) } };
    }
    case "approval":
      return { type: "pending", pending: (data.pending as Pending | null) ?? null };
    case "final":
      return { type: "final", final: String(data.final ?? ""), media: (data.media as string[]) ?? [], notice: String(data.notice ?? ""), status: (data.status as RunStatus) ?? "done" };
    case "error":
      return { type: "error", error: String(data.error ?? "Unknown error"), partial: String(data.partial ?? "") };
    case "done":
      return { type: "done", status: String(data.status ?? "done") };
    default:
      return null;
  }
}

/** Map a §7.3 WebSocket frame to a RunEvent (used once the backend ships /ws). */
export function mapWsFrame(frame: { type: string; data?: Record<string, unknown> }): RunEvent | null {
  const d = frame.data ?? {};
  switch (frame.type) {
    case "run.token": return { type: "token", turn: Number(d.turn ?? 0), text: String(d.delta ?? "") };
    case "run.tool_call":
    case "run.tool_result":
      return { type: "step", step: { index: Number(d.index ?? 0), call_id: String(d.call_id ?? ""), name: String(d.name ?? ""), args: JSON.stringify(d.args_masked ?? ""), status: frame.type === "run.tool_call" ? "running" : String(d.status ?? "done"), result: String(d.summary ?? "") } };
    case "run.paused": return { type: "pending", pending: (d.approval as Pending) ?? null };
    case "run.completed": return { type: "final", final: String((d.message as { content?: string } | undefined)?.content ?? ""), media: [], notice: "", status: "done" };
    case "run.failed": return { type: "error", error: String(d.error ?? ""), partial: "" };
    case "run.cancelled": return { type: "done", status: "cancelled" };
    default: return null;
  }
}

export interface StreamHandle { close: () => void; mode: "ws" | "sse" | "poll" }

/** Poll /api/auto/runs/{id}; emits a snapshot on each change, then final/error + done. */
export function pollRun(runId: string, onEvent: (e: RunEvent) => void, intervalMs = 600): StreamHandle {
  let stopped = false;
  let lastSig = "";
  const tick = async (i: number): Promise<void> => {
    if (stopped) return;
    let v: RunView;
    try {
      v = await api.runs.get(runId);
    } catch (e) {
      onEvent({ type: "error", error: e instanceof Error ? e.message : String(e), partial: "" });
      onEvent({ type: "done", status: "error" });
      return;
    }
    const sig = JSON.stringify([v.status, v.steps, v.pending, v.stream_text, v.final]);
    if (sig !== lastSig) {
      lastSig = sig;
      onEvent({ type: "snapshot", view: v });
    }
    if (isTerminal(v.status)) {
      if (v.status === "error") onEvent({ type: "error", error: v.error, partial: v.final });
      else onEvent({ type: "final", final: v.final, media: v.media, notice: v.notice, status: v.status });
      onEvent({ type: "done", status: v.status });
      return;
    }
    setTimeout(() => void tick(i + 1), i < 30 ? intervalMs : intervalMs * 2);
  };
  void tick(0);
  return { close: () => { stopped = true; }, mode: "poll" };
}

function sseRun(runId: string, onEvent: (e: RunEvent) => void): StreamHandle {
  let fallback: StreamHandle | null = null;
  let closed = false;
  const es = new EventSource(apiUrl(`/api/auto/runs/${enc(runId)}/stream`), { withCredentials: true });
  for (const name of ["token", "step", "approval", "final", "error", "done"]) {
    es.addEventListener(name, (ev) => {
      const raw = (ev as MessageEvent<string>).data;
      if (raw === undefined) return; // a transport-level "error" event, handled by onerror
      let data: Record<string, unknown>;
      try { data = JSON.parse(raw) as Record<string, unknown>; } catch { return; }
      const mapped = mapSseEvent(name, data);
      if (mapped) onEvent(mapped);
      if (name === "done") { closed = true; es.close(); }
    });
  }
  es.onerror = () => {
    if (closed) return;
    closed = true;
    es.close();
    fallback = pollRun(runId, onEvent); // snapshot replaces any partial state
  };
  return { close: () => { closed = true; es.close(); fallback?.close(); }, mode: "sse" };
}

let ws: WsClient | null = null;
function wsRun(runId: string, onEvent: (e: RunEvent) => void): StreamHandle {
  ws ??= new WsClient(apiUrl("/ws"));
  const off = ws.subscribe(`run:${runId}`, (frame) => {
    const ev = mapWsFrame(frame);
    if (ev) onEvent(ev);
  });
  return { close: off, mode: "ws" };
}

/** Live run updates: WebSocket (flagged off) → SSE → polling. */
export function streamRun(runId: string, onEvent: (e: RunEvent) => void): StreamHandle {
  if (features.websocket && typeof WebSocket !== "undefined") return wsRun(runId, onEvent);
  if (typeof EventSource !== "undefined") return sseRun(runId, onEvent);
  return pollRun(runId, onEvent);
}

/** Call a not-yet-built /api/v1 resource; 404 → `null` so screens can show "Not available". */
async function v1<T>(path: string, opts?: Parameters<typeof request>[1]): Promise<T | null> {
  try {
    return await request<T>(`/api/v1${path}`, opts);
  } catch (e) {
    if (e instanceof ApiError && e.notAvailable) return null;
    throw e;
  }
}
function v1List(path: string): Promise<V1Item[] | null> {
  return v1<unknown>(path).then((d) => {
    if (d === null) return null;
    if (Array.isArray(d)) return d as V1Item[];
    const obj = d as Record<string, unknown>;
    const arr = Object.values(obj).find(Array.isArray);
    return (arr as V1Item[] | undefined) ?? [];
  });
}

export const api = {
  health: () => request<{ ok: boolean; mode: string }>("/api/health"),
  agents: {
    list: () => request<{ active: string; agents: Agent[] }>("/api/agents"),
    select: (id: string) => request<{ active: string }>(`/api/agents/${enc(id)}/select`, { method: "POST" }),
  },
  conversations: {
    list: (q = "") => request<{ active: string | null; conversations: Conversation[] }>(`/api/conversations${q ? `?q=${enc(q)}` : ""}`),
    create: (title?: string) => request<Conversation>("/api/conversations", { method: "POST", body: title ? { title } : {} }),
    rename: (id: string, title: string) => request<Conversation>(`/api/conversations/${enc(id)}`, { method: "PATCH", body: { title } }),
    remove: (id: string) => request<{ active: string | null }>(`/api/conversations/${enc(id)}`, { method: "DELETE" }),
    select: (id: string) => request<unknown>(`/api/conversations/${enc(id)}/select`, { method: "POST" }),
    messages: (id: string) => request<{ messages: ChatMessage[] }>(`/api/conversations/${enc(id)}/messages`).then((d) => d.messages),
    /** Auto mode: the server falls back to classic chat (job) for mock mode and slash commands. */
    send: (id: string, text: string, approvalId = "") =>
      request<SendResult>(`/api/conversations/${enc(id)}/auto`, { method: "POST", body: { text, approval_id: approvalId } }),
    attach: (id: string, file: File) => {
      const form = new FormData();
      form.append("file", file);
      return request<{ path: string; kind: string }>(`/api/conversations/${enc(id)}/attachments`, { method: "POST", form });
    },
  },
  runs: {
    get: (id: string) => request<RunView>(`/api/auto/runs/${enc(id)}`),
    cancel: (id: string) => request<unknown>(`/api/auto/runs/${enc(id)}/cancel`, { method: "POST" }),
    /** `value` is only sent for secret cards; it is never returned or stored. */
    resolve: (id: string, decision: "approve" | "deny", value?: string) =>
      request<RunView>(`/api/auto/runs/${enc(id)}/resolve`, { method: "POST", body: value === undefined ? { decision } : { decision, value } }),
  },
  approvals: {
    list: (status: "pending" | "" = "pending") => request<ApprovalsList>(`/api/approvals${status ? `?status=${status}` : "?status="}`),
    decide: (id: string, decision: "approve" | "deny") => request<Approval>(`/api/approvals/${enc(id)}/${decision}`, { method: "POST" }),
  },
  jobs: {
    list: (limit = 40) => request<{ jobs: Job[] }>(`/api/jobs?limit=${limit}`).then((d) => d.jobs),
    get: (id: string) => request<Job>(`/api/jobs/${enc(id)}`),
    cancel: (id: string) => request<Job>(`/api/jobs/${enc(id)}/cancel`, { method: "POST" }),
    retry: (id: string) => request<Job>(`/api/jobs/${enc(id)}/retry`, { method: "POST" }),
  },
  tasks: {
    list: () => request<{ tasks: TaskRecord[] }>("/api/tasks?limit=100").then((d) => d.tasks),
    get: (id: string) => request<Record<string, unknown>>(`/api/tasks/${enc(id)}`),
  },
  settings: {
    get: () => request<Record<string, unknown>>("/api/settings").then(toSettingsView),
    /** Keys are write-only: send new values, never read them back. */
    save: (body: { keys?: Record<string, string>; settings?: Record<string, string> }) =>
      request<Record<string, unknown>>("/api/settings", { method: "POST", body }).then(toSettingsView),
  },
  budgets: {
    get: () => request<RawBudgets>("/api/budgets").then(toBudgets),
    save: (body: Record<string, unknown>) => request<RawBudgets>("/api/budgets", { method: "POST", body }).then(toBudgets),
  },
  voicePrivacy: {
    get: () => request<VoicePrivacy>("/api/voice/privacy"),
    save: (body: Omit<VoicePrivacy, "local_available">) => request<VoicePrivacy>("/api/voice/privacy", { method: "POST", body }),
  },
  diagnostics: {
    get: () => request<DiagnosticsReport>("/api/diagnostics"),
    testProvider: (pid: string) => request<Record<string, unknown>>(`/api/diagnostics/provider/${enc(pid)}/test`, { method: "POST" }),
    testConnector: (name: string) => request<Record<string, unknown>>(`/api/diagnostics/connector/${enc(name)}/test`, { method: "POST" }),
  },
  updates: {
    check: () => request<UpdateInfo>("/api/update"),
    download: () => request<{ file: string; folder: string }>("/api/update/download", { method: "POST" }),
    launch: (file: string) => request<Record<string, unknown>>("/api/update/launch", { method: "POST", body: { file } }),
  },
  product: {
    status: () => request<import("./types").ProductStatus>("/api/product/status"),
    complete: () => request<import("./types").ProductStatus>("/api/product/onboarding/complete", { method: "POST" }),
    selfTest: () => request<{ ok: boolean; at: string; checks: import("./types").ProductCheck[] }>("/api/product/self-test", { method: "POST" }),
    guide: () => request<{ markdown: string }>("/api/guide"),
    openLogs: () => request<{ path: string }>("/api/support/open-logs", { method: "POST" }),
    validateKey: (body: { provider: string; model: string; api_key: string }) =>
      request<{ ok: boolean; detail: string; saved?: boolean }>("/api/product/validate-key", { method: "POST", body }),
  },
  media: { list: (limit = 120) => request<{ media: MediaItem[] }>(`/api/media?limit=${limit}`).then((d) => d.media) },
  projects: {
    list: () => request<{ projects: Project[]; active: string | null }>("/api/projects"),
    open: (id: string) => request<{ active: string }>(`/api/projects/${enc(id)}/open`, { method: "POST" }),
  },
  code: {
    workspace: () => request<Record<string, unknown>>("/api/code/workspace"),
    open: (root: string) => request<Record<string, unknown>>("/api/code/open", { method: "POST", body: { root } }),
    edits: () => request<{ edits: CodeEdit[] }>("/api/code/edits").then((d) => d.edits),
    decide: (id: string, decision: "accept" | "reject") => request<Record<string, unknown>>(`/api/code/edits/${enc(id)}/${decision}`, { method: "POST" }),
    undo: () => request<{ files: string[] }>("/api/code/undo", { method: "POST" }),
  },
  timelines: {
    meta: () => request<TimelineMeta>("/api/timelines"),
    create: (name: string) => request<TimelineDoc>("/api/timelines", { method: "POST", body: { name } }),
    get: (id: string) => request<TimelineDoc>(`/api/timelines/${enc(id)}`),
    remove: (id: string) => request<{ ok: boolean }>(`/api/timelines/${enc(id)}`, { method: "DELETE" }),
    op: (id: string, op: TimelineOp) => request<TimelineDoc>(`/api/timelines/${enc(id)}/ops`, { method: "POST", body: op }),
    undo: (id: string) => request<TimelineDoc>(`/api/timelines/${enc(id)}/undo`, { method: "POST" }),
    redo: (id: string) => request<TimelineDoc>(`/api/timelines/${enc(id)}/redo`, { method: "POST" }),
    render: (id: string) => request<{ job_id: string }>(`/api/timelines/${enc(id)}/render`, { method: "POST" }),
    job: (jobId: string) => request<Job & { result?: unknown }>(`/api/timeline-jobs/${enc(jobId)}`),
    cancelJob: (jobId: string) => request<Job>(`/api/timeline-jobs/${enc(jobId)}/cancel`, { method: "POST" }),
    upload: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return request<Record<string, unknown>>("/api/timeline-media", { method: "POST", form });
    },
  },
  memory: {
    list: (q = "") => request<{ enabled: boolean; memories: MemoryItem[] }>(`/api/memory${q ? `?q=${enc(q)}` : ""}`),
    add: (text: string, category = "fact") => request<MemoryItem>("/api/memory", { method: "POST", body: { text, category } }),
    update: (id: string | number, patch: Partial<Pick<MemoryItem, "text" | "category" | "pinned">>) => request<MemoryItem>(`/api/memory/${id}`, { method: "PATCH", body: patch }),
    remove: (id: string | number) => request<{ ok: boolean }>(`/api/memory/${id}`, { method: "DELETE" }),
    setEnabled: (enabled: boolean) => request<{ enabled: boolean }>("/api/memory/settings", { method: "POST", body: { enabled } }),
  },
  routines: {
    list: () => request<{ schedules: Schedule[] }>("/api/schedules").then((d) => d.schedules),
    create: (s: Pick<Schedule, "name" | "prompt" | "schedule" | "enabled"> & { max_cost_usd: number }) => request<Schedule>("/api/schedules", { method: "POST", body: s }),
    update: (id: string, patch: Partial<Schedule>) => request<Schedule>(`/api/schedules/${enc(id)}`, { method: "PATCH", body: patch }),
    remove: (id: string) => request<{ ok: boolean }>(`/api/schedules/${enc(id)}`, { method: "DELETE" }),
    run: (id: string) => request<{ ok: boolean }>(`/api/schedules/${enc(id)}/run`, { method: "POST" }),
  },
  connectors: {
    list: () => request<{ connectors: Connector[] }>("/api/connectors").then((d) => d.connectors),
    setEnabled: (name: string, enabled: boolean) => request<unknown>(`/api/connectors/${enc(name)}`, { method: "PATCH", body: { enabled } }),
    test: (name: string) => request<Record<string, unknown>>(`/api/connectors/${enc(name)}/test`, { method: "POST" }),
    remove: (name: string) => request<unknown>(`/api/connectors/${enc(name)}`, { method: "DELETE" }),
    catalog: () => v1List("/connectors/catalog"),
  },
  /** Desktop-control session switch (the "screen control" toggle / kill switch). */
  desktop: {
    get: () => request<{ allow: boolean; available: boolean }>("/api/desktop/session"),
    set: (allow: boolean) => request<{ allow: boolean; available: boolean }>("/api/desktop/session", { method: "POST", body: { allow } }),
  },
  /** Browser hand-off: the agent asks the owner to type something (login, OTP) into the page. */
  handoff: {
    list: () => request<{ requests: { request_id: string; kind: string; prompt: string; secret: boolean; created_at?: number; expires_at?: number }[] }>("/api/handoff").then((d) => d.requests ?? []),
    /** Value goes straight to the request body; never stored. */
    submit: (id: string, value: string) => request<{ ok: boolean }>(`/api/handoff/${enc(id)}`, { method: "POST", body: { value } }),
    cancel: (id: string) => request<{ ok: boolean }>(`/api/handoff/${enc(id)}/cancel`, { method: "POST" }),
  },
  system: {
    ollama: () => request<Record<string, unknown>>("/api/ollama"),
    providers: () => request<{ status: Record<string, unknown>; integrations: unknown }>("/api/providers"),
    voiceMode: () => request<Record<string, unknown>>("/api/voice/mode/status"),
    tools: () => request<{ tools: string[] }>("/api/tools"),
  },
  /** §7.1 resources not yet in the backend: return null on 404. */
  v1: {
    list: v1List,
  },
} as const;

export type Api = typeof api;
