"""Offline, source-driven episode preparation with explicit review checkpoints.

The input file is owner supplied. This module does not search, generate facts, or
spend credits; it stops before assets and narration until those are reviewed.
"""

from __future__ import annotations

from pathlib import Path

from pipeline.core.models import ClaimRecord, EvidenceLabel, SourceRecord
from pipeline.factcheck.stage import run_fact_check
from pipeline.research.stage import build_research_bundle
from pipeline.scenes.stage import Scene, build_scene_plan
from pipeline.scripting.stage import ScriptSection, build_script_artifacts
from tmi.util import now, read_json, write_json


def _production_inputs(root: Path, manifest: dict, scenes: list[Scene], known_sources: set[str], known_licences: set[str]):
    """Require one local, attributed asset for every approved scene."""
    from tmi.media import SubtitleCue
    from tmi.production_media import ProductionInputs, Shot, ShortBeat

    rows = manifest.get("shots", [])
    if [row.get("scene_id") for row in rows] != [scene.scene_id for scene in scenes]:
        raise ValueError("production manifest must map one ordered still to every approved scene")

    def local_file(value: str) -> Path:
        path = (root / value).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            raise ValueError("production media must be an existing file inside the episode folder")
        return path

    shots = []
    for row, scene in zip(rows, scenes):
        if row.get("source_id") not in known_sources:
            raise ValueError(f"{scene.scene_id}: unknown source ID")
        if row.get("licence_id") not in known_licences or not row.get("licence"):
            raise ValueError(f"{scene.scene_id}: missing approved licence record")
        if row.get("asset_type") != scene.visual_class:
            raise ValueError(f"{scene.scene_id}: visual classification differs from approved scene")
        shots.append(Shot(local_file(row["image"]), scene.duration_s, row["source_id"], row["licence"], row["asset_type"]))
    narration = manifest.get("narration") or {}
    if not narration.get("source") or not narration.get("licence"):
        raise ValueError("narration requires source and licence records")
    if manifest.get("timing_kind") != "provider_alignment":
        raise ValueError("subtitles require provider-aligned timing")
    narration_file = local_file(narration["file"])
    voice_status = read_json(root / "drafts" / "voice" / "draft_status.json", default={}) or {}
    generated_master = (narration_file == (root / "drafts" / "voice" / "narration.wav").resolve()
                        and voice_status.get("playback_speed") == 1.05)
    shorts = []
    for beat in manifest.get("shorts", []):
        short_shots = []
        for row in beat.get("shots", []):
            if row.get("source_id") not in known_sources or row.get("licence_id") not in known_licences or not row.get("licence"):
                raise ValueError("Short visual needs an approved source and licence")
            short_shots.append(Shot(local_file(row["image"]), float(row["duration_s"]), row["source_id"], row["licence"], row["asset_type"]))
        short_audio = beat.get("narration") or {}
        if not short_audio.get("source") or not short_audio.get("licence"):
            raise ValueError("Each Short requires attributed standalone narration")
        shorts.append(ShortBeat(
            title=beat["title"], start_s=float(beat["start_s"]), duration_s=float(beat["duration_s"]),
            context_checked=beat["context_checked"], shots=tuple(short_shots),
            narration=local_file(short_audio["file"]), narration_source=short_audio["source"],
            narration_licence=short_audio["licence"],
            subtitle_cues=tuple(SubtitleCue(**cue) for cue in beat.get("subtitle_cues", [])),
            narration_pre_mastered=bool(short_audio.get("pre_mastered", False)),
        ))
    return ProductionInputs(
        shots=tuple(shots), narration=narration_file,
        narration_source=narration["source"], narration_licence=narration["licence"],
        subtitle_cues=tuple(SubtitleCue(**row) for row in manifest.get("subtitle_cues", [])),
        shorts=tuple(shorts),
        title=manifest.get("title", ""), approved_script=root / "script.md", factcheck_approved=True,
        shorts_target=(read_json(root / "production_plan.json", default={}) or {}).get("shorts_target"),
        narration_pre_mastered=bool(narration.get("pre_mastered", False) or generated_master),
    )


def prepare_reviewed_episode(ctx, episode_id: str, paths: dict, record: dict) -> dict:
    """Advance as far as validated input and recorded content grants permit."""
    root: Path = paths["root"]
    supplied = read_json(root / "owner_input.json", default={}) or {}
    topic = record["topic"]
    source_rows = supplied.get("sources", [])
    claim_rows = supplied.get("claims", [])
    sources = [SourceRecord(**row) for row in source_rows]
    claims = [ClaimRecord(**{**row, "label": EvidenceLabel(row["label"]), "source_ids": tuple(row.get("source_ids", []))}) for row in claim_rows]

    def stage(name: str, status: str, detail: str) -> dict:
        record["stages"][name] = {"status": status, "detail": detail, "at": now()}
        record["updated_at"] = now()
        record["publish_ready"] = False
        write_json(paths["episode"], record)
        return {"status": "needs_approval", "episode_id": episode_id, "stage": name, "reason": detail}

    research = build_research_bundle(
        root, topic=topic, sources=sources, claims=claims,
        discovered_count=supplied.get("discovered_count"),
    )
    if research.approval_reasons:
        return stage("research", "WAITING_FOR_APPROVAL", "; ".join(research.approval_reasons))
    if not ctx.gate.content_granted(episode_id, "research"):
        return stage("research", "WAITING_FOR_APPROVAL", "Research requires an owner content grant.")
    stage("research", "APPROVED", "Source register and claims reviewed.")

    sections = [ScriptSection(**{**row, "claim_ids": tuple(row.get("claim_ids", []))}) for row in supplied.get("script_sections", [])]
    script = build_script_artifacts(root, title=supplied.get("title") or topic, sections=sections, claims=claims)
    if script["approval_reasons"]:
        return stage("script", "WAITING_FOR_APPROVAL", "; ".join(script["approval_reasons"]))
    if not ctx.gate.content_granted(episode_id, "script"):
        return stage("script", "WAITING_FOR_APPROVAL", "Telugu script requires an owner content grant.")
    stage("script", "APPROVED", "Script and timing reviewed.")

    fact = run_fact_check(root, claims=claims, sources=sources)
    if fact["paid_production_blocked"]:
        return stage("factcheck", "WAITING_FOR_APPROVAL", "Fact-check findings block paid production.")
    if not ctx.gate.content_granted(episode_id, "factcheck"):
        return stage("factcheck", "WAITING_FOR_APPROVAL", "Independent fact-check requires an owner content grant.")
    stage("factcheck", "APPROVED", "Independent fact-check reviewed.")

    scenes = [Scene(**{**row, "source_refs": tuple(row.get("source_refs", [])), "licence_refs": tuple(row.get("licence_refs", []))}) for row in supplied.get("scenes", [])]
    scene_plan = build_scene_plan(
        root, scenes=scenes, known_source_ids={x.source_id for x in sources},
        known_licence_ids=set(supplied.get("licence_ids", [])),
    )
    if scene_plan["approval_reasons"]:
        return stage("scenes", "WAITING_FOR_APPROVAL", "; ".join(scene_plan["approval_reasons"]))
    if not ctx.gate.content_granted(episode_id, "scenes"):
        return stage("scenes", "WAITING_FOR_APPROVAL", "Scene plan and budget require an owner content grant.")
    stage("scenes", "APPROVED", "Scene plan reviewed.")
    manifest = read_json(root / "production_manifest.json", default=None)
    if not manifest:
        return stage("assets", "WAITING_FOR_APPROVAL", "Import licensed media and production_manifest.json.")
    try:
        inputs = _production_inputs(root, manifest, scenes, {x.source_id for x in sources}, set(supplied.get("licence_ids", [])))
    except (KeyError, TypeError, ValueError) as exc:
        return stage("assets", "WAITING_FOR_APPROVAL", str(exc))
    if not ctx.gate.content_granted(episode_id, "assets"):
        return stage("assets", "WAITING_FOR_APPROVAL", "Imported assets require an owner content grant.")
    stage("assets", "APPROVED", "Imported asset manifest reviewed.")
    if not ctx.gate.content_granted(episode_id, "voice"):
        return stage("voice", "WAITING_FOR_APPROVAL", "Narration preview and timing require an owner content grant.")
    stage("voice", "APPROVED", "Narration preview reviewed.")
    if not ctx.gate.content_granted(episode_id, "render"):
        return stage("render", "WAITING_FOR_APPROVAL", "Full production package requires an owner content grant.")
    from tmi.production_media import render_approved_package

    report = render_approved_package(inputs, root / "reviewed_package", root=ctx.settings.project_root)
    stage("render", "COMPLETED", "Local approved package rendered; final QC pending.")
    return {"status": "needs_approval", "episode_id": episode_id, "stage": "qc", "reason": "Final owner QC is required.", "render_report": report}
