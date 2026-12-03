/** Read-only aggregation endpoints (tmi/web/routes_dashboard.py). */
import { request } from "./http";

const D = "/api/v1/dashboard";

export interface DashSummary {
  generated_at: number; mode: string; inr_per_usd: number;
  spend: { today_usd: number; yesterday_usd: number; month_usd: number; prev_month_usd: number; total_usd: number;
    limit_usd: number | null; remaining_usd: number | null; used_pct: number | null; spark: number[] };
  tasks: { completed_7d: number; failed_7d: number; completed_prev_7d: number; failed_prev_7d: number; active: number; blocked: number;
    total: number; success_rate_7d: number | null; spark: number[] };
  approvals: { pending: number; spend: number; actions: number; tasks: number; pending_usd: number };
  agents: { total: number; active: number };
  routines: { total: number; enabled: number; paused: number; failing: number };
  memory: { facts: number };
  models: { local: number; cloud: number; mock: number; local_share: number | null };
  jobs: { running: number };
}
export interface SpendPoint { date: string; value: number; count: number }
export interface TaskPoint { date: string; completed: number; failed: number; other: number }
export interface SpendSeries { metric: "spend"; range: string; points: SpendPoint[]; by_provider: { name: string; value: number }[] }
export interface TaskSeries { metric: "tasks"; range: string; points: TaskPoint[]; by_agent: { agent: string; name: string; completed: number; failed: number; other: number }[] }
export interface AttentionItem { kind: string; id: string; severity: "warn" | "bad"; title: string; detail?: string; amount_usd?: number; amount_inr?: number; at?: number | null; link: string }
export interface ActivityItem { kind: string; id: string; at: number; title: string; status?: string; agent?: string; amount_usd?: number; link: string }
export interface LedgerRow {
  id: number; ts: string; provider: string; model: string; operation: string; episode_id: string; estimated_usd: number | null;
  actual_usd: number | null; charged_usd: number; mock: boolean; approval_id: string; approval_status: string;
  status: "settled" | "reserved" | "mock"; local: boolean; note: string;
}
export type Range = "7d" | "30d" | "90d";

export const dashboard = {
  summary: () => request<DashSummary>(`${D}/summary`),
  spend: (range: Range) => request<SpendSeries>(`${D}/series?metric=spend&range=${range}`),
  tasks: (range: Range) => request<TaskSeries>(`${D}/series?metric=tasks&range=${range}`),
  attention: (limit = 20) => request<{ items: AttentionItem[]; total: number }>(`${D}/attention?limit=${limit}`),
  activity: (limit = 30) => request<{ items: ActivityItem[] }>(`${D}/activity?limit=${limit}`),
  ledger: (limit = 1000) => request<{ rows: LedgerRow[]; inr_per_usd: number; mode: string }>(`${D}/ledger?limit=${limit}`),
};

/** CSV text for a list of rows (RFC 4180 quoting; formula-leading cells are neutralised for spreadsheets). */
export function toCsv(header: string[], rows: (string | number | boolean | null | undefined)[][]): string {
  const cell = (v: string | number | boolean | null | undefined) => {
    let s = v === null || v === undefined ? "" : String(v);
    if (/^[=+\-@]/.test(s) && typeof v === "string") s = `'${s}`;
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [header, ...rows].map((r) => r.map(cell).join(",")).join("\r\n");
}

export function downloadText(name: string, text: string, type = "text/csv"): void {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url; a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
