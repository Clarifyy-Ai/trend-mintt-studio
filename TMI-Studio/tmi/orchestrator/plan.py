"""Chief of Staff planning: request -> validated, bounded JSON plan (or a single-agent fallback)."""

from __future__ import annotations

import json
import re
from typing import Any

from tmi.llm.types import ChatRequest
from tmi.orchestrator.agents import PLANNER_ID, QA_ID, best_role

MAX_SUBTASKS = 12
MAX_DEPS = 8
ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,15}$")
VALIDATION_KEYS = {"non_empty", "min_chars", "max_chars", "must_include", "json"}
TEXT_LIMITS = {"title": 120, "inputs": 4000, "expected_output": 600}


class PlanError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def _validation(raw: Any, problems: list[str], where: str) -> dict:
    if raw in (None, "", {}):
        return {"non_empty": True}
    if isinstance(raw, str):  # planners often write prose; keep it as a soft note
        return {"non_empty": True, "note": raw[:300]}
    if not isinstance(raw, dict):
        problems.append(f"{where}.validation must be an object")
        return {"non_empty": True}
    out: dict = {"non_empty": True}
    for key, value in raw.items():
        if key == "note":
            out["note"] = str(value)[:300]
        elif key not in VALIDATION_KEYS:
            problems.append(f"{where}.validation has unknown key {key!r}")
        elif key in ("non_empty", "json"):
            out[key] = bool(value)
        elif key in ("min_chars", "max_chars"):
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 200_000:
                problems.append(f"{where}.validation.{key} must be an integer 0..200000")
            else:
                out[key] = value
        elif key == "must_include":
            if not isinstance(value, list) or len(value) > 10 or not all(isinstance(v, str) and v for v in value):
                problems.append(f"{where}.validation.must_include must be up to 10 strings")
            else:
                out[key] = [v[:80] for v in value]
    return out


def validate_plan(raw: Any, agent_ids: set[str], *, max_subtasks: int = MAX_SUBTASKS) -> dict:
    """Normalise a planner's JSON. Raises PlanError with every problem found."""
    problems: list[str] = []
    if not isinstance(raw, dict):
        raise PlanError(["plan must be a JSON object"])
    subs = raw.get("subtasks")
    if not isinstance(subs, list) or not subs:
        raise PlanError(["plan.subtasks must be a non-empty list"])
    if len(subs) > min(max_subtasks, MAX_SUBTASKS):
        raise PlanError([f"plan has {len(subs)} subtasks; the limit is {min(max_subtasks, MAX_SUBTASKS)}"])
    out_subs: list[dict] = []
    seen: set[str] = set()
    for i, s in enumerate(subs):
        where = f"subtasks[{i}]"
        if not isinstance(s, dict):
            problems.append(f"{where} must be an object")
            continue
        sid = str(s.get("id") or f"s{i + 1}")
        if not ID_RE.match(sid):
            problems.append(f"{where}.id {sid!r} is invalid")
        if sid in seen:
            problems.append(f"{where}.id {sid!r} is duplicated")
        seen.add(sid)
        agent = str(s.get("agent") or s.get("agent_id") or "")
        if agent not in agent_ids:
            problems.append(f"{where}.agent {agent!r} is unknown")
        elif agent == QA_ID:
            problems.append(f"{where}: {QA_ID} validates at the end and cannot be assigned work")
        deps = s.get("depends_on") or []
        if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps) or len(deps) > MAX_DEPS:
            problems.append(f"{where}.depends_on must be a list of up to {MAX_DEPS} subtask ids")
            deps = []
        item = {"id": sid, "agent_id": agent, "depends_on": list(dict.fromkeys(deps)),
                "validation": _validation(s.get("validation"), problems, where)}
        for key, limit in TEXT_LIMITS.items():
            value = s.get(key, "")
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False)
            item[key] = str(value or "")[:limit]
        if not item["inputs"].strip():
            problems.append(f"{where}.inputs is empty")
        item["title"] = item["title"] or item["inputs"][:60]
        out_subs.append(item)
    ids = {s["id"] for s in out_subs}
    for s in out_subs:
        for d in s["depends_on"]:
            if d == s["id"]:
                problems.append(f"{s['id']} depends on itself")
            elif d not in ids:
                problems.append(f"{s['id']} depends on unknown {d!r}")
    if not problems and _has_cycle(out_subs):
        problems.append("depends_on has a cycle")
    if problems:
        raise PlanError(problems)
    return {"summary": str(raw.get("summary") or "")[:500], "subtasks": out_subs}


def _has_cycle(subs: list[dict]) -> bool:
    deps = {s["id"]: set(s["depends_on"]) for s in subs}
    done: set[str] = set()
    while True:
        ready = [k for k, v in deps.items() if k not in done and v <= done]
        if not ready:
            return len(done) != len(deps)
        done.update(ready)


def single_plan(request: str, agent_id: str = "") -> dict:
    agent = agent_id or best_role(request)
    return {"summary": "Single-agent run", "subtasks": [
        {"id": "s1", "title": request.strip()[:60] or "Request", "agent_id": agent, "inputs": request.strip()[:4000],
         "depends_on": [], "expected_output": "A complete answer to the request.",
         "validation": {"non_empty": True}}]}


def extract_json(text: str) -> Any:
    """First JSON object in a model reply (handles ```json fences and leading prose)."""
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object in the reply")
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[start:i + 1])
    raise ValueError("unterminated JSON object")


def planner_prompt(agents: list[dict], max_subtasks: int) -> str:
    roster = "\n".join(f"- {a['id']}: {a['name']} - {a['description']} (tools: {', '.join(a['tools']) or 'none'})"
                       for a in agents if a["id"] != QA_ID)
    return (
        "You are the Chief of Staff of a team of AI agents. Turn the owner's request into a short plan. "
        f"Use at most {max_subtasks} subtasks (prefer 2-5). Subtasks that do not need each other's results "
        "must not depend on each other so they can run in parallel. The results of a subtask's depends_on "
        "are given to it automatically. Reply with ONLY one JSON object, no prose:\n"
        '{"summary": "one line", "subtasks": [{"id": "s1", "title": "short", "agent": "<agent id>", '
        '"inputs": "exact instructions for the agent", "depends_on": [], '
        '"expected_output": "what a good result looks like", '
        '"validation": {"non_empty": true, "min_chars": 40, "must_include": []}}]}\n'
        f"Agents:\n{roster}")


def plan_with_llm(llm, request: str, agents: list[dict], *, max_subtasks: int, context: str = "") -> tuple[dict, list[str]]:
    """Ask the planner (one repair turn). Returns (plan, notes); raises PlanError when both attempts fail."""
    ids = {a["id"] for a in agents}
    messages = [{"role": "system", "content": planner_prompt(agents, max_subtasks)},
                {"role": "user", "content": (context + "\n\n" if context else "") + "Request:\n" + request[:6000]}]
    notes: list[str] = []
    problems: list[str] = []
    for attempt in range(2):
        response = llm.complete(ChatRequest(messages=list(messages), tools=[], temperature=0.2, max_tokens=1500))
        try:
            return validate_plan(extract_json(response.text), ids, max_subtasks=max_subtasks), notes
        except PlanError as exc:
            problems = exc.problems
        except ValueError as exc:
            problems = [str(exc)]
        notes.append(f"planner attempt {attempt + 1} invalid: {'; '.join(problems)[:300]}")
        messages += [{"role": "assistant", "content": response.text[:4000]},
                     {"role": "user", "content": "That plan is invalid: " + "; ".join(problems)[:1500]
                      + ". Reply with ONLY the corrected JSON object."}]
    raise PlanError(problems)
