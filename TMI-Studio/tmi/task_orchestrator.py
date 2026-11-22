"""Strict natural-language entry point for executable local task adapters.

The parser is intentionally conservative. An instruction must map to one real
adapter and all required project/input references must already be known. A
request that includes other actions is reported unavailable instead of being
silently reduced to an inspection task.
"""

from __future__ import annotations

import re

from tmi.input_manager import list_inputs
from tmi.pipeline import episode_paths
from tmi.universal_tasks import create_task


_INSPECT = re.compile(r"\b(inspect|validate|verify|check)\b|(?:తనిఖీ|పరిశీలించు|పరిశీలన)", re.I)
_OBJECT = re.compile(r"\b(files?|inputs?|media|videos?|audios?|images?|documents?|integrity|checksums?|formats?|metadata)\b|(?:ఫైల్|వీడియో|ఆడియో|చిత్రం)", re.I)
_OTHER_ACTION = re.compile(
    r"\b(create|make|edit|render|publish|upload|delete|remove|open|launch|send|"
    r"research|search|generate|transcribe|summarize|analyse|analyze|write|"
    r"download|install|run|execute)\b|(?:సృష్టించు|సవరించు|అప్‌లోడ్|తొలగించు)", re.I)
_PROJECT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_INPUT_ID = re.compile(r"[0-9a-f]{12}\Z")


def _result(status: str, reason: str, *, request: str, project_id: str | None,
            input_ids: list[str], agent_id: str | None, intent: str = "unsupported") -> dict:
    return {"status": status, "intent": intent, "supported": status == "READY_TO_QUEUE",
            "reason": reason, "user_request": request, "project_id": project_id,
            "input_ids": input_ids, "agent_id": agent_id, "requires_approval": False,
            "estimated_api_cost_usd": 0.0, "network_allowed": False,
            "plan": [], "verification": []}


def plan_instruction(ctx, request: str, *, project_id: str | None = None,
                     input_ids: list[str] | None = None, agent_id: str | None = None) -> dict:
    """Return an honest executable plan or an exact local blocker.

    This parser does not claim to understand arbitrary instructions. It supports
    only inspection of explicitly selected, registered local files.
    """
    if not isinstance(request, str) or len(request) > 5000:
        raise ValueError("Instruction must be text of at most 5000 characters")
    request = request.strip()
    if not isinstance(input_ids, (list, type(None))):
        raise ValueError("Input references must be a list")
    input_ids = list(input_ids or [])
    if len(input_ids) > 50 or any(not isinstance(value, str) or not _INPUT_ID.fullmatch(value)
                                  for value in input_ids) or len(set(input_ids)) != len(input_ids):
        raise ValueError("Select at most 50 distinct registered input IDs")
    if agent_id is not None and (not isinstance(agent_id, str) or not ctx.db.get_agent(agent_id)):
        raise ValueError("Select an existing agent")
    agent_id = agent_id or ctx.active_agent()["id"]
    if not request:
        return _result("NEEDS_USER_INPUT", "Enter a task instruction", request=request,
                       project_id=project_id, input_ids=input_ids, agent_id=agent_id)
    if not _INSPECT.search(request) or not _OBJECT.search(request) or _OTHER_ACTION.search(request):
        return _result("UNAVAILABLE", "No verified executor matches the complete instruction. "
                       "This build can inspect registered local files; it cannot execute the requested "
                       "additional action through the universal task engine.", request=request,
                       project_id=project_id, input_ids=input_ids, agent_id=agent_id)
    if not project_id or not isinstance(project_id, str) or not _PROJECT_ID.fullmatch(project_id):
        return _result("NEEDS_USER_INPUT", "Select an existing episode project", request=request,
                       project_id=project_id, input_ids=input_ids, agent_id=agent_id,
                       intent="local_file_inspection")
    if not episode_paths(ctx.settings.data_dir, project_id)["episode"].is_file():
        return _result("BLOCKED", "The selected episode project does not exist", request=request,
                       project_id=project_id, input_ids=input_ids, agent_id=agent_id,
                       intent="local_file_inspection")
    if not input_ids:
        return _result("NEEDS_USER_INPUT", "Select one or more registered inputs in this project",
                       request=request, project_id=project_id, input_ids=input_ids,
                       agent_id=agent_id, intent="local_file_inspection")
    registered = {item["id"] for item in list_inputs(ctx, project_id)}
    missing = [value for value in input_ids if value not in registered]
    if missing:
        return _result("BLOCKED", "One or more selected files are not registered in this project",
                       request=request, project_id=project_id, input_ids=input_ids,
                       agent_id=agent_id, intent="local_file_inspection")
    plan = _result("READY_TO_QUEUE", "Local file inspection can run without a paid provider call",
                   request=request, project_id=project_id, input_ids=input_ids,
                   agent_id=agent_id, intent="local_file_inspection")
    plan["plan"] = ["Verify copied input hashes and formats", "Fully decode media when present",
                    "Create a JSON inspection report", "Register and validate the report output"]
    plan["verification"] = ["Every input check passes", "Report checksum and output QC pass"]
    plan["expected_outputs"] = [{"name": "inspection_report", "kind": "report", "required": True,
                                  "require_qc": True, "require_approval": False}]
    return plan


def submit_instruction(ctx, request: str, *, project_id: str | None = None,
                       input_ids: list[str] | None = None, agent_id: str | None = None) -> dict:
    """Persist and queue only a fully supported, local, zero-cost instruction."""
    plan = plan_instruction(ctx, request, project_id=project_id,
                            input_ids=input_ids, agent_id=agent_id)
    if not plan["supported"]:
        return plan
    task = create_task(ctx, project_id=plan["project_id"], request=plan["user_request"],
                       input_ids=plan["input_ids"], agent_id=plan["agent_id"],
                       expected_outputs=plan["expected_outputs"])
    job_id = ctx.enqueue_universal_inspection(
        task["id"], agent_id=plan["agent_id"],
        conversation_id=ctx.db.active_conversation_id(plan["agent_id"]))
    return {**plan, "status": "QUEUED", "task_id": task["id"], "job_id": job_id,
            "supported": True}
