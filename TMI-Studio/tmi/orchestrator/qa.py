"""Security & QA validation of a task's outputs.

Deterministic first: every subtask completed, its own validation rules hold, every recorded evidence
check (tool results verified by tmi.task_records) passed, and no output claims an action that no tool
confirmed. An optional model review (the security_qa agent, no tools) can only add failures; it can
never approve, grant or unblock anything.
"""

from __future__ import annotations

import json
import re

CLAIM = re.compile(r"\b(i(?:'ve| have)?|successfully|has been|have been|was)\s+(?:\w+\s+)?"
                   r"(generated|created|saved|sent|uploaded|published|deployed|posted|emailed|purchased|"
                   r"deleted|installed|executed|applied)\b", re.I)


def _check(cid: str, passed: bool, detail: str, subtask_id: str = "") -> dict:
    return {"id": cid, "passed": bool(passed), "detail": detail[:300], "subtask_id": subtask_id}


def check_output(sub: dict) -> list[dict]:
    """The subtask's own validation rules (also used for per-attempt retry decisions)."""
    sid, out = sub["id"], str(sub.get("output") or "")
    rules = sub.get("validation") or {}
    checks = []
    if rules.get("non_empty", True):
        checks.append(_check(f"{sid}.non_empty", bool(out.strip()), "output present" if out.strip() else "empty output", sid))
    if rules.get("min_chars"):
        checks.append(_check(f"{sid}.min_chars", len(out) >= rules["min_chars"],
                             f"{len(out)} chars (min {rules['min_chars']})", sid))
    if rules.get("max_chars"):
        checks.append(_check(f"{sid}.max_chars", len(out) <= rules["max_chars"],
                             f"{len(out)} chars (max {rules['max_chars']})", sid))
    for word in rules.get("must_include") or []:
        checks.append(_check(f"{sid}.includes.{word[:20]}", word.lower() in out.lower(),
                             f"mentions {word!r}" if word.lower() in out.lower() else f"missing {word!r}", sid))
    if rules.get("json"):
        try:
            json.loads(out)
            ok, detail = True, "valid JSON"
        except ValueError as exc:
            ok, detail = False, f"invalid JSON: {exc}"
        checks.append(_check(f"{sid}.json", ok, detail, sid))
    return checks


def _claims(sub: dict) -> list[dict]:
    out = str(sub.get("output") or "")
    m = CLAIM.search(out)
    if not m:
        return []
    confirmed = any(s.get("status") == "done" for s in sub.get("steps") or [])
    return [_check(f"{sub['id']}.claims_evidence", confirmed,
                   ("claim backed by a successful tool step" if confirmed
                    else f"output claims '{m.group(0)}' but no tool confirmed it"), sub["id"])]


def validate(task: dict, evidence_for=None) -> dict:
    """{"passed": bool, "checks": [...], "failed_subtasks": [...]}; ``evidence_for(sid)`` -> task_records checks."""
    checks: list[dict] = []
    for sub in task["subtasks"]:
        sid = sub["id"]
        checks.append(_check(f"{sid}.completed", sub["status"] == "completed", f"status {sub['status']}", sid))
        if sub["status"] != "completed":
            continue
        checks += check_output(sub)
        records = list(evidence_for(sid) if evidence_for else []) or list(sub.get("evidence") or [])
        for ev in records:
            checks.append(_check(f"{sid}.evidence.{ev.get('tool', '')}.{ev.get('id', '')}", ev.get("passed", False),
                                 str(ev.get("detail", "")), sid))
        checks += _claims(sub)
    failed = sorted({c["subtask_id"] for c in checks if not c["passed"] and c["subtask_id"]})
    return {"passed": all(c["passed"] for c in checks), "checks": checks, "failed_subtasks": failed}


def review_prompt(task: dict) -> str:
    parts = [f"Owner request: {task['request'][:2000]}"]
    for s in task["subtasks"]:
        parts.append(f"[{s['id']}] {s['title']} (expected: {s.get('expected_output', '')[:300]})\n"
                     f"{str(s.get('output') or '')[:2500]}")
    return "\n\n".join(parts) + '\n\nReply with ONLY JSON: {"passed": true|false, "issues": ["..."]}'


def parse_review(text: str) -> dict:
    from tmi.orchestrator.plan import extract_json
    try:
        data = extract_json(text)
    except ValueError:
        return {"passed": False, "issues": ["QA review reply was not JSON"]}
    issues = [str(i)[:300] for i in (data.get("issues") or [])][:10] if isinstance(data, dict) else []
    return {"passed": bool(isinstance(data, dict) and data.get("passed") is True), "issues": issues}
