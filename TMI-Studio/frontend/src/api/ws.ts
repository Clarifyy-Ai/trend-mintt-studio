/**
 * §7.3 WebSocket client: one socket per client, JSON frames {type, id, ts, data}, topic subscriptions,
 * per-topic seq tracking for replay (subscribe {since_seq}), ping keep-alive and exponential reconnect.
 * Feature-flagged off (see features.ts) until the backend serves /ws.
 */
export interface WsFrame { type: string; id?: string; ts?: string; seq?: number; topic?: string; data?: Record<string, unknown> }
type Listener = (frame: WsFrame) => void;

export interface SocketLike {
  readyState: number;
  send(data: string): void;
  close(): void;
  onopen: ((ev: Event) => void) | null;
  onmessage: ((ev: MessageEvent<string>) => void) | null;
  onclose: ((ev: CloseEvent) => void) | null;
  onerror: ((ev: Event) => void) | null;
}

export class WsClient {
  private sock: SocketLike | null = null;
  private listeners = new Map<string, Set<Listener>>();
  private seq = new Map<string, number>();
  private retry = 0;
  private pingTimer: ReturnType<typeof setInterval> | null = null;
  private closed = false;
  private counter = 0;

  constructor(private readonly url: string, private readonly factory: (url: string) => SocketLike = (u) => new WebSocket(WsClient.absolute(u)) as unknown as SocketLike) {}

  static absolute(u: string): string {
    if (/^wss?:/.test(u)) return u;
    const loc = window.location;
    return `${loc.protocol === "https:" ? "wss" : "ws"}://${loc.host}${u.startsWith("/") ? u : `/${u}`}`;
  }

  private connect(): void {
    if (this.sock || this.closed) return;
    const s = this.factory(this.url);
    this.sock = s;
    s.onopen = () => {
      this.retry = 0;
      for (const topic of this.listeners.keys()) this.sendSubscribe(topic);
      this.pingTimer = setInterval(() => this.send("ping", {}), 25000);
    };
    s.onmessage = (ev) => {
      let frame: WsFrame;
      try { frame = JSON.parse(ev.data) as WsFrame; } catch { return; }
      if (frame.topic && typeof frame.seq === "number") this.seq.set(frame.topic, frame.seq);
      const targets = frame.topic ? [frame.topic] : [...this.listeners.keys()];
      for (const t of targets) this.listeners.get(t)?.forEach((fn) => fn(frame));
    };
    s.onclose = () => {
      this.sock = null;
      if (this.pingTimer) clearInterval(this.pingTimer);
      if (this.closed || this.listeners.size === 0) return;
      const delay = Math.min(15000, 500 * 2 ** this.retry++);
      setTimeout(() => this.connect(), delay);
    };
    s.onerror = () => s.close();
  }

  private send(type: string, data: Record<string, unknown>): void {
    if (this.sock && this.sock.readyState === 1) {
      this.sock.send(JSON.stringify({ type, id: `c${++this.counter}`, ts: new Date().toISOString(), data }));
    }
  }

  private sendSubscribe(topic: string): void {
    const since = this.seq.get(topic);
    this.send("subscribe", since === undefined ? { topics: [topic] } : { topics: [topic], since_seq: since });
  }

  subscribe(topic: string, fn: Listener): () => void {
    let set = this.listeners.get(topic);
    if (!set) {
      set = new Set();
      this.listeners.set(topic, set);
      this.sendSubscribe(topic);
    }
    set.add(fn);
    this.connect();
    return () => {
      const cur = this.listeners.get(topic);
      cur?.delete(fn);
      if (cur && cur.size === 0) {
        this.listeners.delete(topic);
        this.send("unsubscribe", { topics: [topic] });
      }
    };
  }

  cancelRun(runId: string): void { this.send("run.cancel", { run_id: runId }); }
  decide(approvalId: string, decision: "approve" | "deny"): void { this.send("approval.decide", { approval_id: approvalId, decision }); }

  close(): void {
    this.closed = true;
    if (this.pingTimer) clearInterval(this.pingTimer);
    this.sock?.close();
    this.sock = null;
  }
}
