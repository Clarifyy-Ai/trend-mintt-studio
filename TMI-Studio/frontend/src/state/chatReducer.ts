/** Pure reducer for one live agent run. Consumes normalised RunEvents from SSE, polling or WS. */
import type { Pending, RunEvent, RunStep } from "../api/types";

export interface LiveRun {
  runId: string;
  steps: RunStep[];
  pending: Pending | null;
  /** Streamed text of the current model turn (reset when a new turn or a new step starts). */
  text: string;
  turn: number;
  final: string | null;
  media: string[];
  notice: string;
  status: string;
  error: string;
  done: boolean;
}

export function initialRun(runId: string): LiveRun {
  return { runId, steps: [], pending: null, text: "", turn: 0, final: null, media: [], notice: "", status: "running", error: "", done: false };
}

export function runReducer(state: LiveRun, ev: RunEvent): LiveRun {
  if (state.done && ev.type !== "done") return state;
  switch (ev.type) {
    case "token": {
      const sameTurn = ev.turn === state.turn;
      return { ...state, turn: ev.turn, text: (sameTurn ? state.text : "") + ev.text };
    }
    case "step": {
      const steps = state.steps.slice();
      steps[ev.step.index] = ev.step;
      for (let i = 0; i < steps.length; i++) if (!steps[i]) steps[i] = { index: i, name: "…", args: "", status: "running" };
      const isNew = ev.step.index >= state.steps.length;
      return { ...state, steps, text: isNew ? "" : state.text };
    }
    case "pending":
      return { ...state, pending: ev.pending, status: ev.pending ? "awaiting_approval" : state.status === "awaiting_approval" ? "running" : state.status };
    case "snapshot": {
      const v = ev.view;
      return {
        ...state,
        steps: v.steps.map((s, index) => ({ ...s, index })),
        pending: v.pending,
        status: v.status,
        text: v.stream_text || state.text,
        media: v.media.length ? v.media : state.media,
      };
    }
    case "final":
      return { ...state, final: ev.final, media: ev.media, notice: ev.notice, status: ev.status, pending: null, text: "" };
    case "error":
      return { ...state, error: ev.error, final: ev.partial || state.final, status: "error", pending: null };
    case "done":
      return { ...state, done: true, pending: null, status: state.status === "running" || state.status === "awaiting_approval" ? String(ev.status) : state.status };
    default:
      return state;
  }
}

/** Mock replies are badged; the backend flags them per message, or with a notice/provider. */
export function isMockText(content: string): boolean {
  return /\[mock\]|mock reply|\(mock\)/i.test(content);
}
