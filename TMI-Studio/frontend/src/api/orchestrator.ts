/**
 * Multi-agent orchestrator client (/api/v1/orchestrator, see docs/API_ORCHESTRATOR.md).
 * Cookie auth through request(). When the router is not mounted every call 404s and the UI
 * shows the orchestrator features as disabled instead of faking them.
 */
import { useQuery } from "@tanstack/react-query";
import { ApiError, apiUrl, request } from "./http";

export const ORCH = "/api/v1/orchestrator";
const e = encodeURIComponent;

export type TaskStatus =
  | "received" | "understanding" | "planning" | "awaiting_approval" | "ready" | "executing" | "validating" | "completed"
  | "paused" | "cancelled" | "blocked" | "failed" | "needs_user_input";
export type SubtaskStatus = "pending" | "running" | "awaiting_approval" | "completed" | "failed" | "cancelled" | "skipped";

export interface OrchAgent {
  id: string; builtin: boolean; name: string; role?: string; avatar?: string; color?: string; description?: string;
  instructions?: string; tools?: string[]; model?: string; permissions?: string[]; memory_scope?: string;
  budget_usd?: number; max_steps?: number;
}
export type AgentInput = Partial<Omit<OrchAgent, "id" | "builtin">> & { name: string };

export interface ToolStep { name: string; status: string; args?: string; result?: string; media?: string[] }
export interface Subtask {
  id: string; title: string; agent_id: string; agent_name?: string; inputs?: string; depends_on: string[];
  expected_output?: string; status: SubtaskStatus | string; attempts?: number; provider?: string; model?: string;
  output?: string; error?: string; steps?: ToolStep[]; pending?: Record<string, unknown> | null;
  evidence?: { tool?: string; id: string; passed: boolean; detail?: string }[];
  usage?: { input_tokens: number; output_tokens: number; cost_usd: number };
  started_at?: number | null; finished_at?: number | null;
}
export interface Deliverable { task_id: string; subtask_id?: string; kind: "text" | "file" | "media" | string; title: string; text?: string; path?: string; url?: string; created_at?: number }
export interface OrchTask {
  id: string; parent_id?: string | null; conv_id?: string; request: string; mode: string; status: TaskStatus | string;
  progress: number; plan?: { summary?: string; subtasks: Subtask[] } | null; agents?: string[]; tools?: string[];
  approval?: { state: string; kind: string; reason?: string; spend?: { provider: string; approval_id: string; amount_usd: number; status: string }[] };
  limits?: Record<string, number>; usage?: { input_tokens: number; output_tokens: number; cost_usd: number };
  errors?: { subtask_id?: string; error: string; at?: number }[]; outputs?: { final?: string };
  deliverables?: Deliverable[]; qa?: { passed: boolean; checks: { id: string; passed: boolean; detail?: string }[] } | null;
  resumable?: boolean; notice?: string; created_at?: number; updated_at?: number; started_at?: number | null; finished_at?: number | null;
}
export interface TaskApproval {
  subtask_id: string; agent_id?: string; kind: string; title?: string; detail?: string; tool?: string;
  approval_id?: string; approval?: { amount_usd?: number; amount_inr?: number; provider?: string; operation?: string } | null; key_name?: string;
}
export interface OrchEvent { seq: number; ts: number; type: string; task_id?: string; subtask_id?: string; [k: string]: unknown }

export interface CreateTask {
  request: string; mode?: "auto" | "orchestrate" | "single"; agent_id?: string; conv_id?: string;
  require_plan_approval?: boolean; limits?: Record<string, number>; parent_id?: string;
}

export const TERMINAL_TASK = ["completed", "failed", "cancelled"];
export const IDLE_TASK = ["paused", "awaiting_approval", "blocked", "needs_user_input"];
export const isTaskLive = (s: string) => !TERMINAL_TASK.includes(s) && !IDLE_TASK.includes(s);

export const orch = {
  agents: () => request<{ agents: OrchAgent[] }>(`${ORCH}/agents`).then((d) => d.agents ?? []),
  agent: (id: string) => request<OrchAgent>(`${ORCH}/agents/${e(id)}`),
  createAgent: (b: AgentInput) => request<OrchAgent>(`${ORCH}/agents`, { method: "POST", body: b }),
  updateAgent: (id: string, b: Partial<AgentInput>) => request<OrchAgent>(`${ORCH}/agents/${e(id)}`, { method: "PATCH", body: b }),
  deleteAgent: (id: string) => request<{ deleted: boolean }>(`${ORCH}/agents/${e(id)}`, { method: "DELETE" }),
  tools: () => request<{ tools: { name: string; description?: string }[] }>(`${ORCH}/tools`).then((d) => d.tools ?? []),
  tasks: (status = "", limit = 50) => request<{ tasks: OrchTask[] }>(`${ORCH}/tasks?limit=${limit}${status ? `&status=${e(status)}` : ""}`).then((d) => d.tasks ?? []),
  task: (id: string) => request<OrchTask>(`${ORCH}/tasks/${e(id)}`),
  create: (b: CreateTask) => request<OrchTask>(`${ORCH}/tasks`, { method: "POST", body: b }),
  cancel: (id: string) => request<OrchTask>(`${ORCH}/tasks/${e(id)}/cancel`, { method: "POST" }),
  pause: (id: string) => request<OrchTask>(`${ORCH}/tasks/${e(id)}/pause`, { method: "POST" }),
  resume: (id: string) => request<OrchTask>(`${ORCH}/tasks/${e(id)}/resume`, { method: "POST" }),
  retry: (id: string) => request<OrchTask>(`${ORCH}/tasks/${e(id)}/retry`, { method: "POST" }),
  approvePlan: (id: string, decision: "approve" | "deny") => request<OrchTask>(`${ORCH}/tasks/${e(id)}/plan/approve`, { method: "POST", body: { decision } }),
  approvals: (id: string) => request<{ approvals: TaskApproval[] }>(`${ORCH}/tasks/${e(id)}/approvals`).then((d) => d.approvals ?? []),
  /** `value` only for secret (API key) cards; posted once, never stored client-side. */
  resolve: (id: string, subtaskId: string, decision: "approve" | "deny", value?: string) =>
    request<OrchTask>(`${ORCH}/tasks/${e(id)}/approvals/${e(subtaskId)}`, { method: "POST", body: value === undefined ? { decision } : { decision, value } }),
  deliverables: (taskId?: string, limit = 100) =>
    request<{ deliverables: Deliverable[] }>(taskId ? `${ORCH}/tasks/${e(taskId)}/deliverables` : `${ORCH}/deliverables?limit=${limit}`).then((d) => d.deliverables ?? []),
  events: (id: string, after = 0) => request<{ events: OrchEvent[] }>(`${ORCH}/tasks/${e(id)}/events/log?after=${after}`).then((d) => d.events ?? []),
  route: (text: string, conv_id?: string, create = false) => request<{ mode: "orchestrator" | "single"; score: number; reasons: string[]; task?: OrchTask }>(`${ORCH}/route`, { method: "POST", body: { text, conv_id, create } }),
};

export const EVENT_TYPES = ["task.status", "task.plan", "subtask.status", "agent.activity", "model.selected", "tool.call", "tool.result",
  "approval.requested", "approval.resolved", "tokens", "deliverable", "qa.result", "error", "done"];

/** SSE subscription for one task. Falls back to polling the event log when EventSource fails. */
export function streamTask(id: string, after: number, onEvent: (ev: OrchEvent) => void, onEnd: () => void): () => void {
  let closed = false;
  let last = after;
  let timer: ReturnType<typeof setTimeout> | null = null;
  const handle = (ev: OrchEvent) => { if (typeof ev.seq === "number") last = Math.max(last, ev.seq); onEvent(ev); };
  const poll = async () => {
    if (closed) return;
    try {
      const evs = await orch.events(id, last);
      evs.forEach(handle);
      if (evs.some((x) => x.type === "done")) { onEnd(); return; }
    } catch { /* retry below */ }
    timer = setTimeout(() => void poll(), 2000);
  };
  if (typeof EventSource === "undefined") { void poll(); return () => { closed = true; if (timer) clearTimeout(timer); }; }
  const es = new EventSource(apiUrl(`${ORCH}/tasks/${e(id)}/events?after=${after}`), { withCredentials: true });
  for (const name of EVENT_TYPES) {
    es.addEventListener(name, (m) => {
      const raw = (m as MessageEvent<string>).data;
      if (raw === undefined) return;
      try {
        const ev = JSON.parse(raw) as OrchEvent;
        handle({ ...ev, type: ev.type ?? name });
      } catch { return; }
      if (name === "done") { closed = true; es.close(); onEnd(); }
    });
  }
  es.onerror = () => { if (closed) return; es.close(); void poll(); };
  return () => { closed = true; es.close(); if (timer) clearTimeout(timer); };
}

/** True once /agents answered; false when the router is not mounted (404/405/501). */
export function useOrchestrator() {
  const q = useQuery({
    queryKey: ["orch", "agents"],
    queryFn: orch.agents,
    retry: false,
    staleTime: 30000,
  });
  const missing = q.error instanceof ApiError && q.error.notAvailable;
  return { available: q.isSuccess, missing, loading: q.isPending, agents: q.data ?? [], error: missing ? null : q.error, query: q };
}
