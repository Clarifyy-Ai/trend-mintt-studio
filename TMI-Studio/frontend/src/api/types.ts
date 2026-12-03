/** Domain types the UI consumes. The adapter maps backend payloads onto these. */

export interface Agent { id: string; name: string; provider: string; model?: string; context_label?: string }

export interface Conversation { id: string; title: string; updated_at?: string; created_at?: string; project_id?: string | null }

export interface ChatMessage { id?: string | number; role: "user" | "assistant" | "system" | "tool"; content: string; mock?: boolean; created_at?: string }

export interface Approval {
  id: string;
  kind: string;
  provider?: string;
  operation?: string;
  stage?: string;
  amount_usd?: number;
  amount_inr?: number;
  note?: string;
  status: "pending" | "granted" | "denied" | string;
  created_at?: string;
}

export interface ApprovalsList { approvals: Approval[]; budget_usd: number; spent_usd: number; remaining_usd: number }

export type StepStatus = "running" | "done" | "error" | "denied" | "awaiting_approval";
export interface RunStep {
  index: number;
  call_id?: string;
  name: string;
  args: string;
  status: StepStatus | string;
  result?: string;
  media?: string[];
  ui?: { job_id?: string; terminal?: unknown };
}

export type Pending =
  | { kind: "secret"; key_name: string; title?: string; reason?: string }
  | { kind: "spend"; approval: Approval; title?: string }
  | { kind: "confirm"; title?: string; detail?: string }
  | { kind: "edit"; title?: string; detail?: string };

export type RunStatus = "queued" | "running" | "awaiting_approval" | "done" | "error" | "cancelled";

export interface RunView {
  id: string;
  status: RunStatus;
  steps: Omit<RunStep, "index">[];
  pending: Pending | null;
  final: string;
  media: string[];
  error: string;
  notice: string;
  stream_text: string;
}

/** Normalised run events: SSE, polling and the future WebSocket all produce these. */
export type RunEvent =
  | { type: "token"; turn: number; text: string }
  | { type: "step"; step: RunStep }
  | { type: "pending"; pending: Pending | null }
  | { type: "snapshot"; view: RunView }
  | { type: "final"; final: string; media: string[]; notice: string; status: RunStatus }
  | { type: "error"; error: string; partial: string }
  | { type: "done"; status: RunStatus | string };

export type SendResult =
  | { status: "approval_required"; approval: Approval }
  | { status: "queued"; run_id?: string; job_id?: string; provider?: string };

export interface Job {
  id: string;
  kind: string;
  lane?: string;
  status: string;
  progress_done?: number;
  progress_total?: number;
  progress_message?: string;
  error?: string;
  created_at?: string;
}

export interface TaskRecord { id: string; kind?: string; created?: number | string; updated?: number | string; status?: string; request?: string; agent?: string; provider?: string }

export interface KeyState { set: boolean }
export interface SettingsView {
  provider_mode: "mock" | "live" | string;
  budget_usd: number;
  budget_inr?: number;
  data_dir?: string;
  models?: Record<string, string>;
  ollama_model?: string;
  ollama_fallback?: boolean;
  chat_provider?: string;
  supabase_url?: string;
  supabase_mode?: string;
  /** Only the set/unset flag is kept; masked values from the server are dropped by the adapter. */
  keys: Record<string, KeyState>;
}

export interface BudgetRow { limit_usd: number | null; spent_usd: number; remaining_usd: number | null; spent_inr?: number }
export interface BudgetSummary {
  application: BudgetRow;
  episode: Record<string, BudgetRow>;
  project: Record<string, BudgetRow>;
  provider: Record<string, BudgetRow>;
  task: Record<string, BudgetRow>;
  limits?: Record<string, unknown>;
}
export interface VoicePrivacy { keep_recordings_days: number; prefer_local: boolean; local_available?: boolean }

export interface DiagRow { id?: string; name?: string; enabled?: boolean; runtime?: string; runtime_available?: boolean; auth?: string; last_ok?: string | number | null; last_error?: string; [k: string]: unknown }
export interface DiagnosticsReport { runtimes: Record<string, unknown>; ports: { port: number; service: string; in_use: boolean; note: string }[]; providers: DiagRow[]; connectors: DiagRow[] }

export interface UpdateInfo {
  current: string; configured: boolean; available: boolean; latest?: string; file?: string; message?: string;
  source?: string; offline?: boolean; url?: string; html_url?: string;
}
export interface ProductCheck { id: string; label: string; ok: boolean; required: boolean; detail: string }
export interface ProductStatus {
  version: string; onboarding_complete: boolean; data_dir: string; log_dir: string;
  quarantined_database: string | null; pre_upgrade_backup: string | null;
  checks: ProductCheck[]; last_self_test: string | null;
}

export interface MediaItem { path: string; name: string; kind: string; size: number; url: string }

export interface CodeEdit { id: string; path: string; diff: string; is_new: boolean; status: string; run_id?: string; note?: string }

export interface Project { id: string; archived: boolean }

export interface TimelineSummary { id: string; name: string; clips: number; duration: number; updated_at?: number }
export interface TimelineClip { id: string; path: string; in: number; out: number; source_duration: number }
export interface TimelineText { id: string; text: string; start: number; duration: number; style?: string; position?: string; size?: number; color?: string }
export interface TimelineState {
  name: string;
  clips: TimelineClip[];
  transitions: ({ type: string; duration: number } | null)[];
  texts: TimelineText[];
  music: { path: string; license?: string; duck_db?: number; gain_db?: number } | null;
  look: Record<string, unknown>;
  output: { preset: string; fps: number; use_gpu: boolean };
}
export interface TimelineDoc { id: string; state: TimelineState; duration: number; can_undo: boolean; can_redo: boolean; renders?: unknown[] }
export interface TimelineMeta { timelines: TimelineSummary[]; luts: string[]; presets: string[]; transitions: string[]; text_styles: string[]; grades: string[] }
export type TimelineOp = { op: string; [k: string]: unknown };

export interface MemoryItem { id: string | number; // string since the one memory store (memory_v2)
  text: string; category: string; pinned?: boolean; created_at?: string }
export interface Schedule { id: string; name: string; prompt: string; schedule: string; max_cost_usd?: number; enabled: boolean; next_run?: string | number | null; last_run?: string | number | null }
export interface Connector { name: string; type: string; enabled?: boolean; command?: string; args?: string[]; url?: string; env?: { var: string; key: string; set: boolean }[]; token?: { key: string; set: boolean } | null }

/** Generic list shape for /api/v1 resources whose backend is not built yet. */
export interface V1Item { id: string; name?: string; title?: string; status?: string; [k: string]: unknown }
