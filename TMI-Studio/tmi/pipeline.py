"""Episode pipeline. Mock mode never opens a socket. Live mode uses the gated clients."""

from __future__ import annotations

import shutil
from pathlib import Path
from urllib.parse import urlparse

from tmi.bank import SCENES, SHORT_DURATIONS_S, SHORT_INDEXES, TOPIC, claims_for, total_duration
from tmi.errors import ApprovalRequired, MissingCredential, NotFound, ProviderModeError, TMIError
from tmi.paths import episode_dir
from tmi.render import (
    FPS,
    LONG_H,
    LONG_W,
    SHORT_H,
    SHORT_W,
    concat_copy,
    contact_sheet,
    encode_still,
    probe,
    scene_still,
    short_still,
    thumbnail,
    tone_wav,
)
from tmi.util import now, read_json, write_json, write_text


def episode_paths(data: Path, episode_id: str) -> dict[str, Path]:
    root = episode_dir(data, episode_id)
    return {
        "root": root,
        "episode": root / "episode.json",
        "research": root / "research.json",
        "script": root / "script.md",
        "scenes": root / "scenes.json",
        "timestamps": root / "timestamps.json",
        "visuals": root / "visuals",
        "contact": root / "visuals" / "contact_sheet.png",
        "audio": root / "audio",
        "narration": root / "audio" / "narration.wav",
        "music": root / "audio" / "music.wav",
        "sfx": root / "audio" / "sfx.wav",
        "renders": root / "renders",
        "long": root / "renders" / "long.mp4",
        "shorts": root / "shorts",
        "short_covers": root / "shorts" / "covers",
        "thumbs": root / "thumbnails",
        "metadata": root / "metadata.json",
        "qc_json": root / "qc_report.json",
        "qc_md": root / "qc_report.md",
        "costs": root / "costs.jsonl",
        "imports": root / "imports.json",
        "package": root / "package",
    }


def create_episode(ctx, episode_id: str, topic: str) -> dict:
    paths = episode_paths(ctx.settings.data_dir, episode_id)
    paths["root"].mkdir(parents=True, exist_ok=True)
    record = {
        "id": episode_id,
        "topic": topic,
        "language": "te",
        "aspect": "16:9",
        "width": LONG_W,
        "height": LONG_H,
        "fps": FPS,
        "target_duration_s": total_duration() if _is_jagannath(topic) else total_duration(),
        "provider_mode": "mock",
        "publish_ready": False,
        "created_at": now(),
        "stages": {},
    }
    write_json(paths["episode"], record)
    return record


def _is_jagannath(topic: str) -> bool:
    text = topic.lower()
    return "jagannath" in text or "జగన్నాథ" in topic


def load_episode(ctx, episode_id: str) -> dict:
    paths = episode_paths(ctx.settings.data_dir, episode_id)
    record = read_json(paths["episode"])
    if not record:
        raise NotFound(f"No episode '{episode_id}'. Create it first.")
    return record


def start_live_research(ctx, episode_id: str, *, topic: str, approval_id: str, provider: str | None = None) -> dict:
    """Search for source candidates, then stop for evidence review.

    A search result is not an independently checked source or a licensed asset.
    This stage deliberately does not draft claims, scripts, or render media.
    """
    if ctx.settings.provider_mode != "live" or not ctx.settings.allow_live_run:
        raise ProviderModeError("Live research needs live mode and TMI_ALLOW_LIVE_RUN=1. No request was sent.")
    if not topic.strip():
        raise ValueError("A topic is required for live research.")
    chosen = provider or ("tavily" if ctx.settings.key_set("TAVILY_API_KEY") else "serper")
    if chosen not in ("tavily", "serper"):
        raise ValueError("Live research provider must be tavily or serper.")
    key_name = "TAVILY_API_KEY" if chosen == "tavily" else "SERPER_API_KEY"
    if not ctx.settings.key_set(key_name):
        raise MissingCredential(f"{key_name} is not configured. No request was sent.")
    approval = ctx.db.get_approval(approval_id) if approval_id else None
    if not approval or approval["status"] != "granted" or approval["kind"] != "spend":
        raise ApprovalRequired("Live research needs a granted spend approval. No request was sent.")
    if approval["provider"] != chosen or approval["operation"] != "search" or approval["episode_id"] != episode_id:
        raise ApprovalRequired("Spend approval does not match this episode and search provider. No request was sent.")
    paths = episode_paths(ctx.settings.data_dir, episode_id)
    existing = read_json(paths["research"], default={}) or {}
    if existing.get("retrieved") and existing.get("results"):
        raise TMIError("This episode already has live research candidates. Review them before starting another search.")
    if paths["episode"].is_file():
        record = load_episode(ctx, episode_id)
        if record["topic"] != topic:
            raise TMIError("Topic differs from the existing episode. No request was sent.")
    else:
        record = create_episode(ctx, episode_id, topic)
    from tmi.providers import serper_search, tavily_search

    if chosen == "tavily":
        response = tavily_search(ctx.settings, ctx.gate, ctx.transport, query=topic, approval_id=approval_id, episode_id=episode_id)
        raw_hits = response.get("results") or []
    else:
        response = serper_search(ctx.settings, ctx.gate, ctx.transport, query=topic, images=False, approval_id=approval_id, episode_id=episode_id)
        raw_hits = (response.get("response") or {}).get("organic") or []
    candidates = []
    seen = set()
    for hit in raw_hits:
        url = str(hit.get("url") or hit.get("link") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc or url in seen:
            continue
        seen.add(url)
        candidates.append({
            "source_id": f"candidate-{len(candidates) + 1:03d}",
            "title": str(hit.get("title") or "").strip(),
            "url": url,
            "snippet": str(hit.get("content") or hit.get("snippet") or "").strip(),
            "provider": chosen,
            "evidence_label": "Unverified",
            "source_reviewed": False,
            "licence_reviewed": False,
        })
    write_json(paths["research"], {
        "provider": chosen,
        "query": topic,
        "retrieved": True,
        "retrieved_at": now(),
        "candidate_only": True,
        "results": candidates,
        "note": "Search snippets are leads, not verified claims or media licences. Review each source before scripting.",
    })
    record["provider_mode"] = "live"
    _stage(record, "research", "needs_review", f"{len(candidates)} unverified source candidates; no script or media generated.")
    _save(paths, record)
    return {"status": "needs_review", "episode_id": episode_id, "research": str(paths["research"]), "candidate_count": len(candidates), "publish_ready": False}


def _save(paths, record) -> None:
    record["updated_at"] = now()
    write_json(paths["episode"], record)


def _stage(record, name, status, detail="") -> None:
    record["stages"][name] = {"status": status, "detail": detail, "at": now()}


def run_episode(ctx, episode_id: str, *, topic: str | None = None, approve_visuals: bool = False,
                mode: str = "mock", progress=None) -> dict:
    if mode not in ("mock", "live"):
        raise TMIError("mode must be mock or live")
    if mode == "live" and not ctx.settings.allow_live_run:
        raise ProviderModeError(
            "Live episode run refused. Set TMI_ALLOW_LIVE_RUN=1 after you mean to spend. No request was sent."
        )
    paths = episode_paths(ctx.settings.data_dir, episode_id)
    if not paths["episode"].is_file():
        create_episode(ctx, episode_id, topic or TOPIC)
    record = load_episode(ctx, episode_id)
    if topic:
        record["topic"] = topic
    record["provider_mode"] = mode
    record["publish_ready"] = False
    if not _is_jagannath(record["topic"]):
        if mode == "live":
            raise ProviderModeError("Live episode generation is not connected. No paid request was sent.")
        prior_research = read_json(paths["research"], default={}) or {}
        if prior_research.get("candidate_only") and prior_research.get("retrieved"):
            raise TMIError("This episode has live research candidates awaiting review. A mock run cannot replace them.")
        from tmi.reviewed_workflow import prepare_reviewed_episode

        if progress:
            progress(0, 1, "Preparing reviewed episode inputs")
        return prepare_reviewed_episode(ctx, episode_id, paths, record)
    def advance(done: int, message: str) -> None:
        if progress:
            progress(done, 12, message)

    advance(0, "Starting local episode")
    _research(ctx, paths, record, mode)
    advance(1, "Research fixture prepared")
    _script(paths, record)
    advance(2, "Script fixture prepared")
    _scenes(paths, record)
    advance(3, "Scene plan prepared")
    _voice(ctx, paths, record)
    advance(4, "Audio fixture prepared")
    _visuals(ctx, paths, record)
    advance(5, "Visual contact sheet prepared")
    if approve_visuals and not ctx.gate.content_granted(episode_id, "visuals"):
        ctx.gate.grant_content(
            episode_id,
            "visuals",
            "Operator passed --approve-visuals for this local run.",
        )
    if not ctx.gate.content_granted(episode_id, "visuals"):
        _stage(record, "approval", "pending", "Contact sheet is ready. Encoding has not started.")
        _save(paths, record)
        _mirror_costs(ctx, paths, episode_id)
        return {"status": "needs_approval", "episode_id": episode_id, "contact_sheet": str(paths["contact"])}
    _stage(record, "approval", "done", "Content approval granted.")
    _music(ctx, paths, record)
    advance(6, "Audio bed prepared")
    _render(ctx, paths, record, episode_id)
    advance(7, "Long video rendered")
    _shorts(ctx, paths, record)
    advance(8, "Short videos rendered")
    _thumbs(ctx, paths, record)
    advance(9, "Thumbnails prepared")
    _metadata(paths, record)
    advance(10, "Metadata prepared")
    _package(ctx, paths, record, episode_id)
    advance(11, "Package assembled")
    _save(paths, record)
    from tmi.acceptance import persist_qc

    report = persist_qc(ctx, episode_id)
    advance(12, "Quality checks complete")
    return {
        "status": "done",
        "episode_id": episode_id,
        "long": str(paths["long"]),
        "publish_ready": False,
        "qc": report,
    }


def _research(ctx, paths, record, mode: str) -> None:
    if mode == "live":
        raise ProviderModeError(
            "Live research is a gated client (tavily_search / serper_search / wikimedia_search) "
            "and is not started by the mock template runner. Call those clients with an approval. "
            "No request was sent."
        )
    payload = {
        "provider": "mock",
        "retrieved": False,
        "query": record["topic"],
        "results": [],
        "note": "No live search was run. This file is not a source list.",
    }
    write_json(paths["research"], payload)
    ctx.gate.record_mock(
        episode_id=record["id"],
        provider="mock",
        operation="research",
        note="Mock research. No URLs stored.",
    )
    _stage(record, "research", "done", "Unverified placeholder. No sources retrieved.")


def _script(paths, record) -> None:
    lines = [
        "# జగన్నాథ ఆలయం — ధృవీకరించని ముసాయిదా",
        "",
        "This script is a local template. It is not the output of a model and it is not sourced.",
        "Every claim is unverified. Do not publish it as a documentary.",
        "",
    ]
    for scene in SCENES:
        lines.append(f"## {scene['id']} {scene['title']} ({scene['duration_s']}s)")
        lines.append("")
        lines.append(scene["narration"])
        lines.append("")
    write_text(paths["script"], "\n".join(lines))
    _stage(record, "script", "done", "Template bank. Not a model reply.")


def _scenes(paths, record) -> None:
    scenes = []
    cursor = 0.0
    for scene in SCENES:
        claims = claims_for(scene)
        scenes.append(
            {
                "id": scene["id"],
                "title": scene["title"],
                "duration_s": scene["duration_s"],
                "start_s": round(cursor, 3),
                "narration": scene["narration"],
                "claims": claims,
                "aspect": "16:9",
                "width": LONG_W,
                "height": LONG_H,
            }
        )
        cursor += scene["duration_s"]
    write_json(
        paths["scenes"],
        {"scenes": scenes, "total_duration_s": cursor, "aspect": "16:9", "fps": FPS},
    )
    record["target_duration_s"] = cursor
    _stage(record, "scenes", "done", f"{len(scenes)} scenes, {cursor:.0f}s")


def _voice(ctx, paths, record) -> None:
    duration = float(record["target_duration_s"])
    tone_wav(paths["narration"], duration, 220)
    cues = []
    for scene in read_json(paths["scenes"])["scenes"]:
        claims = scene["claims"]
        slice_s = scene["duration_s"] / max(1, len(claims))
        start = scene["start_s"]
        for claim in claims:
            end = start + slice_s
            cues.append(
                {
                    "start": round(start, 3),
                    "end": round(end, 3),
                    "text": claim["text"],
                    "scene_id": scene["id"],
                }
            )
            start = end
    write_json(
        paths["timestamps"],
        {
            "mock": True,
            "method": "estimated_even_split_not_asr",
            "provider": "mock",
            "note": "Not ElevenLabs character alignment. A live run stores provider alignment only.",
            "cues": cues,
        },
    )
    ctx.gate.record_mock(
        episode_id=record["id"],
        provider="mock",
        operation="voice",
        note="Local sine narration bed. Not speech. Not an ElevenLabs result.",
    )
    _stage(record, "voice", "done", "Mock tone plus estimated cues.")


def _visuals(ctx, paths, record) -> None:
    paths["visuals"].mkdir(parents=True, exist_ok=True)
    stills = []
    scenes = read_json(paths["scenes"])["scenes"]
    for index, scene in enumerate(scenes):
        dest = paths["visuals"] / f"{scene['id']}.png"
        scene_still(
            dest,
            root=ctx.settings.project_root,
            index=index,
            title=scene["title"],
            narration=scene["narration"],
            total=len(scenes),
        )
        stills.append(str(dest))
    contact_sheet([Path(item) for item in stills], paths["contact"])
    ctx.gate.record_mock(
        episode_id=record["id"],
        provider="mock",
        operation="visuals",
        note="Drawn placeholders. Not photographs and not Imagen/Kling/Runway output.",
    )
    _stage(record, "visuals", "done", "Placeholders and contact sheet.")


def _music(ctx, paths, record) -> None:
    duration = float(record["target_duration_s"])
    tone_wav(paths["music"], duration, 110)
    tone_wav(paths["sfx"], 2.0, 440)
    write_json(
        paths["audio"] / "licences.json",
        {
            "music": {
                "licence": "none — local tone, not a music licence",
                "provider": "mock",
                "note": "Not Eleven Music. Not a licensed bed.",
            },
            "sfx": {
                "licence": "none — local tone, not a sound-effect licence",
                "provider": "mock",
            },
            "narration": {
                "licence": "none — local tone, not a voice licence",
                "provider": "mock",
            },
        },
    )
    ctx.gate.record_mock(
        episode_id=record["id"],
        provider="mock",
        operation="music",
        note="Local tone. No music licence is claimed.",
    )
    _stage(record, "music", "done", "Mock bed. Licence field is none.")


def _render(ctx, paths, record, episode_id: str) -> None:
    ctx.gate.require_content(episode_id, "visuals")
    scenes = read_json(paths["scenes"])["scenes"]
    segments = []
    for scene in scenes:
        image = paths["visuals"] / f"{scene['id']}.png"
        dest = paths["renders"] / f"{scene['id']}.mp4"
        encode_still(image, dest, scene["duration_s"], width=LONG_W, height=LONG_H)
        segments.append(dest)
    concat_copy(segments, paths["long"], paths["renders"] / "concat")
    ctx.gate.record_mock(
        episode_id=episode_id,
        provider="ffmpeg",
        operation="render",
        note="Local FFmpeg assembly of placeholder stills.",
    )
    _stage(record, "render", "done", str(paths["long"].name))


def _shorts(ctx, paths, record) -> None:
    scenes = read_json(paths["scenes"])["scenes"]
    paths["shorts"].mkdir(parents=True, exist_ok=True)
    made = []
    beats = []
    for number, (index, duration) in enumerate(zip(SHORT_INDEXES, SHORT_DURATIONS_S), start=1):
        scene = scenes[index]
        image = paths["visuals"] / f"short_{number:02d}.png"
        short_still(
            image,
            root=ctx.settings.project_root,
            index=number,
            title=scene["title"],
            narration=scene["narration"],
        )
        dest = paths["shorts"] / f"short_{number:02d}.mp4"
        encode_still(image, dest, duration, width=SHORT_W, height=SHORT_H)
        paths["short_covers"].mkdir(parents=True, exist_ok=True)
        shutil.copy2(image, paths["short_covers"] / f"short_{number:02d}_cover.png")
        beats.append({
            "short": number,
            "source_scene": scene["id"],
            "duration_s": duration,
            "beats": ["hook", "context", "evidence_label", "payoff", "cta"],
            "misleading_context_check": "required_before_publish",
        })
        made.append(dest.name)
    write_json(paths["shorts"] / "shorts_plan.json", {"items": beats})
    record["shorts"] = made
    _stage(record, "shorts", "done", f"{len(made)} vertical shorts")


def _thumbs(ctx, paths, record) -> None:
    titles = [
        ("జగన్నాథ ఆలయం", "Unverified Telugu draft"),
        ("మూలాలు లేవు", "No sources in this run"),
        ("ప్రచురణకు కాదు", "Not publish-ready"),
    ]
    made = []
    for index, (te, en) in enumerate(titles, start=1):
        dest = paths["thumbs"] / f"thumb_{index:02d}.png"
        thumbnail(dest, root=ctx.settings.project_root, title_te=te, title_en=en, variant=index)
        made.append(dest.name)
    record["thumbnails"] = made
    ctx.gate.record_mock(
        episode_id=record["id"],
        provider="local",
        operation="thumbnails",
        note="Local title cards.",
    )
    _stage(record, "thumbnails", "done", f"{len(made)} thumbnails")


def _metadata(paths, record) -> None:
    scenes = read_json(paths["scenes"])["scenes"]
    chapters = []
    for scene in scenes:
        chapters.append(
            {
                "start_s": scene["start_s"],
                "title": scene["title"],
            }
        )
    payload = {
        "title": "జగన్నాథ ఆలయం — ధృవీకరించని ముసాయిదా",
        "title_en": "Jagannath Temple — unverified draft",
        "description": (
            "Unverified local draft from Trend Mintt Studio mock mode. "
            "No sources were retrieved. This package is not publish-ready. "
            "Do not present the narration as checked history."
        ),
        "tags": ["draft", "unverified", "Telugu", "Jagannath", "not-publish-ready"],
        "chapters": chapters,
        "language": "te",
        "privacyStatus": "private",
        "publish_ready": False,
        "provider_mode": record["provider_mode"],
    }
    write_json(paths["metadata"], payload)
    record["publish_ready"] = False
    _stage(record, "metadata", "done", "publish_ready false")


def _package(ctx, paths, record, episode_id: str) -> None:
    if paths["package"].exists():
        shutil.rmtree(paths["package"])
    for name in ("LONG", "SHORTS", "THUMBNAILS"):
        (paths["package"] / name).mkdir(parents=True, exist_ok=True)
    shutil.copy2(paths["long"], paths["package"] / "LONG" / "long.mp4")
    for item in paths["shorts"].glob("*.mp4"):
        shutil.copy2(item, paths["package"] / "SHORTS" / item.name)
    if paths["short_covers"].is_dir():
        for item in paths["short_covers"].glob("*.png"):
            shutil.copy2(item, paths["package"] / "SHORTS" / item.name)
    for item in paths["thumbs"].glob("*.png"):
        shutil.copy2(item, paths["package"] / "THUMBNAILS" / item.name)
    for name in ("metadata.json", "script.md", "scenes.json", "research.json", "qc_report.json", "qc_report.md"):
        pass
    shutil.copy2(paths["script"], paths["package"] / "script.md")
    shutil.copy2(paths["scenes"], paths["package"] / "scenes.json")
    shutil.copy2(paths["research"], paths["package"] / "research.json")
    shutil.copy2(paths["metadata"], paths["package"] / "metadata.json")
    _mirror_costs(ctx, paths, episode_id)
    shutil.copy2(paths["costs"], paths["package"] / "costs.jsonl")
    write_text(
        paths["package"] / "README.txt",
        "Trend Mintt Studio package.\n"
        "publish_ready is false for this mock run.\n"
        "Narration audio is a local tone, not speech.\n"
        "Stills are drawings, not photographs of the temple.\n",
    )
    _stage(record, "package", "done", str(paths["package"]))
    _save(paths, record)


def _mirror_costs(ctx, paths, episode_id: str) -> None:
    rows = ctx.db.ledger(episode_id)
    lines = []
    for row in rows:
        lines.append(
            {
                "ts": row["ts"],
                "provider": row["provider"],
                "operation": row["operation"],
                "estimated_usd": row["estimated_usd"],
                "actual_usd": row["actual_usd"],
                "mock": bool(row["mock"]),
                "note": row["note"],
            }
        )
    paths["costs"].parent.mkdir(parents=True, exist_ok=True)
    paths["costs"].write_text(
        "\n".join(__import__("json").dumps(item, ensure_ascii=False) for item in lines) + ("\n" if lines else ""),
        encoding="utf-8",
    )


def import_file(ctx, episode_id: str, *, kind: str, file: Path, licence: str, source: str) -> dict:
    if kind not in ("narration", "music", "sfx", "visual", "clip"):
        raise TMIError("kind must be narration, music, sfx, visual, or clip")
    if not licence or not licence.strip():
        raise TMIError("A licence note is required. The desk will not invent one.")
    if not source or not source.strip():
        raise TMIError("A source note is required. Say where the file came from.")
    if not file.is_file():
        raise NotFound(f"File not found: {file}")
    paths = episode_paths(ctx.settings.data_dir, episode_id)
    if not paths["episode"].is_file():
        raise NotFound(f"No episode '{episode_id}'")
    dest_dir = paths["root"] / "imported"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / file.name
    shutil.copy2(file, dest)
    manifest = read_json(paths["imports"], default={"items": []}) or {"items": []}
    item = {
        "kind": kind,
        "file": str(dest),
        "licence": licence.strip(),
        "source": source.strip(),
        "provider": "manual",
        "retrieved": True,
        "at": now(),
    }
    manifest["items"].append(item)
    write_json(paths["imports"], manifest)
    return item


def add_owner_source(ctx, episode_id: str, *, title: str, url: str, licence: str, note: str) -> dict:
    if not (title and url and licence and note):
        raise TMIError("title, url, licence, and note are all required. Nothing was marked verified.")
    paths = episode_paths(ctx.settings.data_dir, episode_id)
    research = read_json(paths["research"])
    if not research:
        raise NotFound("Research file is missing.")
    item = {
        "title": title,
        "url": url,
        "licence": licence,
        "note": note,
        "provider": "owner",
        "retrieved": False,
        "owner_attested": True,
        "independently_verified_by_software": False,
    }
    research.setdefault("owner_sources", []).append(item)
    write_json(paths["research"], research)
    return item
