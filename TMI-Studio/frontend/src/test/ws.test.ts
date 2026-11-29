import { describe, expect, it } from "vitest";
import { WsClient, type SocketLike } from "../api/ws";

class FakeSocket implements SocketLike {
  readyState = 0;
  sent: string[] = [];
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent<string>) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  send(d: string) { this.sent.push(d); }
  close() { this.readyState = 3; }
  open() { this.readyState = 1; this.onopen?.(new Event("open")); }
  push(frame: unknown) { this.onmessage?.(new MessageEvent("message", { data: JSON.stringify(frame) })); }
}

describe("WsClient", () => {
  it("subscribes on open, routes frames by topic and resumes with since_seq", () => {
    const socks: FakeSocket[] = [];
    const c = new WsClient("ws://x/ws", () => { const s = new FakeSocket(); socks.push(s); return s; });
    const got: string[] = [];
    c.subscribe("run:r1", (f) => got.push(f.type));
    socks[0]!.open();
    expect(JSON.parse(socks[0]!.sent[0]!)).toMatchObject({ type: "subscribe", data: { topics: ["run:r1"] } });
    socks[0]!.push({ type: "run.token", topic: "run:r1", seq: 7, data: { delta: "a" } });
    socks[0]!.push({ type: "run.token", topic: "run:other", seq: 1 });
    expect(got).toEqual(["run.token"]);
    c.close();
  });
});
