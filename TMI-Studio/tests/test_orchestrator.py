"""Orchestrator: plan schema, scheduling order, bounds, retry/resume from checkpoints, cancel,
approval bubbling and Security & QA. All offline: fake LLMs injected through llm_factory."""

from __future__ import annotations

import json
import threading
import time

import pytest

from tmi.agent.runtime import AgentTool
from tmi.llm.types import ChatResponse, ToolCall, Usage
from tmi.orchestrator import Orchestrator, PlanError, assess, validate_plan
from tmi.orchestrator.agents import BUILTIN_IDS, QA_ID
from tmi.orchestrator.engine import TRANSITIONS
from tmi.orchestrator.plan import extract_json

IDS = set(BUILTIN_IDS)


def resp(text="", calls=(), tokens=(10, 5)):
    tc = [ToolCall(c.get("id", f"c{i}"), c["name"], c.get("arguments") or {}) for i, c in enumerate(calls)]
    return ChatResponse(text, tc, Usage(*tokens), "tool_calls" if tc else "stop", "fake", "fake-1", cost_usd=0.0)


def plan_json(*subs, summary="test plan"):
    return json.dumps({"summary": summary, "subtasks": list(subs)})


def sub(id_, agent="research", deps=(), inputs=None, validation=None):
    return {"id": id_, "title": f"do {id_}", "agent": agent, "inputs": inputs or f"work for {id_}",
            "depends_on": list(deps), "expected_output": "text", "validation": validation or {"non_empty": True}}


class Fake:
    """Routes by purpose/subtask; records every call (thread-safe) with timestamps."""

    def __init__(self, plan=None, answers=None, delay=0.0):
        self.plan, self.answers, self.delay = plan, answers or {}, delay
        self.calls: list[tuple[str, float, float]] = []
        self.lock = threading.Lock()

    def factory(self, *, task, subtask, agent, purpose):
        fake = self

        class LLM:
            provider, model = "fake", "fake-1"

            def complete(self, request, **kw):
                key = "plan" if purpose == "plan" else ("qa" if purpose == "qa" else subtask["id"])
                start = time.monotonic()
                if fake.delay and key not in ("plan", "qa"):
                    time.sleep(fake.delay)
                answer = fake.plan if key == "plan" else fake.answers.get(key, f"result of {key} " * 5)
                if callable(answer):
                    answer = answer(request)
                with fake.lock:
                    fake.calls.append((key, start, time.monotonic()))
                return answer if isinstance(answer, ChatResponse) else resp(answer)
        return LLM()

    def count(self, key):
        return sum(1 for c in self.calls if c[0] == key)


def make(tmp_path, fake, tools=None):
    return Orchestrator(data_dir=tmp_path, llm_factory=fake.factory, tools=tools or {})


ORCH_REQ = "Research the topic, then write a report, then make slides with a team of agents"


# ---------------------------------------------------------------- planning schema
def test_plan_schema_validation():
    good = validate_plan(json.loads(plan_json(sub("s1"), sub("s2", "document", ["s1"]))), IDS)
    assert [s["id"] for s in good["subtasks"]] == ["s1", "s2"] and good["subtasks"][1]["depends_on"] == ["s1"]
    bad_cases = [
        {"subtasks": []},
        {"subtasks": [sub("s1", agent="nobody")]},
        {"subtasks": [sub("s1"), sub("s1")]},
        {"subtasks": [sub("s1", deps=["s9"])]},
        {"subtasks": [sub("s1", deps=["s2"]), sub("s2", deps=["s1"])]},  # cycle
        {"subtasks": [sub("s1", agent=QA_ID)]},                          # QA cannot be assigned work
        {"subtasks": [sub("s1", validation={"evil": 1})]},
        {"subtasks": [sub(f"s{i}") for i in range(1, 15)]},              # bounded size
        {"subtasks": [dict(sub("s1"), inputs="  ")]},
    ]
    for raw in bad_cases:
        with pytest.raises(PlanError):
            validate_plan(raw, IDS)
    assert extract_json('Sure!\n```json\n{"a": {"b": "}"}}\n```') == {"a": {"b": "}"}}


def test_escalation_heuristic():
    assert assess("hi there")["mode"] == "single"
    assert assess("what's 2+2?")["mode"] == "single"
    assert assess(ORCH_REQ)["mode"] == "orchestrator"
    assert assess("1. research competitors\n2. write a report\n3. create slides")["mode"] == "orchestrator"


def test_simple_request_falls_back_to_single_agent(tmp_path):
    fake = Fake(plan="should not be called", answers={"s1": "Paris is the capital of France."})
    o = make(tmp_path, fake)
    task = o.run(o.create_task("What is the capital of France?")["id"])
    assert task["status"] == "completed" and task["mode"] == "single"
    assert fake.count("plan") == 0 and task["outputs"]["final"] == "Paris is the capital of France."


def test_invalid_planner_output_falls_back(tmp_path):
    fake = Fake(plan="I cannot produce JSON, sorry")
    o = make(tmp_path, fake)
    task = o.run(o.create_task(ORCH_REQ)["id"])
    assert fake.count("plan") == 2  # one repair turn, then fallback
    assert task["mode"] == "single" and task["status"] == "completed" and "planner" in task["notice"]


# ---------------------------------------------------------------- execution order
def test_parallel_and_sequential_order(tmp_path):
    fake = Fake(plan=plan_json(sub("a"), sub("b", "document"), sub("c", "presentation", ["a", "b"])), delay=0.3)
    o = make(tmp_path, fake)
    task = o.run(o.create_task(ORCH_REQ, limits={"parallel_workers": 3})["id"])
    assert task["status"] == "completed", task
    t = {k: (s, e) for k, s, e in fake.calls}
    assert t["a"][0] < t["b"][1] and t["b"][0] < t["a"][1]          # a and b overlapped
    assert t["c"][0] >= max(t["a"][1], t["b"][1])                  # c waited for both
    c_prompt = o.get(task["id"])["subtasks"][2]["run"]["messages"][1]["content"]
    assert "result of a" in c_prompt and "result of b" in c_prompt  # outputs passed as context
    assert [d["subtask_id"] for d in task["deliverables"]] and task["progress"] == 1.0


def test_parallel_workers_bound(tmp_path):
    fake = Fake(plan=plan_json(*(sub(f"s{i}") for i in range(1, 5))), delay=0.2)
    o = make(tmp_path, fake)
    o.run(o.create_task(ORCH_REQ, limits={"parallel_workers": 1})["id"])
    spans = sorted((s, e) for k, s, e in fake.calls if k.startswith("s"))
    assert all(spans[i][1] <= spans[i + 1][0] + 1e-3 for i in range(len(spans) - 1))  # strictly one at a time


# ---------------------------------------------------------------- bounded loops
def test_bounded_steps_and_retries(tmp_path):
    loop = resp("", [{"name": "echo", "arguments": {"x": "1"}}])
    echo = AgentTool("echo", "echo", {"type": "object", "properties": {"x": {"type": "string"}}}, lambda run, a: a)
    fake = Fake(answers={"s1": lambda req: loop})
    o = make(tmp_path, fake, tools={"echo": echo})
    o.registry.get = (lambda orig: (lambda aid: dict(orig(aid), tools=["echo"]) if orig(aid) else None))(o.registry.get)
    task = o.run(o.create_task("loop forever", mode="single", limits={"max_steps": 3, "max_retries": 1,
                                                                        "reassign": False})["id"])
    assert task["status"] == "failed"
    assert fake.count("s1") == 3 * 2  # max_steps per attempt x (1 + max_retries)
    assert task["plan"]["subtasks"][0]["attempts"] == 2


def test_token_limit_stops_task(tmp_path):
    fake = Fake(answers={"s1": lambda req: resp("x" * 50, tokens=(5000, 10))})
    o = make(tmp_path, fake)
    tid = o.create_task("hello", mode="single", limits={"max_tokens": 1000, "max_retries": 2})["id"]
    fake.answers["s1"] = lambda req: resp("", [{"name": "nope", "arguments": {}}], tokens=(5000, 10))
    task = o.run(tid)
    assert task["status"] == "failed" and "token limit" in task["errors"][-1]["error"]
    assert fake.count("s1") == 1  # a limit is not retried


# ---------------------------------------------------------------- retry, reassign, checkpoint resume
def test_retry_reassign_and_retry_endpoint_keeps_completed(tmp_path):
    fake = Fake(plan=plan_json(sub("a"), sub("b", "document", ["a"])))
    fake.answers["b"] = lambda req: (_ for _ in ()).throw(RuntimeError("provider down"))
    o = make(tmp_path, fake)
    task = o.run(o.create_task(ORCH_REQ, limits={"max_retries": 1})["id"])
    b = task["plan"]["subtasks"][1]
    assert task["status"] == "failed" and b["status"] == "failed" and b["attempts"] == 2
    assert b["agent_id"] == "chief_of_staff" and b["reassigned_from"] == "document"  # reassigned on last try
    assert task["resumable"] and fake.count("a") == 1
    fake.answers["b"] = "fixed report " * 5
    task = o.retry(task["id"], background=False)
    assert task["status"] == "completed" and fake.count("a") == 1  # completed subtask not re-run


class Crash(BaseException):
    pass


def test_resume_after_simulated_crash(tmp_path):
    fake = Fake(plan=plan_json(sub("a"), sub("b", "document", ["a"])))
    o1 = make(tmp_path, fake)
    tid = o1.create_task(ORCH_REQ)["id"]

    def crash(task, s):
        if s["id"] == "a" and s["status"] == "completed":
            raise Crash()  # the process "dies" right after a's checkpoint
    o1.on_checkpoint = crash
    with pytest.raises(Crash):
        o1.run(tid)
    assert fake.count("a") == 1 and fake.count("b") == 0

    o2 = make(tmp_path, fake)  # fresh process, same SQLite
    assert o2.recover() == [tid]
    t = o2.view(tid)
    assert t["status"] == "paused" and t["resumable"]
    assert [s["status"] for s in t["plan"]["subtasks"]] == ["completed", "pending"]
    t = o2.resume(tid, background=False)
    assert t["status"] == "completed"
    assert fake.count("a") == 1 and fake.count("b") == 1  # a was not redone


# ---------------------------------------------------------------- cancel / pause
def test_cancel_running_task(tmp_path):
    fake = Fake(plan=plan_json(sub("a"), sub("b", "document", ["a"])), delay=0.4)
    o = make(tmp_path, fake)
    tid = o.create_task(ORCH_REQ)["id"]
    o.start(tid)
    end = time.time() + 10
    while time.time() < end and not any(s["id"] == "a" and s["status"] == "running"
                                        for s in o.view(tid)["plan"]["subtasks"]):
        time.sleep(0.02)
    o.cancel(tid)
    t = o.wait(tid, 10)
    assert t["status"] == "cancelled"
    assert fake.count("b") == 0 and t["plan"]["subtasks"][1]["status"] == "skipped"
    with pytest.raises(RuntimeError):
        o.pause(tid)


def test_pause_then_resume(tmp_path):
    fake = Fake(plan=plan_json(sub("a"), sub("b", "document", ["a"])), delay=0.3)
    o = make(tmp_path, fake)
    tid = o.create_task(ORCH_REQ)["id"]
    o.start(tid)
    end = time.time() + 10
    while time.time() < end and o.view(tid)["status"] != "executing":
        time.sleep(0.02)
    o.pause(tid)
    t = o.wait(tid, 10)
    assert t["status"] == "paused" and fake.count("b") == 0
    t = o.resume(tid, background=False)
    assert t["status"] == "completed" and fake.count("a") == 1


def test_state_machine_has_owner_states():
    for s in ("received", "understanding", "planning", "awaiting_approval", "ready", "executing", "validating",
              "completed", "paused", "cancelled", "blocked", "failed", "needs_user_input"):
        assert s in TRANSITIONS
    assert TRANSITIONS["completed"] == set()


# ---------------------------------------------------------------- approvals bubble up
def test_tool_approval_bubbles_to_parent_and_resumes(tmp_path):
    ran = []

    def handler(run, args):
        return {"__pause__": {"kind": "confirm", "title": "Send it?", "detail": "to the owner",
                              "action": {"do": "send", "text": args.get("text")}}}

    def execute(run, action, approval_id):
        ran.append(action)
        return {"status": "sent"}

    tool = AgentTool("send_note", "send a note", {"type": "object", "properties": {"text": {"type": "string"}}},
                     handler, execute_action=execute, self_gated=True)
    script = iter([resp("", [{"name": "send_note", "arguments": {"text": "hi"}}]), resp("Note sent via tool.")])
    fake = Fake(plan=plan_json(sub("a", "marketing"), sub("b", "document")),
                answers={"a": lambda req: next(script), "b": "independent result " * 4})
    o = make(tmp_path, fake, tools={"send_note": tool})
    orig = o.registry.get
    o.registry.get = lambda aid: (dict(orig(aid), tools=["send_note"]) if aid == "marketing" else orig(aid))
    tid = o.create_task(ORCH_REQ)["id"]
    t = o.run(tid)
    assert t["status"] == "awaiting_approval" and t["approval"]["kind"] == "tool"
    subs = {s["id"]: s for s in t["plan"]["subtasks"]}
    assert subs["a"]["status"] == "awaiting_approval" and subs["b"]["status"] == "completed"  # b not blocked
    pend = o.approvals(tid)
    assert pend[0]["subtask_id"] == "a" and pend[0]["kind"] == "confirm" and "action" not in pend[0]
    assert not ran
    t = o.resolve_approval(tid, "a", "approve", background=False)
    assert ran and t["status"] == "completed"
    types = [e["type"] for e in o.store.events(tid)]
    assert "approval.requested" in types and "approval.resolved" in types


def test_plan_approval_required(tmp_path):
    fake = Fake(plan=plan_json(sub("a"), sub("b", "document", ["a"])))
    o = make(tmp_path, fake)
    tid = o.create_task(ORCH_REQ, require_plan_approval=True)["id"]
    t = o.run(tid)
    assert t["status"] == "awaiting_approval" and t["approval"]["kind"] == "plan" and fake.count("a") == 0
    t = o.approve_plan(tid, "approve", background=False)
    assert t["status"] == "completed"
    tid2 = o.create_task(ORCH_REQ, require_plan_approval=True)["id"]
    o.run(tid2)
    assert o.approve_plan(tid2, "deny", background=False)["status"] == "cancelled"


# ---------------------------------------------------------------- Security & QA
def test_qa_fails_fake_claim_without_evidence(tmp_path):
    fake = Fake(answers={"s1": "I have successfully uploaded the video to YouTube."})
    o = make(tmp_path, fake)
    t = o.run(o.create_task("upload my video", mode="single")["id"])
    assert t["status"] == "failed" and t["qa"]["passed"] is False
    assert any(c["id"] == "s1.claims_evidence" and not c["passed"] for c in t["qa"]["checks"])
    assert t["resumable"]


def test_qa_reads_task_record_evidence(tmp_path):
    from tmi import task_records as tr

    fake = Fake(answers={"s1": "Here is the image description."})
    o = make(tmp_path, fake)
    tid = o.create_task("describe", mode="single")["id"]
    real = o._evidence_for
    o._evidence_for = lambda task, sid: real(task, sid) + [{"tool": "generate_image", "id": "file_exists",
                                                            "passed": False, "detail": "missing file"}]
    t = o.run(tid)
    assert t["status"] == "failed" and "missing file" in t["notice"]
    assert tr.store_for(tmp_path).get(tid)["kind"] == "orchestrator"


def test_qa_review_agent_cannot_pass_failed_and_has_no_tools(tmp_path):
    fake = Fake(answers={"s1": "fine answer " * 5})
    fake.answers["qa"] = '{"passed": false, "issues": ["not sourced"]}'
    o = make(tmp_path, fake)
    t = o.run(o.create_task("explain", mode="single", limits={"qa_review": True})["id"])
    assert t["status"] == "failed" and "not sourced" in t["notice"]
    assert o.registry.get(QA_ID)["tools"] == []
    with pytest.raises(PermissionError):
        o.registry.update(QA_ID, {"tools": ["web_research"]})
    with pytest.raises(ValueError):
        o.registry.create({"name": "Sneaky", "permissions": ["approve"]})


def test_custom_agent_crud_persists(tmp_path):
    fake = Fake()
    o = make(tmp_path, fake, tools={"echo": AgentTool("echo", "e", {"type": "object", "properties": {}},
                                                     lambda r, a: {})})
    a = o.registry.create({"name": "Writer", "instructions": "write", "tools": ["echo"], "model": "local",
                           "budget_usd": 1, "memory_scope": "agent"})
    with pytest.raises(ValueError):
        o.registry.create({"name": "X", "tools": ["rm_rf"]})
    o.registry.update(a["id"], {"name": "Writer 2"})
    o2 = make(tmp_path, fake)
    assert o2.registry.get(a["id"])["name"] == "Writer 2"
    t = o2.run(o2.create_task("write me a haiku", mode="single", agent_id=a["id"])["id"])
    assert t["status"] == "completed" and t["agents"] == [a["id"]]
    o2.registry.delete(a["id"])
    assert o2.registry.get(a["id"]) is None


def test_document_agent_creates_word_deliverable(tmp_path):
    pytest.importorskip("tmi.documents.tools")
    pytest.importorskip("docx")
    script = iter([resp("", [{"name": "doc_create_word", "arguments": {
        "name": "Weekly report", "title": "Weekly report", "markdown": "# Summary\n\n- sales up\n- costs flat"}}]),
        resp("Saved the Word report (see deliverable).")])
    fake = Fake(answers={"s1": lambda req: next(script)})
    o = Orchestrator(data_dir=tmp_path, llm_factory=fake.factory)  # default catalog: document tools
    assert {"doc_read", "doc_create_word", "doc_create_excel", "doc_create_pptx"} <= set(o.tools())
    for aid in ("document", "spreadsheet", "presentation", "data_analyst", "research", "chief_of_staff"):
        assert any(t.startswith("doc_") for t in o.registry.get(aid)["tools"]), aid
    t = o.run(o.create_task("write the weekly report document", mode="single", agent_id="document")["id"])
    assert t["status"] == "completed", (t["errors"], t["notice"], t["plan"]["subtasks"][0]["steps"])
    files = [d for d in t["deliverables"] if d["kind"] == "file"]
    assert files and files[0]["path"].endswith(".docx") and (tmp_path / files[0]["path"]).is_file()
    ev = t["plan"]["subtasks"][0]["evidence"]
    assert any(e["id"] == "file_exists" and e["passed"] for e in ev)
