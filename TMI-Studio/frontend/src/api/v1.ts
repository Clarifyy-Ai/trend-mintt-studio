/**
 * Typed clients for the /api/v1/<name> feature routers (tmi/<name>/api.py or create_router).
 * Cookie auth via request() (credentials: "include"). Secret values are passed straight through to
 * the request body and are never cached by callers.
 */
import { request } from "./http";

export const V1 = "/api/v1";
const e = encodeURIComponent;
const qs = (p: Record<string, string | number | boolean | null | undefined>): string => {
  const s = Object.entries(p).filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => `${e(k)}=${e(String(v))}`).join("&");
  return s ? `?${s}` : "";
};
type Obj = Record<string, unknown>;

/* ---------- approvals (tmi.safety.approvals card schema, owner_gate.ApprovalQueue) ---------- */
export interface ApprovalCard {
  id: string; kind: string; title: string; summary: string; bot_id: string; run_id: string;
  action: { tool: string; args_preview: Obj };
  cost: { estimate_usd: number; estimate_inr: number; budget_remaining_inr: number | null };
  risk: { level: string; reasons: string[] };
  editable_fields: string[]; expires_at: string; remember_options: string[];
}
export interface ApprovalStatus { id: string; status: "pending" | "approved" | "denied" | "failed"; error: string; card: ApprovalCard }
export interface SourcedApproval extends ApprovalStatus { source: ApprovalSource }

/** Routers that attach owner_gate.approval_routes (deny path) or routines (reject path). */
export const APPROVAL_SOURCES = ["comms", "commerce", "machines", "auth", "billing", "coding", "routines"] as const;
export type ApprovalSource = (typeof APPROVAL_SOURCES)[number];

export const approvals = {
  list: (src: ApprovalSource, status: string | null = "pending") =>
    request<{ approvals: ApprovalStatus[] }>(`${V1}/${src}/approvals${qs({ status })}`),
  approve: (src: ApprovalSource, id: string, edits?: Obj) =>
    request<{ status: string; result?: unknown }>(`${V1}/${src}/approvals/${e(id)}/approve`, { method: "POST", body: edits ? { edits } : {} }),
  deny: (src: ApprovalSource, id: string) =>
    request<ApprovalStatus>(`${V1}/${src}/approvals/${e(id)}/${src === "routines" ? "reject" : "deny"}`, { method: "POST" }),
  /** Aggregate every source; a source that is not mounted (404) or failing is reported, not fatal. */
  async all(status: string | null = "pending"): Promise<{ items: SourcedApproval[]; failed: ApprovalSource[] }> {
    const res = await Promise.allSettled(APPROVAL_SOURCES.map((s) => approvals.list(s, status)));
    const items: SourcedApproval[] = [];
    const failed: ApprovalSource[] = [];
    res.forEach((r, i) => {
      const source = APPROVAL_SOURCES[i]!;
      if (r.status === "fulfilled") {
        for (const a of r.value?.approvals ?? []) if (a && a.card) items.push({ ...a, source });
      } else {
        failed.push(source);
      }
    });
    return { items, failed };
  },
};

/* ---------- memory ---------- */
export interface Fact { id: string; text: string; category: string; pinned: boolean; scope: string; source?: string | null; created_at?: string | number; updated_at?: string | number }
export interface Workstream { id: string; title: string; status: string; decisions?: string[]; next_steps?: string[] }
export const memory = {
  settings: () => request<Obj>(`${V1}/memory/settings`),
  patchSettings: (b: { enabled?: boolean; share_with_teammates?: boolean }) => request<Obj>(`${V1}/memory/settings`, { method: "PATCH", body: b }),
  profile: () => request<Obj>(`${V1}/memory/profile`),
  putProfile: (key: string, value: unknown) => request<Obj>(`${V1}/memory/profile`, { method: "PUT", body: { key, value } }),
  deleteProfile: (key: string) => request<Obj>(`${V1}/memory/profile/${e(key)}`, { method: "DELETE" }),
  facts: (p: { category?: string; scope?: string; limit?: number } = {}) => request<Fact[] | { facts: Fact[] }>(`${V1}/memory/facts${qs(p)}`),
  addFact: (b: { text: string; category?: string; pinned?: boolean; scope?: string; source?: string | null }) => request<Fact>(`${V1}/memory/facts`, { method: "POST", body: b }),
  patchFact: (id: string, b: { text?: string; category?: string; pinned?: boolean }) => request<Fact>(`${V1}/memory/facts/${e(id)}`, { method: "PATCH", body: b }),
  deleteFact: (id: string) => request<Obj>(`${V1}/memory/facts/${e(id)}`, { method: "DELETE" }),
  recall: (q: string, limit = 8) => request<unknown>(`${V1}/memory/recall${qs({ q, limit })}`),
  journal: (limit = 30) => request<unknown>(`${V1}/memory/journal${qs({ limit })}`),
  addJournal: (entry: string, day?: string) => request<Obj>(`${V1}/memory/journal`, { method: "POST", body: { entry, day } }),
  workstreams: (status?: string) => request<Workstream[] | { workstreams: Workstream[] }>(`${V1}/memory/workstreams${qs({ status })}`),
  createWorkstream: (title: string, status = "active") => request<Workstream>(`${V1}/memory/workstreams`, { method: "POST", body: { title, status } }),
  deleteWorkstream: (id: string) => request<Obj>(`${V1}/memory/workstreams/${e(id)}`, { method: "DELETE" }),
  export: () => request<unknown>(`${V1}/memory/export`),
};

/* ---------- skills ---------- */
export interface Skill { name: string; description?: string; body?: string; enabled?: boolean; version?: number; triggers?: string[]; tools?: string[]; status?: string }
export const skills = {
  list: (bot?: string) => request<Skill[] | { skills: Skill[] }>(`${V1}/skills${qs({ bot })}`),
  get: (name: string) => request<Skill>(`${V1}/skills/${e(name)}`),
  remove: (name: string) => request<Obj>(`${V1}/skills/${e(name)}`, { method: "DELETE" }),
  setEnabled: (name: string, enabled: boolean, bot?: string) => request<Obj>(`${V1}/skills/${e(name)}/enabled`, { method: "PATCH", body: { enabled, bot } }),
  versions: (name: string) => request<unknown>(`${V1}/skills/${e(name)}/versions`),
  rollback: (name: string, version: number) => request<Obj>(`${V1}/skills/${e(name)}/rollback/${version}`, { method: "POST" }),
  run: (name: string, inputs: Obj = {}) => request<unknown>(`${V1}/skills/${e(name)}/run`, { method: "POST", body: { inputs } }),
  drafts: () => request<Skill[] | { drafts: Skill[] }>(`${V1}/skills/drafts`),
  draft: (name: string) => request<Skill>(`${V1}/skills/drafts/${e(name)}`),
  propose: (b: { name: string; description: string; body: string; triggers?: string[]; tools?: string[] }) => request<Skill>(`${V1}/skills/drafts`, { method: "POST", body: b }),
  approveDraft: (name: string, b?: { description?: string; body?: string }) => request<Obj>(`${V1}/skills/drafts/${e(name)}/approve`, { method: "POST", body: b ?? {} }),
  rejectDraft: (name: string) => request<Obj>(`${V1}/skills/drafts/${e(name)}/reject`, { method: "POST" }),
};

/* ---------- routines ---------- */
export interface Routine { id: string; name: string; trigger: unknown; action: Obj; budget_inr: number; missed_policy: string; overlap: string; enabled: boolean; paused?: boolean; next_fire?: string | null }
export interface RoutineIn { name: string; trigger: unknown; action: Obj; budget_inr?: number; missed_policy?: string; overlap?: string; enabled?: boolean }
export const routines = {
  list: () => request<Routine[] | { routines: Routine[] }>(`${V1}/routines`),
  get: (id: string) => request<Routine>(`${V1}/routines/${e(id)}`),
  create: (b: RoutineIn) => request<Routine>(`${V1}/routines`, { method: "POST", body: b }),
  patch: (id: string, b: Partial<RoutineIn>) => request<Routine>(`${V1}/routines/${e(id)}`, { method: "PATCH", body: b }),
  remove: (id: string) => request<Obj>(`${V1}/routines/${e(id)}`, { method: "DELETE" }),
  preview: (trigger: unknown, n = 5) => request<{ next: string[] }>(`${V1}/routines/preview`, { method: "POST", body: { trigger, n } }),
  runNow: (id: string) => request<unknown>(`${V1}/routines/${e(id)}/run`, { method: "POST" }),
  pause: (id: string) => request<Obj>(`${V1}/routines/${e(id)}/pause`, { method: "POST" }),
  resume: (id: string) => request<Obj>(`${V1}/routines/${e(id)}/resume`, { method: "POST" }),
  history: (id: string) => request<unknown>(`${V1}/routines/${e(id)}/history`),
};

/* ---------- library ---------- */
export interface LibItem { id: string; name: string; folder?: string; tags?: string[]; mime?: string; size?: number; version?: number }
export const library = {
  list: (p: { folder?: string; tag?: string; mime?: string; recursive?: boolean } = {}) => request<LibItem[] | { items: LibItem[] }>(`${V1}/library${qs(p)}`),
  folders: () => request<unknown>(`${V1}/library/folders`),
  search: (q: string) => request<LibItem[] | { items: LibItem[] }>(`${V1}/library/search${qs({ q })}`),
  get: (id: string) => request<LibItem>(`${V1}/library/${e(id)}`),
  contentUrl: (id: string) => `${V1}/library/${e(id)}/content`,
  upload: (file: File, folder = "") => { const f = new FormData(); f.append("file", file); if (folder) f.append("folder", folder); return request<LibItem>(`${V1}/library`, { method: "POST", form: f }); },
  patch: (id: string, b: { name?: string; folder?: string; tags?: string[] }) => request<LibItem>(`${V1}/library/${e(id)}`, { method: "PATCH", body: b }),
  remove: (id: string) => request<Obj>(`${V1}/library/${e(id)}`, { method: "DELETE" }),
};

/* ---------- notifications ---------- */
export interface Notification { id: string; event: string; title: string; body: string; level: string; read: boolean; created_at?: string | number; data?: Obj | null }
export const notifications = {
  list: (unread_only = false, limit = 50) => request<Notification[] | { notifications: Notification[]; unread?: number }>(`${V1}/notifications/notifications${qs({ unread_only, limit })}`),
  read: (id: string) => request<Obj>(`${V1}/notifications/notifications/${e(id)}/read`, { method: "POST" }),
  readAll: () => request<Obj>(`${V1}/notifications/notifications/read-all`, { method: "POST" }),
  remove: (id: string) => request<Obj>(`${V1}/notifications/notifications/${e(id)}`, { method: "DELETE" }),
  prefs: () => request<Obj>(`${V1}/notifications/notifications/preferences`),
  patchPrefs: (b: Obj) => request<Obj>(`${V1}/notifications/notifications/preferences`, { method: "PATCH", body: b }),
};

/* ---------- pages ---------- */
export interface Page { id: string; title: string; owner: string; blocks: unknown[]; version: number; updated_at: number }
export const pages = {
  list: () => request<Page[] | { pages: Page[] }>(`${V1}/pages`),
  get: (id: string) => request<Page>(`${V1}/pages/${e(id)}`),
  create: (title: string, blocks: unknown[] = []) => request<Page>(`${V1}/pages`, { method: "POST", body: { title, blocks } }),
  update: (id: string, b: { title?: string; blocks?: unknown[] }) => request<Page>(`${V1}/pages/${e(id)}`, { method: "PATCH", body: b }),
  htmlUrl: (id: string) => `${V1}/pages/${e(id)}/html`,
  share: (id: string) => request<{ token?: string; url?: string }>(`${V1}/pages/${e(id)}/share`, { method: "POST" }),
};

/* ---------- box ---------- */
export const box = {
  create: () => request<{ id: string } & Obj>(`${V1}/box`, { method: "POST" }),
  session: (bid: string) => request<{ session_id?: string; id?: string } & Obj>(`${V1}/box/${e(bid)}/sessions`, { method: "POST" }),
  run: (bid: string, sid: string, command: string) => request<{ stdout?: string; stderr?: string; exit_code?: number } & Obj>(`${V1}/box/${e(bid)}/sessions/${e(sid)}/run`, { method: "POST", body: { command } }),
  files: (bid: string, path = "") => request<string[] | { files: string[] }>(`${V1}/box/${e(bid)}/files${qs({ path })}`),
  write: (bid: string, path: string, text: string) => request<Obj>(`${V1}/box/${e(bid)}/files`, { method: "PUT", body: { path, text } }),
  read: (bid: string, path: string) => request<unknown>(`${V1}/box/${e(bid)}/file${qs({ path })}`),
  stop: (bid: string) => request<Obj>(`${V1}/box/${e(bid)}/stop`, { method: "POST" }),
};

/* ---------- machines ---------- */
export interface Machine { id: string; name: string; platform: string; paired_at?: number }
export const machines = {
  list: () => request<Machine[] | { machines: Machine[] }>(`${V1}/machines`),
  pairing: () => request<{ code: string } & Obj>(`${V1}/machines/pairing`, { method: "POST" }),
  pair: (code: string, name: string, platform: string) => request<Machine>(`${V1}/machines/pair`, { method: "POST", body: { code, name, platform } }),
  action: (mid: string, action: string, payload: Obj = {}) => request<Obj>(`${V1}/machines/${e(mid)}/actions`, { method: "POST", body: { action, payload } }),
  revoke: (mid: string) => request<Obj>(`${V1}/machines/${e(mid)}/revoke`, { method: "POST" }),
};

/* ---------- comms ---------- */
export interface Draft { id: string; channel: string; to: string; subject: string; body: string; status?: string }
export const comms = {
  inbox: (channel = "email") => request<unknown>(`${V1}/comms/inbox${qs({ channel })}`),
  drafts: () => request<Draft[] | { drafts: Draft[] }>(`${V1}/comms/drafts`),
  draft: (b: { channel: string; to: string; subject: string; body: string }) => request<Draft>(`${V1}/comms/drafts`, { method: "POST", body: b }),
  requestSend: (id: string) => request<ApprovalCard | Obj>(`${V1}/comms/drafts/${e(id)}/send`, { method: "POST" }),
};

/* ---------- voice ---------- */
export const voice = {
  memos: () => request<unknown>(`${V1}/voice/memos`),
  memo: (audio_b64: string, title = "", language = "en") => request<Obj>(`${V1}/voice/memos`, { method: "POST", body: { audio_b64, title, language } }),
  tts: (text: string, voiceName = "default") => request<unknown>(`${V1}/voice/tts`, { method: "POST", body: { text, voice: voiceName } }),
  startCall: (purpose = "") => request<{ id: string } & Obj>(`${V1}/voice/calls`, { method: "POST", body: { purpose } }),
  endCall: (cid: string) => request<Obj>(`${V1}/voice/calls/${e(cid)}/end`, { method: "POST" }),
};

/* ---------- teammates ---------- */
export interface Bot { id: string; name: string; owner: string; instructions?: string; shared_with?: string[] }
export const teammates = {
  bots: () => request<Bot[] | { bots: Bot[] }>(`${V1}/teammates/bots`),
  createBot: (name: string, instructions = "") => request<Bot>(`${V1}/teammates/bots`, { method: "POST", body: { name, instructions } }),
  share: (bid: string, user: string) => request<Obj>(`${V1}/teammates/bots/${e(bid)}/share`, { method: "POST", body: { user } }),
  createRoom: (title: string, members: string[]) => request<{ id: string } & Obj>(`${V1}/teammates/rooms`, { method: "POST", body: { title, members } }),
  room: (rid: string) => request<{ id: string; title: string; members: string[]; messages: { sender: string; text: string }[] }>(`${V1}/teammates/rooms/${e(rid)}`),
  post: (rid: string, text: string) => request<Obj>(`${V1}/teammates/rooms/${e(rid)}/messages`, { method: "POST", body: { text } }),
};

/* ---------- coding ---------- */
export const coding = {
  open: (root: string) => request<{ id: string } & Obj>(`${V1}/coding/workspaces`, { method: "POST", body: { root } }),
  tree: (wid: string, path = "") => request<unknown>(`${V1}/coding/workspaces/${e(wid)}/tree${qs({ path })}`),
  read: (wid: string, path: string) => request<{ text?: string; content?: string } & Obj>(`${V1}/coding/workspaces/${e(wid)}/file${qs({ path })}`),
  launch: (repo: string, task: string) => request<{ id: string } & Obj>(`${V1}/coding/agents`, { method: "POST", body: { repo, task } }),
  requestPr: (jid: string, title: string) => request<Obj>(`${V1}/coding/agents/${e(jid)}/pr`, { method: "POST", body: { title } }),
};

/* ---------- commerce ---------- */
export interface Product { sku: string; title?: string; name?: string; price?: number }
export const commerce = {
  search: (q: string) => request<Product[] | { results: Product[] }>(`${V1}/commerce/search${qs({ q })}`),
  addItem: (cid: string, sku: string, quantity = 1) => request<unknown>(`${V1}/commerce/carts/${e(cid)}/items`, { method: "POST", body: { sku, quantity } }),
  checkout: (cid: string, payment_ref = "") => request<Obj>(`${V1}/commerce/carts/${e(cid)}/checkout`, { method: "POST", body: { payment_ref } }),
  book: (kind: string, details: Obj) => request<Obj>(`${V1}/commerce/bookings`, { method: "POST", body: { kind, details } }),
};

/* ---------- auth (password/token only travel in request bodies) ---------- */
export interface User { id: string; email: string; role: string; org?: string }
export const auth = {
  login: (email: string, password: string) => request<Obj>(`${V1}/auth/login`, { method: "POST", body: { email, password } }),
  me: () => request<User>(`${V1}/auth/me`),
  createUser: (email: string, password: string, role = "member") => request<User>(`${V1}/auth/users`, { method: "POST", body: { email, password, role } }),
  createToken: (name: string) => request<{ token?: string } & Obj>(`${V1}/auth/tokens`, { method: "POST", body: { name } }),
  externalLogin: (provider: string, account: string) => request<Obj>(`${V1}/auth/external-login`, { method: "POST", body: { provider, account } }),
};

/* ---------- billing ---------- */
export const billing = {
  plans: () => request<unknown>(`${V1}/billing/plans`),
  account: (acct: string) => request<Obj>(`${V1}/billing/accounts/${e(acct)}`),
  requestPlan: (acct: string, plan: string) => request<Obj>(`${V1}/billing/accounts/${e(acct)}/plan`, { method: "POST", body: { plan } }),
};

/** Normalise list endpoints that may return a bare array or {key: [...]}. */
export function asList<T>(data: unknown, key?: string): T[] {
  if (Array.isArray(data)) return data as T[];
  if (data && typeof data === "object") {
    const d = data as Obj;
    if (key && Array.isArray(d[key])) return d[key] as T[];
    const first = Object.values(d).find(Array.isArray);
    if (first) return first as T[];
  }
  return [];
}

/* ---------- /ws event socket (tmi/events/ws.py protocol) ---------- */
export interface BusEvent { type: string; topic?: string; data?: unknown; id?: number; ts?: number }
export interface SockLike { readyState: number; send(d: string): void; close(): void; onopen: (() => void) | null; onmessage: ((ev: { data: string }) => void) | null; onclose: (() => void) | null }

export class EventSocket {
  private sock: SockLike | null = null;
  private retry = 0;
  private closed = false;
  private everOpened = false;
  private timer: ReturnType<typeof setInterval> | null = null;
  constructor(private readonly topics: string[], private readonly onEvent: (e: BusEvent) => void,
    private readonly factory: (url: string) => SockLike = (u) => new WebSocket(u) as unknown as SockLike, private readonly path = "/ws") {}
  static url(path: string): string {
    const l = window.location;
    return `${l.protocol === "https:" ? "wss" : "ws"}://${l.host}${path}`;
  }
  start(): this {
    if (this.sock || this.closed) return this;
    const s = this.factory(EventSocket.url(this.path));
    this.sock = s;
    s.onopen = () => {
      this.retry = 0;
      this.everOpened = true;
      s.send(JSON.stringify({ type: "subscribe", topics: this.topics }));
      this.timer = setInterval(() => { if (s.readyState === 1) s.send(JSON.stringify({ type: "ping" })); }, 25000);
    };
    s.onmessage = (ev) => {
      try { const m = JSON.parse(ev.data) as BusEvent; if (m.type === "event") this.onEvent(m); } catch { /* ignore bad frame */ }
    };
    s.onclose = () => {
      this.sock = null;
      if (this.timer) clearInterval(this.timer);
      if (this.closed) return;
      // Backend without WebSocket support: stop after two failed attempts (screens still poll).
      if (!this.everOpened && this.retry >= 1) { this.closed = true; return; }
      setTimeout(() => this.start(), Math.min(15000, 500 * 2 ** this.retry++));
    };
    return this;
  }
  stop(): void { this.closed = true; if (this.timer) clearInterval(this.timer); this.sock?.close(); this.sock = null; }
}
