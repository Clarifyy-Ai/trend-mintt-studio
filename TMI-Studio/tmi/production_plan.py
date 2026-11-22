"""Local documentary plans and evidence-based checkpoints for chat orchestration.

A plan records intent. A checkpoint records observed files and approvals. Neither
function searches, generates media, spends credits, or asserts that a URL is true.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from dataclasses import asdict
from pathlib import Path

from pipeline.scenes.stage import Scene
from tmi.errors import ApprovalRequired
from tmi.live_script import source_review_digest, validate_source_review
from tmi.live_voice import _approved_text
from tmi.manifest_builder import ManifestBuilder
from tmi.pipeline import create_episode, episode_paths, load_episode
from tmi.util import now, read_json, write_json


STAGE_NAMES = ("project", "research", "script", "scenes", "assets", "voice", "render", "qc")


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix="p-", suffix=".tmp", delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _new_episode_id(topic: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", topic.lower()).strip("-")[:32] or "documentary"
    return f"{slug}-{uuid.uuid4().hex[:8]}"


def _scenes_match(owner_rows: list[dict], saved_rows: list[dict]) -> bool:
    """Compare the normalized approved shot plan with current owner input."""
    if not owner_rows or len(owner_rows) != len(saved_rows):
        return False
    try:
        normalized = []
        for row in owner_rows:
            scene = Scene(**{**row, "source_refs": tuple(row.get("source_refs", [])),
                             "licence_refs": tuple(row.get("licence_refs", []))})
            item = asdict(scene)
            item["source_refs"] = list(item["source_refs"])
            item["licence_refs"] = list(item["licence_refs"])
            normalized.append(item)
        return normalized == saved_rows
    except (TypeError, ValueError):
        return False


def create_documentary_plan(ctx, topic: str, *, duration_s: int = 600,
                            shorts_target: int = 3, episode_id: str | None = None) -> dict:
    """Persist one project and a plan, then return its observed readiness."""
    topic = topic.strip()
    if not topic or len(topic) > 300:
        raise ValueError("Documentary topic must contain 1–300 characters")
    if not isinstance(duration_s, int) or isinstance(duration_s, bool) or not 60 <= duration_s <= 3600:
        raise ValueError("Documentary duration must be 60–3600 whole seconds")
    if not isinstance(shorts_target, int) or isinstance(shorts_target, bool) or not 0 <= shorts_target <= 12:
        raise ValueError("Shorts target must be a whole number from 0 to 12")
    episode_id = episode_id or _new_episode_id(topic)
    paths = episode_paths(ctx.settings.data_dir, episode_id)
    if paths["episode"].is_file():
        existing = load_episode(ctx, episode_id)
        if existing.get("topic") != topic:
            raise ValueError("This episode ID already belongs to another topic")
    else:
        record = create_episode(ctx, episode_id, topic)
        record["target_duration_s"] = duration_s
        write_json(paths["episode"], record)
    path = paths["root"] / "production_plan.json"
    existing_plan = read_json(path, default=None)
    if existing_plan:
        if (existing_plan.get("topic"), existing_plan.get("duration_s"), existing_plan.get("shorts_target")) != (topic, duration_s, shorts_target):
            raise ValueError("A different production plan already exists for this episode ID")
    else:
        _atomic_json(path, {
            "schema_version": 1,
            "episode_id": episode_id,
            "topic": topic,
            "language": "te",
            "duration_s": duration_s,
            "shorts_target": shorts_target,
            "narration_voice": "Bharadwaj",
            "narration_model": "eleven_v4",
            "created_at": now(),
            "publish_ready": False,
        })
    return inspect_documentary_plan(ctx, episode_id)


def inspect_documentary_plan(ctx, episode_id: str) -> dict:
    """Recompute checkpoints from current records; never trust a stale status."""
    record = load_episode(ctx, episode_id)
    paths = episode_paths(ctx.settings.data_dir, episode_id)
    root = paths["root"]
    plan = read_json(root / "production_plan.json", default=None)
    if not plan or plan.get("episode_id") != episode_id or plan.get("topic") != record.get("topic"):
        raise ValueError("No matching documentary production plan exists")
    stages = []

    def add(name: str, status: str, detail: str) -> None:
        stages.append({"name": name, "status": status, "detail": detail})

    add("project", "complete", "Local episode project and production plan exist.")

    supplied = read_json(root / "owner_input.json", default={}) or {}
    research_ok = False
    try:
        validate_source_review(ctx, episode_id)
        approval = ctx.gate.content_granted(episode_id, "research")
        research_ok = bool(approval and source_review_digest(supplied) in approval["note"])
    except (KeyError, TypeError, ValueError):
        pass
    if research_ok:
        add("research", "complete", "Reviewed sources and claims match the recorded content approval.")
    elif (read_json(paths["research"], default={}) or {}).get("candidate_only"):
        add("research", "needs_review", "Search leads exist; review source passages and claims, then approve the exact bundle.")
    else:
        add("research", "blocked", "Collect real source URLs and passages, resolve evidence labels, and approve the bundle.")

    script_ok = False
    if research_ok:
        try:
            _approved_text(ctx, episode_id)
            script_ok = True
        except (ApprovalRequired, ValueError, RuntimeError):
            pass
    draft_status = read_json(root / "drafts" / "script" / "draft_status.json", default={}) or {}
    if script_ok:
        add("script", "complete", "Current Telugu spoken script matches its content approval.")
    elif draft_status.get("status") == "needs_review":
        add("script", "needs_review", "A source-bound script draft exists; review and promote it before narration.")
    else:
        add("script", "blocked", "Create and approve a source-bound Telugu script after research review.")

    scene_record = (record.get("stages") or {}).get("scenes") or {}
    scene_doc = read_json(paths["scenes"], default={}) or {}
    scene_rows = supplied.get("scenes") or []
    scenes_ok = bool(script_ok and scene_record.get("status") == "APPROVED"
                     and _scenes_match(scene_rows, scene_doc.get("scenes") or [])
                     and not scene_doc.get("approval_reasons")
                     and ctx.gate.content_granted(episode_id, "scenes"))
    add("scenes", "complete" if scenes_ok else "blocked",
        "Reviewed scene plan and content approval exist." if scenes_ok else
        "Build and approve an evidence-linked scene plan; no shots are inferred from the topic.")

    manifest_ready = False
    manifest_status = {}
    if scenes_ok and (root / "production_manifest.json").is_file():
        try:
            manifest_status = ManifestBuilder(root).status()
            manifest_ready = bool(manifest_status.get("ready_for_review"))
        except (KeyError, TypeError, ValueError):
            pass
    assets_ok = bool(manifest_ready and ctx.gate.content_granted(episode_id, "assets"))
    if assets_ok:
        add("assets", "complete", "Attributed scene and Short media are mapped and approved.")
    elif manifest_ready:
        add("assets", "needs_review", "Imported media is mapped; review licence, source, watermark and suitability before approval.")
    else:
        missing = manifest_status.get("missing_scenes") or []
        detail = (f"Import licensed media for {len(missing)} unmapped scenes and complete the production manifest."
                  if missing else "Import attributed scene media, standalone Short parts and aligned subtitle cues.")
        add("assets", "blocked", detail)

    voice_status = read_json(root / "drafts" / "voice" / "draft_status.json", default={}) or {}
    voice_ok = bool(assets_ok and ctx.gate.content_granted(episode_id, "voice"))
    if voice_ok:
        add("voice", "complete", "Narration, timing and voice preview have content approval.")
    elif voice_status.get("status") == "needs_review":
        add("voice", "needs_review", "A Bharadwaj narration draft exists; review its audio and aligned cues.")
    else:
        add("voice", "blocked", "Create and review long-form and standalone Short narration with aligned subtitles.")

    rendered = root / "reviewed_package" / "final_video.mp4"
    render_ok = bool(voice_ok and rendered.is_file() and rendered.stat().st_size > 0
                     and (record.get("stages") or {}).get("render", {}).get("status") == "COMPLETED")
    add("render", "complete" if render_ok else "blocked",
        "Reviewed-media render exists." if render_ok else
        "Render after assets and voice have approval; validate the output before delivery.")

    qc_report = read_json(root / "reviewed_package" / "render_report.json", default={}) or {}
    qc_ok = bool(render_ok and qc_report and ctx.gate.content_granted(episode_id, "qc")
                 and record.get("publish_ready") is True)
    add("qc", "complete" if qc_ok else "needs_review" if render_ok else "blocked",
        "Final QC and owner publication decision are recorded." if qc_ok else
        "Run final technical and editorial QC; owner publication review is still required." if render_ok else
        "Final QC waits for a validated render.")

    limitations = []
    if not 600 <= plan["duration_s"] <= 720:
        limitations.append("The current reviewed documentary renderer accepts a 10–12 minute film.")
    if not 0 <= plan["shorts_target"] <= 12:
        limitations.append("The reviewed package renderer accepts 0–12 planned Shorts.")
    first = next((stage for stage in stages if stage["status"] != "complete"), None)
    snapshot = {
        "episode_id": episode_id,
        "topic": plan["topic"],
        "duration_s": plan["duration_s"],
        "shorts_target": plan["shorts_target"],
        "plan_path": str(root / "production_plan.json"),
        "stages": stages,
        "next_action": first["detail"] if first else "Review the finished package.",
        "limitations": limitations,
        "ready_for_render": bool(voice_ok and not limitations),
        "publish_ready": qc_ok,
        "checked_at": now(),
    }
    _atomic_json(root / "production_checkpoints.json", snapshot)
    return snapshot
