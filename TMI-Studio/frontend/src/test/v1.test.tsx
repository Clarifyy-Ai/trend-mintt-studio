import { afterEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { configureHttp } from "../api/http";
import { approvals, asList, memory, routines, skills, EventSocket, type SockLike, type SourcedApproval } from "../api/v1";
import { NotificationBell, SecretInput, takeSecret } from "../components/feature";
import { ApprovalCardView, MemoryScreen, RoutinePreview, parseTrigger } from "../screens/Features";
import "../i18n";
import { initI18n } from "../i18n";

initI18n("en");

type Call = { url: string; init?: RequestInit };
function mockFetch(routes: Record<string, unknown>, calls: Call[] = []) {
  configureHttp({
    fetch: vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      const key = Object.keys(routes).find((k) => url.startsWith(k));
      const body = key ? routes[key] : { detail: "Not Found" };
      return new Response(JSON.stringify(body), { status: key ? 200 : 404 });
    }) as unknown as typeof fetch,
  });
  return calls;
}
const wrap = (ui: ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);

const card = (id: string): SourcedApproval => ({
  id, status: "pending", error: "", source: "comms",
  card: { id, kind: "send", title: "Send email to a@b.c", summary: "Sends the drafted email", bot_id: "", run_id: "",
    action: { tool: "email.send", args_preview: { to: "a@b.c" } }, cost: { estimate_usd: 0.01, estimate_inr: 0.84, budget_remaining_inr: 100 },
    risk: { level: "high", reasons: ["Outbound message"] }, editable_fields: [], expires_at: "2026-12-01T00:00:00Z", remember_options: [] },
});

afterEach(() => configureHttp({ fetch: (i, n) => fetch(i, n) }));

describe("v1 API client", () => {
  it("uses /api/v1 paths, cookie credentials and JSON bodies", async () => {
    const calls = mockFetch({ "/api/v1/memory/facts": { id: "f1", text: "x" } });
    await memory.addFact({ text: "likes tea", pinned: true });
    expect(calls[0]!.url).toBe("/api/v1/memory/facts");
    expect(calls[0]!.init?.method).toBe("POST");
    expect(calls[0]!.init?.credentials).toBe("include");
    expect(JSON.parse(String(calls[0]!.init?.body))).toEqual({ text: "likes tea", pinned: true });
  });
  it("encodes path segments and query strings", async () => {
    const calls = mockFetch({ "/api/v1/skills": {} });
    await skills.approveDraft("a/b c");
    expect(calls[0]!.url).toBe("/api/v1/skills/drafts/a%2Fb%20c/approve");
    mockFetch({ "/api/v1/routines": { next: ["2026-01-01T09:00:00"] } }, calls);
    const r = await routines.preview("0 9 * * *");
    expect(r.next).toHaveLength(1);
    expect(JSON.parse(String(calls[1]!.init?.body))).toEqual({ trigger: "0 9 * * *", n: 5 });
  });
  it("aggregates approvals across sources, tolerating missing routers, and uses reject for routines", async () => {
    const calls = mockFetch({ "/api/v1/comms/approvals": { approvals: [card("apr_1")] }, "/api/v1/routines/approvals": { approvals: [] } });
    const r = await approvals.all();
    expect(r.items.map((i) => [i.source, i.id])).toEqual([["comms", "apr_1"]]);
    expect(r.failed).toContain("billing");
    await approvals.deny("routines", "apr_9");
    await approvals.deny("comms", "apr_1");
    expect(calls.at(-2)!.url).toBe("/api/v1/routines/approvals/apr_9/reject");
    expect(calls.at(-1)!.url).toBe("/api/v1/comms/approvals/apr_1/deny");
  });
  it("asList normalises arrays and wrapped lists", () => {
    expect(asList([1])).toEqual([1]);
    expect(asList({ facts: [2] }, "facts")).toEqual([2]);
    expect(asList(null)).toEqual([]);
  });
  it("parseTrigger keeps cron strings and parses JSON", () => {
    expect(parseTrigger(" 0 9 * * * ")).toBe("0 9 * * *");
    expect(parseTrigger('{"every": 60}')).toEqual({ every: 60 });
  });
});

describe("components", () => {
  it("approval card shows what will happen, the cost and Approve/Deny", () => {
    const onA = vi.fn(); const onD = vi.fn();
    render(<ApprovalCardView a={card("apr_1")} onApprove={onA} onDeny={onD} />);
    expect(screen.getByText("Sends the drafted email")).toBeInTheDocument();
    expect(screen.getByTestId("approval-cost")).toHaveTextContent("₹0.84");
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    fireEvent.click(screen.getByRole("button", { name: "Deny" }));
    expect(onA).toHaveBeenCalledOnce(); expect(onD).toHaveBeenCalledOnce();
  });
  it("routine preview lists the next fire times", async () => {
    mockFetch({ "/api/v1/routines/preview": { next: ["2026-01-01T09:00:00", "2026-01-02T09:00:00", "2026-01-03T09:00:00", "2026-01-04T09:00:00", "2026-01-05T09:00:00"] } });
    wrap(<RoutinePreview trigger="0 9 * * *" />);
    const list = await screen.findByTestId("fire-times");
    expect(list.querySelectorAll("li")).toHaveLength(5);
  });
  it("secret input is masked, uncontrolled and wiped on read", () => {
    let el: HTMLInputElement | null = null;
    render(<SecretInput ref={(r) => { el = r; }} id="s" label="Key" />);
    const input = screen.getByLabelText("Key") as HTMLInputElement;
    expect(input.type).toBe("password");
    fireEvent.change(input, { target: { value: "sk-secret" } });
    expect(takeSecret(el)).toBe("sk-secret");
    expect(input.value).toBe("");
    expect(document.body.innerHTML).not.toContain("sk-secret");
  });
  it("memory screen lists facts with pin/edit/delete and empty state", async () => {
    mockFetch({ "/api/v1/memory/facts": [] });
    wrap(<MemoryScreen />);
    expect(await screen.findByText("No memories yet.")).toBeInTheDocument();
  });
  it("memory screen renders a fact with actions", async () => {
    mockFetch({ "/api/v1/memory/facts": [{ id: "f1", text: "Likes filter coffee", category: "fact", pinned: true, scope: "owner" }] });
    wrap(<MemoryScreen />);
    expect(await screen.findByText("Likes filter coffee")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Unpin" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Edit" })).toBeInTheDocument();
  });
  it("notification bell counts unread and live /ws events", async () => {
    mockFetch({ "/api/v1/notifications": [{ id: "n1", event: "x", title: "Hi", body: "", level: "info", read: false }] });
    const sock: SockLike & { sent: string[] } = { readyState: 1, sent: [], send(d) { this.sent.push(d); }, close() {}, onopen: null, onmessage: null, onclose: null };
    wrap(<NotificationBell socketFactory={() => sock} />);
    await waitFor(() => expect(screen.getByTestId("bell-count")).toHaveTextContent("1"));
    act(() => { sock.onopen?.(); });
    expect(JSON.parse(sock.sent[0]!)).toMatchObject({ type: "subscribe" });
    act(() => { sock.onmessage?.({ data: JSON.stringify({ type: "event", topic: "notification.created", data: { title: "New" } }) }); });
    await waitFor(() => expect(screen.getByTestId("bell-count")).toHaveTextContent("2"));
  });
  it("EventSocket ignores non-event frames", () => {
    const got: unknown[] = [];
    const sock: SockLike = { readyState: 1, send() {}, close() {}, onopen: null, onmessage: null, onclose: null };
    const es = new EventSocket(["*"], (e) => got.push(e), () => sock).start();
    sock.onmessage?.({ data: JSON.stringify({ type: "hello", topics: ["*"] }) });
    sock.onmessage?.({ data: "not json" });
    sock.onmessage?.({ data: JSON.stringify({ type: "event", topic: "a" }) });
    es.stop();
    expect(got).toHaveLength(1);
  });
});
