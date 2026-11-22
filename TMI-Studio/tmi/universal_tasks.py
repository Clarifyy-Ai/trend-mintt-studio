"""Persisted input-to-output contract for the supported local inspection task.

This is the foundation for other task adapters. It deliberately rejects a task
category without a real executor, and never describes a skipped check as passed.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from pathlib import Path

from tmi.input_manager import inspect_input, list_inputs
from tmi.output_manager import register_output, validate_output_contract
from tmi.pipeline import episode_paths
from tmi.util import now


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_INPUT_ID = re.compile(r"[0-9a-f]{12}\Z")
PIPELINE = (
    "RECEIVED", "INPUT_INSPECTION", "INPUT_VALIDATION", "TASK_CLASSIFICATION",
    "REQUIREMENTS_ANALYSIS", "PLAN_GENERATION", "RESOURCE_ESTIMATION",
    "APPROVAL_PENDING", "READY", "EXECUTING", "INTERMEDIATE_VALIDATION",
    "FINALIZATION", "OUTPUT_VALIDATION", "QUALITY_CONTROL", "DELIVERY", "COMPLETED",
)
SPECIAL = frozenset({"NEEDS_USER_INPUT", "BLOCKED", "WAITING_FOR_EXTERNAL_SERVICE",
                     "RETRYING", "PAUSED", "CANCEL_REQUESTED", "CANCELLED", "FAILED",
                     "PARTIALLY_COMPLETED"})
TERMINAL = frozenset({"COMPLETED", "CANCELLED"})
DEFAULT_CONTRACT = [{"name": "inspection_report", "kind": "report", "required": True,
                     "require_qc": True, "require_approval": False}]


def _identifier(value: str, label: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError(f"{label} must use 1–64 letters, digits, underscores, or hyphens")
    return value


def _validation(target: str, category: str, status: str, explanation: str, *,
                code: str = "", severity: str = "info", evidence: dict | None = None,
                correction: str = "") -> dict:
    return {"validation_id": uuid.uuid4().hex[:12], "target_id": target,
            "category": category, "status": status, "severity": severity,
            "error_code": code, "explanation": explanation, "evidence": evidence or {},
            "correction": correction, "timestamp": now()}


def create_task(ctx, *, project_id: str, request: str, input_ids: list[str],
                agent_id: str | None = None, expected_outputs: list[dict] | None = None,
                dependencies: list[str] | None = None) -> dict:
    """Create a real local file-inspection task; other domains remain unavailable."""
    project_id = _identifier(project_id, "Project ID")
    if not episode_paths(ctx.settings.data_dir, project_id)["episode"].is_file():
        raise ValueError("Create an episode project before starting a task")
    if not isinstance(request, str) or not request.strip() or len(request) > 5000:
        raise ValueError("Task request must be 1–5000 characters")
    agent_id = agent_id or ctx.active_agent()["id"]
    if not ctx.db.get_agent(agent_id):
        raise ValueError("Select an existing agent")
    if not isinstance(input_ids, list) or not input_ids or len(input_ids) > 50:
        raise ValueError("File inspection requires 1–50 registered inputs")
    if len(set(input_ids)) != len(input_ids) or any(not _INPUT_ID.fullmatch(value) for value in input_ids):
        raise ValueError("Input IDs must be distinct registered identifiers")
    outputs = expected_outputs or DEFAULT_CONTRACT
    if not isinstance(outputs, list) or not outputs:
        raise ValueError("An explicit output contract is required")
    for output in outputs:
        if (not isinstance(output, dict) or not _ID.fullmatch(str(output.get("name", "")))
                or output.get("kind") != "report"
                or any(type(output.get(flag, default)) is not bool
                       for flag, default in (("required", True), ("require_qc", False),
                                             ("require_approval", False)))):
            raise ValueError("File inspection supports only structured report outputs")
    if not any(output["name"] == "inspection_report" and output.get("required", True)
               and output.get("require_qc", False) for output in outputs):
        raise ValueError("File inspection requires a QC-passed inspection_report output")
    dependencies = dependencies or []
    if not isinstance(dependencies, list) or len(set(dependencies)) != len(dependencies):
        raise ValueError("Task dependencies must be a distinct list")
    for dependency in dependencies:
        row = ctx.db.universal_task(dependency)
        if not row or row["project_id"] != project_id:
            raise ValueError("A task dependency is missing or belongs to another project")
    task_id = uuid.uuid4().hex[:12]
    spec = {"id": task_id, "project_id": project_id, "user_request": request.strip(),
            "category": "file_inspection", "agent_id": agent_id,
            "required_skills": [], "input_ids": list(input_ids),
            "expected_outputs": outputs, "output_format": "application/json",
            "output_destination": "local_project", "quality_requirements": ["checksum", "valid_json", "contract"],
            "constraints": {"no_network": True, "no_paid_calls": True},
            "dependencies": dependencies, "budget_limit_usd": 0.0,
            "permission_level": "local", "validation_requirements": ["input_hash", "format", "full_decode_media"],
            "completion_conditions": ["mandatory_outputs_present", "artifact_hash_valid", "qc_passed"]}
    return ctx.db.create_universal_task(task_id, project_id, agent_id, spec)


def transition_task(ctx, task_id: str, to_status: str, reason: str) -> dict:
    row = ctx.db.universal_task(task_id)
    if not row:
        raise ValueError("Task does not exist")
    current = row["status"]
    if current in TERMINAL:
        raise ValueError("Completed or cancelled task cannot transition")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
        raise ValueError("A concise audit reason is required")
    if current in PIPELINE:
        index = PIPELINE.index(current)
        allowed = {PIPELINE[index + 1]} if index + 1 < len(PIPELINE) else set()
        allowed |= SPECIAL
    else:
        events = ctx.db.universal_task_events(task_id)
        interrupted = next((item["previous_status"] for item in reversed(events)
                            if item["next_status"] == current and item["previous_status"] in PIPELINE), None)
        allowed = {interrupted} if interrupted else set()
        if current == "CANCEL_REQUESTED":
            allowed = {"CANCELLED"}
    if to_status not in allowed or to_status == current:
        raise ValueError(f"Invalid task transition {current} → {to_status}")
    return ctx.db.transition_universal_task(task_id, current, to_status, reason.strip())


def validate_task(ctx, task_id: str, *, full_decode_media: bool = True) -> dict:
    task = ctx.db.universal_task(task_id)
    if not task:
        raise ValueError("Task does not exist")
    if task["status"] == "RECEIVED":
        transition_task(ctx, task_id, "INPUT_INSPECTION", "Inspect registered input copies")
    elif task["status"] == "BLOCKED":
        transition_task(ctx, task_id, "INPUT_VALIDATION", "Retry input validation after correction")
    if ctx.db.universal_task(task_id)["status"] == "INPUT_INSPECTION":
        transition_task(ctx, task_id, "INPUT_VALIDATION", "Run file, checksum and format checks")
    if ctx.db.universal_task(task_id)["status"] != "INPUT_VALIDATION":
        raise ValueError("Task is not awaiting input validation")
    spec = task["spec"]
    checks = []
    for input_id in spec["input_ids"]:
        try:
            item = inspect_input(ctx, input_id, project_id=task["project_id"],
                                 full_decode=full_decode_media)
            state = item["validation"]["status"]
            explanation = item["validation"]["explanation"]
            checks.append(_validation(input_id, "file", state, explanation,
                                      code="INPUT_VALID" if state == "PASS" else "INPUT_NEEDS_REVIEW",
                                      severity="error" if state == "FAIL" else "warning" if state == "WARNING" else "info",
                                      evidence={"sha256": item["sha256"], "type": item["detected_type"]},
                                      correction="Replace or re-import the affected file" if state == "FAIL" else
                                                 "Run full media decode or explicitly review the warning" if state == "WARNING" else ""))
        except Exception as exc:
            checks.append(_validation(input_id, "file", "FAIL", str(exc), code="INPUT_UNAVAILABLE",
                                      severity="error", correction="Import a valid file into this project"))
    overall = "FAIL" if any(item["status"] == "FAIL" for item in checks) else (
        "WARNING" if any(item["status"] == "WARNING" for item in checks) else "PASS")
    run_id = ctx.db.record_universal_validation(task_id, overall, checks)
    if overall == "FAIL":
        transition_task(ctx, task_id, "BLOCKED", "Input validation failed")
    elif overall == "WARNING":
        transition_task(ctx, task_id, "NEEDS_USER_INPUT", "Input warnings require explicit review")
    else:
        transition_task(ctx, task_id, "TASK_CLASSIFICATION", "All registered inputs passed validation")
    return ctx.db.universal_validation(run_id) or {}


def prepare_task(ctx, task_id: str) -> dict:
    task = ctx.db.universal_task(task_id)
    if not task or task["status"] != "TASK_CLASSIFICATION":
        raise ValueError("Task must pass input validation before planning")
    spec = task["spec"]
    for dependency in spec["dependencies"]:
        if ctx.db.universal_task(dependency)["status"] != "COMPLETED":
            transition_task(ctx, task_id, "BLOCKED", "A required task has not completed")
            return ctx.db.universal_task(task_id) or {}
    transition_task(ctx, task_id, "REQUIREMENTS_ANALYSIS", "Classify as local file inspection")
    transition_task(ctx, task_id, "PLAN_GENERATION", "Construct deterministic inspection plan")
    plan = {"adapter": "local_file_inspection", "steps": ["verify registered inputs",
            "write metadata report", "register immutable output", "validate output contract"],
            "network_allowed": False, "paid_calls_allowed": False}
    transition_task(ctx, task_id, "RESOURCE_ESTIMATION", "Estimate local storage and cost")
    indexed = {item["id"]: item for item in list_inputs(ctx, task["project_id"])}
    inputs = [indexed[input_id] for input_id in spec["input_ids"]]
    storage = max(1_048_576, sum(item["size_bytes"] for item in inputs) // 100)
    free = shutil.disk_usage(ctx.settings.data_dir).free
    estimate = {"storage_bytes": storage, "free_bytes": free,
                "time_seconds": None, "api_cost_usd": 0.0,
                "note": "Time is not estimated; local inspection uses no paid provider."}
    ctx.db.set_universal_plan(task_id, plan, estimate)
    if free < storage + 1_048_576:
        check = _validation(task_id, "storage", "FAIL", "Insufficient free storage",
                            code="STORAGE_LOW", severity="error", evidence=estimate,
                            correction="Free storage or choose another local profile")
        ctx.db.record_universal_validation(task_id, "FAIL", [check])
        transition_task(ctx, task_id, "BLOCKED", "Storage estimate exceeds available space")
        return ctx.db.universal_task(task_id) or {}
    transition_task(ctx, task_id, "APPROVAL_PENDING", "Check whether spending approval is needed")
    transition_task(ctx, task_id, "READY", "Local task needs no paid approval")
    return ctx.db.universal_task(task_id) or {}


def run_file_inspection(ctx, task_id: str) -> dict:
    task = ctx.db.universal_task(task_id)
    if not task or task["status"] != "READY" or task["spec"]["category"] != "file_inspection":
        raise ValueError("Only a validated, ready local inspection task can execute")
    latest = ctx.db.universal_validation(task["latest_validation_id"])
    if not latest or latest["overall_status"] != "PASS":
        raise ValueError("Latest validation did not pass")
    transition_task(ctx, task_id, "EXECUTING", "Start local file inspection")
    try:
        inputs = [inspect_input(ctx, input_id, project_id=task["project_id"], full_decode=True)
                  for input_id in task["spec"]["input_ids"]]
        if any(item["validation"]["status"] != "PASS" for item in inputs):
            raise ValueError("An input changed or failed revalidation before execution")
        transition_task(ctx, task_id, "INTERMEDIATE_VALIDATION", "Input hashes and media decode passed again")
        checks = [{"id": item["id"], "status": "PASS", "required": True,
                   "detail": item["validation"]["explanation"]} for item in inputs]
        report = {"status": "PASS", "task_id": task_id, "project_id": task["project_id"],
                  "created_at": now(), "checks": checks,
                  "inputs": [{"id": item["id"], "filename": item["original_name"],
                              "type": item["detected_type"], "size_bytes": item["size_bytes"],
                              "sha256": item["sha256"], "metadata": item["metadata"]} for item in inputs]}
        transition_task(ctx, task_id, "FINALIZATION", "Create structured inspection report")
        folder = Path(ctx.settings.data_dir) / "universal_tasks" / task_id / "working"
        folder.mkdir(parents=True, exist_ok=True)
        source = folder / "inspection_report.json"
        temporary = folder / ("." + uuid.uuid4().hex + ".writing")
        try:
            with temporary.open("x", encoding="utf-8") as handle:
                json.dump(report, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            if source.exists():
                raise ValueError("Inspection report already exists; use a new task for a new version")
            os.replace(temporary, source)
        finally:
            temporary.unlink(missing_ok=True)
        output = register_output(ctx, task_id=task_id, project_id=task["project_id"],
                                 source=source, logical_name="inspection_report", kind="report",
                                 source_input_ids=task["spec"]["input_ids"],
                                 agent_id=task["agent_id"], tool="local_file_inspection")
        transition_task(ctx, task_id, "OUTPUT_VALIDATION", "Output artifact copied and technically validated")
        contract = validate_output_contract(ctx, task_id, task["project_id"],
                                            task["spec"]["expected_outputs"])
        checks = [_validation(row["logical_name"], "output", row["status"], row["detail"],
                              code=row["code"], severity="error" if row["status"] == "FAIL" else "info")
                  for row in contract["checks"]]
        ctx.db.record_universal_validation(task_id, contract["status"], checks)
        if not contract["ready"]:
            transition_task(ctx, task_id, "PARTIALLY_COMPLETED", "Mandatory output contract failed")
            return {"status": "PARTIALLY_COMPLETED", "task_id": task_id,
                    "output": output, "contract": contract}
        transition_task(ctx, task_id, "QUALITY_CONTROL", "Mandatory output contract and checksum passed")
        transition_task(ctx, task_id, "DELIVERY", "Local report is ready for owner inspection")
        transition_task(ctx, task_id, "COMPLETED", "Validated report delivered to project output registry")
        return {"status": "COMPLETED", "task_id": task_id, "output": output, "contract": contract}
    except Exception as exc:
        current = ctx.db.universal_task(task_id)
        if current and current["status"] not in TERMINAL and current["status"] not in {"FAILED", "PARTIALLY_COMPLETED"}:
            transition_task(ctx, task_id, "FAILED", f"Execution failed: {str(exc)[:800]}")
        raise


def task_snapshot(ctx, project_id: str | None = None) -> list[dict]:
    if project_id is not None:
        _identifier(project_id, "Project ID")
    return ctx.db.universal_tasks(project_id)
