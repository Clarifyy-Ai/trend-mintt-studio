import { describe, expect, it } from "vitest";
import { initialRun, runReducer } from "../state/chatReducer";
import type { RunEvent } from "../api/types";

const play = (events: RunEvent[]) => events.reduce(runReducer, initialRun("r1"));

describe("runReducer", () => {
  it("accumulates tokens within a turn and resets on a new turn", () => {
    const s = play([{ type: "token", turn: 1, text: "Hel" }, { type: "token", turn: 1, text: "lo" }]);
    expect(s.text).toBe("Hello");
    expect(play([{ type: "token", turn: 1, text: "old" }, { type: "token", turn: 2, text: "new" }]).text).toBe("new");
  });

  it("adds and updates steps by index; a new step clears streamed text", () => {
    const s = play([
      { type: "token", turn: 1, text: "thinking" },
      { type: "step", step: { index: 0, name: "image", args: "{}", status: "running" } },
      { type: "step", step: { index: 0, name: "image", args: "{}", status: "done", result: "ok" } },
    ]);
    expect(s.steps).toHaveLength(1);
    expect(s.steps[0]!.status).toBe("done");
    expect(s.text).toBe("");
  });

  it("tracks pending approvals and clears them on final", () => {
    const pending = { kind: "spend" as const, approval: { id: "a1", kind: "spend", status: "pending", amount_usd: 0.04, amount_inr: 3.4 } };
    let s = play([{ type: "pending", pending }]);
    expect(s.status).toBe("awaiting_approval");
    expect(s.pending).toEqual(pending);
    s = runReducer(s, { type: "pending", pending: null });
    expect(s.status).toBe("running");
    s = runReducer(s, { type: "final", final: "Done", media: ["/media/x.png"], notice: "", status: "done" });
    expect(s).toMatchObject({ final: "Done", media: ["/media/x.png"], pending: null, status: "done" });
  });

  it("applies poll snapshots", () => {
    const s = play([{ type: "snapshot", view: { id: "r1", status: "running", steps: [{ name: "web", args: "", status: "running" }], pending: null, final: "", media: [], error: "", notice: "", stream_text: "partial" } }]);
    expect(s.steps[0]).toMatchObject({ index: 0, name: "web" });
    expect(s.text).toBe("partial");
  });

  it("records errors with partial output and ignores events after done", () => {
    let s = play([{ type: "error", error: "boom", partial: "half" }, { type: "done", status: "error" }]);
    expect(s).toMatchObject({ error: "boom", final: "half", status: "error", done: true });
    s = runReducer(s, { type: "token", turn: 9, text: "late" });
    expect(s.text).toBe("");
  });

  it("marks cancelled runs", () => {
    expect(play([{ type: "done", status: "cancelled" }]).status).toBe("cancelled");
  });
});
