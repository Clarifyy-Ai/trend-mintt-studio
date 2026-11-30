"""Real runner for routines: runs a routine's action as an agent job.

Selection for each run (action["engine"]: "auto" | "orchestrator" | "agent"; "auto" sends skills
and tool chains to the orchestrator when it is available, and plain prompts to the agent):
  * orchestrator  tmi.orchestrator.get_orchestrator(studio).create_task(...) + .run(task_id)
                  (docs/API_ORCHESTRATOR.md), used when that package exposes it;
  * agent         tmi.auto_agent.run_scheduled(studio, job): one Auto run in the "Scheduled" chat.

Spend: the routine budget (budget_inr -> max_cost_usd; 0 = free/local models only) is the cap.
Approvals: agent/orchestrator runs pause on the existing owner approval flow (/api/approvals and
the chat confirm cards); this runner then reports {"waiting": True} and never approves anything.
Skills are expanded into the prompt from the skills registry (steps, output format, validation).

The runner is created before the Studio exists (tmi.web.v1.build_services), so the Studio is
bound later with bind_studio(); until then every run fails cleanly with "studio not ready".
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Any, Callable

log = logging.getLogger("tmi.routines.runner")


class StudioRunner:
    bind_wait_seconds = 60.0

    def __init__(self, studio=None, *, skills=None, inr_per_usd: float = 84.0):
        self.studio = studio
        self.skills = skills  # SkillRegistry or a zero-arg callable returning one
        self.inr_per_usd = inr_per_usd
        self._lock = threading.Lock()
        self._bound = threading.Event()
        if studio is not None:
            self._bound.set()

    def bind(self, studio, *, skills=None) -> "StudioRunner":
        with self._lock:
            self.studio = studio
            if skills is not None:
                self.skills = skills
            try:
                self.inr_per_usd = float(getattr(studio.settings, "inr_per_usd", 84.0) or 84.0)
            except Exception:  # noqa: BLE001
                pass
        self._bound.set()
        return self

    # --------------------------------------------------------------- prompt ---
    def _registry(self):
        reg = self.skills() if callable(self.skills) else self.skills
        if reg is None:
            from tmi.skills import default_registry
            reg = default_registry()
        return reg

    def build_prompt(self, req: dict) -> tuple[str, str | None]:
        kind = req.get("kind")
        if kind == "prompt":
            return str(req.get("prompt") or ""), None
        if kind == "skill":
            reg = self._registry()
            name = req["skill"]
            return reg.render_prompt(name, req.get("inputs") or {}), name
        step = req.get("step") or {}
        args = json.dumps(step.get("args") or {}, ensure_ascii=False)[:2000]
        return (f"Routine step: use the tool `{step.get('tool')}` with arguments {args}. "
                f"{step.get('summary') or ''} Report the result briefly."), None

    # ------------------------------------------------------------------ run ---
    def __call__(self, req: dict) -> dict:
        if self.studio is None:
            self._bound.wait(self.bind_wait_seconds)  # startup catch-up may run before binding
        studio = self.studio
        if studio is None:
            return {"ok": False, "output": "studio not ready (runner not bound yet)"}
        try:
            prompt, skill = self.build_prompt(req)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "output": f"could not prepare the run: {e}"}
        policy = req.get("policy") or {}
        cap_usd = float(policy.get("max_cost_usd") or 0.0)
        if not cap_usd and policy.get("max_cost_inr"):
            cap_usd = float(policy["max_cost_inr"]) / self.inr_per_usd
        engine = req.get("engine") or "auto"
        if engine == "auto":  # multi-step work (skills, tool chains) -> orchestrator; plain prompts -> agent
            engine = "orchestrator_if_available" if req.get("kind") in ("skill", "tools") else "agent"
        res = None
        if engine in ("orchestrator", "orchestrator_if_available"):
            res = self._via_orchestrator(studio, req, prompt, cap_usd)
            if res is None and engine == "orchestrator":
                res = {"ok": False, "output": "orchestrator is not available"}
        if res is None:
            res = self._via_agent(studio, req, prompt, cap_usd)
        if skill:
            try:
                self._registry().record_usage(skill, bool(res.get("ok")) and not res.get("waiting"),
                                              source="routine", note=str(res.get("output", ""))[:200],
                                              run_ref=req.get("run_id", ""))
            except Exception:  # noqa: BLE001
                log.debug("skill usage not recorded", exc_info=True)
        return res

    def _via_agent(self, studio, req: dict, prompt: str, cap_usd: float) -> dict:
        from tmi import auto_agent
        job = {"id": f"routine:{req.get('routine_id')}", "name": req.get("routine_name") or "Routine",
               "prompt": prompt, "max_cost_usd": round(cap_usd, 4), "agent_id": req.get("agent_id") or "",
               "require_confirm_irreversible": True}
        out = auto_agent.run_scheduled(studio, job) or {}
        status = out.get("status")
        summary = str(out.get("summary") or "")
        if status == "ok":
            return {"ok": True, "output": summary, "agent_run_id": out.get("run_id")}
        if status == "waiting":
            return {"ok": True, "waiting": True, "output": summary, "agent_run_id": out.get("run_id")}
        if status == "skipped":
            return {"ok": False, "output": summary or "skipped"}
        return {"ok": False, "output": summary or "agent run failed"}

    def _via_orchestrator(self, studio, req: dict, prompt: str, cap_usd: float) -> dict | None:
        try:
            from tmi.orchestrator import get_orchestrator  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - package missing or still being built
            return None
        try:
            orch = get_orchestrator(studio)
            if not (callable(getattr(orch, "create_task", None)) and callable(getattr(orch, "run", None))):
                return None
            task = orch.create_task(prompt, mode="auto", limits={"max_spend_usd": round(cap_usd, 4)})
        except TypeError:
            return None  # API shape differs from docs/API_ORCHESTRATOR.md: fall back to the agent
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "output": f"orchestrator error: {type(e).__name__}: {e}"}
        tid = task.get("id") if isinstance(task, dict) else getattr(task, "id", "")
        try:
            done = orch.run(tid)
            if not isinstance(done, dict):
                getter = getattr(orch, "get_task", None) or getattr(orch, "get", None)
                done = getter(tid) if getter else {}
        except Exception as e:  # noqa: BLE001 - never fall back after a task was created (no double run)
            return {"ok": False, "output": f"orchestrator error: {type(e).__name__}: {e}", "task_id": tid}
        status = (done or {}).get("status", "")
        final = str(((done or {}).get("outputs") or {}).get("final") or "")
        usd = float(((done or {}).get("usage") or {}).get("cost_usd") or 0)
        cost_inr = round(usd * self.inr_per_usd, 2)
        if status == "completed":
            return {"ok": True, "output": final, "cost_inr": cost_inr, "task_id": tid}
        if status in ("awaiting_approval", "paused", "needs_user_input"):
            return {"ok": True, "waiting": True, "output": f"orchestrator task {tid} is {status}",
                    "cost_inr": cost_inr, "task_id": tid}
        return {"ok": False, "output": f"orchestrator task {tid} {status or 'failed'}", "cost_inr": cost_inr,
                "task_id": tid}


_default: StudioRunner | None = None
_default_lock = threading.Lock()


def default_runner() -> StudioRunner:
    global _default
    with _default_lock:
        if _default is None:
            _default = StudioRunner()
        return _default


def bind_studio(studio, *, skills: Any = None) -> StudioRunner:
    return default_runner().bind(studio, skills=skills)


__all__ = ["StudioRunner", "default_runner", "bind_studio"]

Runner = Callable[[dict], dict]
