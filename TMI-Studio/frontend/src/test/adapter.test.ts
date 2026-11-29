import { afterEach, describe, expect, it, vi } from "vitest";
import { api, mapSseEvent, mapWsFrame, pollRun, toSettingsView } from "../api/adapter";
import { ApiError, configureHttp } from "../api/http";
import type { RunEvent } from "../api/types";

type Call = { url: string; init: RequestInit };
function fakeFetch(responses: Record<string, { status?: number; body: unknown }>) {
  const calls: Call[] = [];
  const fn = vi.fn(async (url: string, init: RequestInit = {}) => {
    calls.push({ url, init });
    const key = Object.keys(responses).find((k) => url.startsWith(k));
    const r = key ? responses[key]! : { status: 404, body: { detail: "Not Found" } };
    return new Response(JSON.stringify(r.body), { status: r.status ?? 200, headers: { "Content-Type": "application/json" } });
  });
  configureHttp({ fetch: fn as unknown as typeof fetch });
  return calls;
}

afterEach(() => configureHttp({ fetch: (i, n) => fetch(i, n) }));

describe("http + adapter", () => {
  it("sends cookie credentials and JSON bodies, never an auth header", async () => {
    const calls = fakeFetch({ "/api/conversations/c1/auto": { status: 202, body: { status: "queued", run_id: "r1" } } });
    const r = await api.conversations.send("c1", "hi");
    expect(r).toEqual({ status: "queued", run_id: "r1" });
    expect(calls[0]!.init.credentials).toBe("include");
    expect(calls[0]!.init.method).toBe("POST");
    expect(JSON.parse(String(calls[0]!.init.body))).toEqual({ text: "hi", approval_id: "" });
    expect((calls[0]!.init.headers as Record<string, string>).Authorization).toBeUndefined();
  });

  it("maps legacy {detail} and v1 {error} shapes to ApiError", async () => {
    fakeFetch({ "/api/jobs/x": { status: 400, body: { detail: "Bad job" } }, "/api/approvals": { status: 409, body: { error: { code: "conflict", message: "Busy" } } } });
    await expect(api.jobs.get("x")).rejects.toMatchObject({ status: 400, message: "Bad job" });
    await expect(api.approvals.list()).rejects.toMatchObject({ status: 409, code: "conflict", message: "Busy" });
  });

  it("resolve posts decision and value only for secrets", async () => {
    const calls = fakeFetch({ "/api/auto/runs/r1/resolve": { body: { id: "r1" } } });
    await api.runs.resolve("r1", "approve", "sk-test");
    await api.runs.resolve("r1", "deny");
    expect(JSON.parse(String(calls[0]!.init.body))).toEqual({ decision: "approve", value: "sk-test" });
    expect(JSON.parse(String(calls[1]!.init.body))).toEqual({ decision: "deny" });
  });

  it("settings view keeps only set/unset flags, dropping masked values", () => {
    const v = toSettingsView({ provider_mode: "live", budget_usd: 5, keys: { OPENAI_API_KEY: { set: true, masked: "sk-…abcd" }, GEMINI_API_KEY: { set: false, masked: "" } } });
    expect(v.keys).toEqual({ OPENAI_API_KEY: { set: true }, GEMINI_API_KEY: { set: false } });
    expect(JSON.stringify(v)).not.toContain("abcd");
  });

  it("v1 shells return null on 404 and lists otherwise", async () => {
    fakeFetch({ "/api/v1/skills": { body: { skills: [{ id: "s1", name: "Writer" }] } } });
    expect(await api.v1.list("/library")).toBeNull();
    expect(await api.v1.list("/skills")).toEqual([{ id: "s1", name: "Writer" }]);
  });

  it("budgets are flattened from {limits, spend}", async () => {
    fakeFetch({ "/api/budgets": { body: { limits: { application_usd: 3 }, spend: { application: { limit_usd: 3, spent_usd: 1, remaining_usd: 2 }, episode: {}, project: {}, provider: {}, task: {} } } } });
    const b = await api.budgets.get();
    expect(b.application.remaining_usd).toBe(2);
    expect(b.limits).toEqual({ application_usd: 3 });
  });

  it("ApiError.notAvailable is true for 404", () => {
    expect(new ApiError(404, "x").notAvailable).toBe(true);
    expect(new ApiError(500, "x").notAvailable).toBe(false);
  });
});

describe("event mapping", () => {
  it("maps SSE events", () => {
    expect(mapSseEvent("token", { turn: 1, text: "Hi" })).toEqual({ type: "token", turn: 1, text: "Hi" });
    expect(mapSseEvent("step", { index: 2, name: "web", args: "{}", status: "running" })).toEqual({ type: "step", step: { index: 2, name: "web", args: "{}", status: "running" } });
    expect(mapSseEvent("approval", { pending: null })).toEqual({ type: "pending", pending: null });
    expect(mapSseEvent("done", { status: "done" })).toEqual({ type: "done", status: "done" });
    expect(mapSseEvent("weird", {})).toBeNull();
  });
  it("maps WS frames", () => {
    expect(mapWsFrame({ type: "run.token", data: { delta: "a" } })).toMatchObject({ type: "token", text: "a" });
    expect(mapWsFrame({ type: "run.cancelled" })).toEqual({ type: "done", status: "cancelled" });
  });
  it("polling emits snapshot, final, done", async () => {
    const view = { id: "r1", status: "done", steps: [], pending: null, final: "All set", media: ["/media/a.png"], error: "", notice: "", stream_text: "" };
    fakeFetch({ "/api/auto/runs/r1": { body: view } });
    const events: RunEvent[] = [];
    await new Promise<void>((resolve) => pollRun("r1", (e) => { events.push(e); if (e.type === "done") resolve(); }, 1));
    expect(events.map((e) => e.type)).toEqual(["snapshot", "final", "done"]);
  });
});
