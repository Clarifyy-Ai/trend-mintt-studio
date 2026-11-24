"""Versioned, local video edits initiated from ordinary chat instructions."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path

from tmi.errors import RenderError
from tmi.paths import brand_logo
from tmi.render import probe
from tmi.util import now, read_json, write_json

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm"}
MAX_INPUT_BYTES = 8_000_000_000


def _projects_root(ctx) -> Path:
    return ctx.settings.data_dir / "video_projects"


def _context_path(ctx, agent_id: str) -> Path:
    if not ctx.db.get_agent(agent_id):
        raise ValueError("Select an existing agent before attaching a video")
    conversation_id = ctx.db.active_conversation_id(agent_id)
    selected = ctx.settings.data_dir / "chat_context" / f"{agent_id}_{conversation_id}.json"
    legacy = ctx.settings.data_dir / "chat_context" / f"{agent_id}.json"
    if not selected.exists() and legacy.is_file():
        active = next((item for item in ctx.db.conversations(agent_id) if item["id"] == conversation_id), None)
        if active and active["title"] == "Previous chat":
            selected.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(legacy, selected)
    return selected


def current_attachment(ctx, agent_id: str) -> dict | None:
    """Return the selected video project for this agent, including latest output."""
    path = _context_path(ctx, agent_id)
    selected = read_json(path, default={}) or {}
    if not selected.get("project_id"):
        return None
    project = read_json(_projects_root(ctx) / selected["project_id"] / "project.json", default={}) or {}
    if project.get("owner_agent_id") != agent_id:
        return None
    return project


def list_edit_projects(ctx, agent_id: str) -> list[dict]:
    _context_path(ctx, agent_id)
    root = _projects_root(ctx)
    if not root.is_dir():
        return []
    projects = []
    for folder in root.iterdir():
        if not folder.is_dir():
            continue
        item = read_json(folder / "project.json", default={}) or {}
        if item.get("owner_agent_id") == agent_id:
            projects.append(item)
    return sorted(projects, key=lambda item: item.get("created_at", ""), reverse=True)


def select_edit_project(ctx, agent_id: str, project_id: str) -> dict:
    project_id = project_id.strip()
    if not re.fullmatch(r"[0-9a-f]{12}", project_id):
        raise ValueError("Unknown video project")
    project = read_json(_projects_root(ctx) / project_id / "project.json", default={}) or {}
    if project.get("owner_agent_id") != agent_id:
        raise ValueError("Video project is unavailable to this agent")
    write_json(_context_path(ctx, agent_id), {"project_id": project_id})
    return project


def attach_video(ctx, agent_id: str, source_path: Path) -> dict:
    """Import a selected local video, preserving the original and prior projects."""
    source = Path(source_path).expanduser().resolve()
    if source.suffix.lower() not in VIDEO_EXTENSIONS or not source.is_file():
        raise ValueError("Select an existing MP4, MOV, MKV, or WebM video")
    if source.stat().st_size <= 0 or source.stat().st_size > MAX_INPUT_BYTES:
        raise ValueError("Video must be nonempty and smaller than 8 GB")
    source_info = probe(source)
    if source_info["width"] <= 0 or source_info["height"] <= 0 or source_info["duration"] <= 0:
        raise ValueError("Selected file has no playable video stream")
    _context_path(ctx, agent_id)
    project_id = uuid.uuid4().hex[:12]
    root = _projects_root(ctx) / project_id
    inputs = root / "inputs"
    inputs.mkdir(parents=True, exist_ok=False)
    imported = inputs / f"original{source.suffix.lower()}"
    temporary = inputs / f"original.importing{source.suffix.lower()}"
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, imported)
        project = {
            "project_id": project_id, "owner_agent_id": agent_id,
            "original_name": source.name, "source_video": str(imported),
            "active_video": str(imported), "created_at": now(),
            "versions": [], "source_metadata": source_info,
        }
        write_json(root / "project.json", project)
        write_json(_context_path(ctx, agent_id), {"project_id": project_id})
        return project
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def attach_edit_asset(ctx, agent_id: str, source_path: Path, *, kind: str) -> dict:
    """Import a subtitle, logo, or explicitly chosen second clip."""
    if kind not in {"subtitles", "logo", "clip"}:
        raise ValueError("Only subtitle, logo, and second-video edit assets are supported")
    source = Path(source_path).expanduser().resolve()
    allowed = {"subtitles": {".srt"}, "logo": {".png"}, "clip": VIDEO_EXTENSIONS}[kind]
    if not source.is_file() or source.suffix.lower() not in allowed:
        raise ValueError("Select an SRT subtitle file, PNG logo, or supported video")
    maximum = MAX_INPUT_BYTES if kind == "clip" else 10_000_000
    if not 0 < source.stat().st_size <= maximum:
        raise ValueError("Edit asset is empty or too large")
    if kind == "clip" and probe(source)["duration"] <= 0:
        raise ValueError("Second video has no playable duration")
    if kind == "subtitles":
        data = source.read_text(encoding="utf-8-sig")
        if not re.search(r"\d\d:\d\d:\d\d[,\.]\d{3}\s*-->\s*\d\d:\d\d:\d\d[,\.]\d{3}", data):
            raise ValueError("The SRT file has no timed subtitle cues")
    project, root, _ = _project_input(ctx, agent_id)
    destination = root / "inputs" / f"{kind[0]}-{uuid.uuid4().hex[:8]}{source.suffix.lower()}"
    temporary = destination.with_suffix(".tmp")
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, destination)
        project.setdefault("assets", {})[kind] = str(destination)
        write_json(root / "project.json", project)
    finally:
        temporary.unlink(missing_ok=True)
    return {"project_id": project["project_id"], "kind": kind, "path": str(destination)}


def _seconds(raw: str) -> float:
    parts = raw.strip().split(":")
    if not 1 <= len(parts) <= 3:
        raise ValueError("Use seconds or mm:ss for edit times")
    numbers = [float(part) for part in parts]
    if any(part < 0 for part in numbers):
        raise ValueError("Edit times must be nonnegative")
    if len(numbers) == 1:
        return numbers[0]
    if len(numbers) == 2:
        return numbers[0] * 60 + numbers[1]
    return numbers[0] * 3600 + numbers[1] * 60 + numbers[2]


_TIME = r"(\d+(?::\d{1,2}){0,2}(?:\.\d+)?)"


def parse_edit_intent(text: str) -> dict | None:
    """Parse supported local edits; return None for unrelated chat."""
    value = text.strip().lower()
    if not value:
        return None
    match = re.search(rf"\b(?:keep|extract|save|export)\s+(?:only\s+)?(?:the\s+)?(?:segment|clip|part|range|video)?\s*(?:from|between)\s+{_TIME}\s+(?:to|and|-)\s+{_TIME}", value)
    if match:
        return {"operation": "keep_range", "start_s": _seconds(match[1]), "end_s": _seconds(match[2])}
    match = re.search(rf"\bsplit\s+(?:(?:this|the|my)\s+)?(?:video|clip)\s+(?:at|after)\s+{_TIME}\s*(?:seconds?|s)?", value)
    if match:
        return {"operation": "split", "seconds": _seconds(match[1])}
    if re.search(r"\b(?:merge|combine|join|concatenate)\b.{0,45}\b(?:videos?|clips?)\b", value):
        return {"operation": "merge"}
    if re.search(r"\b(music|cinematic|transition|noise|replace scene|b-roll)\b", value):
        return {"operation": "unsupported"}
    steps = []
    length = re.search(rf"(?:to|as|for)\s+{_TIME}\s*(?:seconds?|s)(?:\b|[- ])", value)
    if length and re.search(r"\b(trim|shorten|make|export|create)\b", value):
        steps.append({"operation": "keep_start", "seconds": _seconds(length[1])})
    if re.search(r"\b(vertical|reel|9:16)\b", value):
        steps.append({"operation": "vertical"})
    if re.search(r"\b(?:add|overlay|use|put|include)\b.{0,40}\blogo\b", value):
        steps.append({"operation": "logo"})
    if re.search(r"\b(?:add|burn|use|include)\b.{0,40}\bsubtitles?\b", value):
        steps.append({"operation": "subtitles"})
    if len(steps) > 1:
        return {"operation": "compose", "steps": steps}
    if len(steps) == 1 and steps[0]["operation"] != "keep_start":
        return steps[0]
    match = re.search(rf"(?:remove|cut|delete)\s+(?:the\s+)?(?:middle\s+)?(?:portion\s+)?between\s+{_TIME}\s+(?:and|to|-)\s+{_TIME}", value)
    if match:
        return {"operation": "remove_range", "start_s": _seconds(match[1]), "end_s": _seconds(match[2])}
    match = re.search(rf"(?:trim|cut|remove|delete)\s+(?:the\s+)?first\s+{_TIME}\s*(?:seconds?|s)?", value)
    if match:
        return {"operation": "remove_start", "seconds": _seconds(match[1])}
    match = re.search(rf"(?:trim|cut|shorten|make)(?:\s+(?:this|the|my))?\s+video\s+(?:down\s+)?(?:to\s+)?{_TIME}\s*(?:seconds?|s)?", value)
    if match:
        return {"operation": "keep_start", "seconds": _seconds(match[1])}
    match = re.search(rf"(?:trim|shorten)\s+to\s+{_TIME}\s*(?:seconds?|s)?", value)
    if match:
        return {"operation": "keep_start", "seconds": _seconds(match[1])}
    if re.search(r"(?:extract|save|export)\s+(?:the\s+)?audio", value):
        return {"operation": "extract_audio"}
    if re.search(r"\brotate\b", value):
        if re.search(r"\b(?:counterclockwise|anticlockwise|left)\b", value):
            return {"operation": "rotate", "direction": "left"}
        if re.search(r"\b(?:clockwise|right)\b", value):
            return {"operation": "rotate", "direction": "right"}
        return {"operation": "unsupported"}
    match = re.search(r"(?:resize|scale|export|make)(?:\s+(?:this|the|my))?\s+video\s+(?:to|at|in)\s+(720p|1080p|4k|1080x1920|1920x1080|1080x1080)", value)
    if not match:
        match = re.search(r"(?:resize|scale|export)\s+(?:to|at|in)\s+(720p|1080p|4k|1080x1920|1920x1080|1080x1080)", value)
    if match:
        dimensions = {"720p": (1280, 720), "1080p": (1920, 1080), "4k": (3840, 2160),
                      "1080x1920": (1080, 1920), "1920x1080": (1920, 1080), "1080x1080": (1080, 1080)}
        return {"operation": "resize", "width": dimensions[match[1]][0], "height": dimensions[match[1]][1]}
    match = re.search(r"(?:change|set|make)(?:\s+(?:the|this|my))?\s+video\s+speed\s+(?:to|at)\s*(\d+(?:\.\d+)?)\s*x", value)
    if not match:
        match = re.search(r"(?:slow\s*motion|time\s*lapse|timelapse)\s+(\d+(?:\.\d+)?)\s*x", value)
    if match:
        return {"operation": "speed", "rate": float(match[1])}
    if re.search(r"\b(trim|cut|remove|resize|crop|speed|slow motion|time lapse|extract audio|edit video|scene|cinematic|subtitle|noise|music|transition)\b", value):
        return {"operation": "unsupported"}
    return None


def _project_input(ctx, agent_id: str) -> tuple[dict, Path, Path]:
    project = current_attachment(ctx, agent_id)
    if not project:
        raise ValueError("Attach a video in chat before requesting an edit")
    root = (_projects_root(ctx) / project["project_id"]).resolve()
    source = Path(project["active_video"]).resolve()
    if not source.is_relative_to(root) or not source.is_file():
        raise ValueError("Active video is missing from its project")
    return project, root, source


def queue_chat_edit(ctx, jobs, agent_id: str, intent: dict) -> dict:
    """Schedule a real production job and return its persisted ID immediately."""
    if intent["operation"] == "unsupported":
        raise ValueError("That edit is not wired yet. Supported: time cuts, split, merge with an attached clip, vertical reframing, logo and supplied SRT subtitles, resize, speed, and audio extraction.")
    project, _, source = _project_input(ctx, agent_id)
    info = probe(source)
    duration = info["duration"]
    operation = intent["operation"]
    steps = intent.get("steps", [intent]) if operation == "compose" else [intent]
    if operation == "compose" and (not isinstance(steps, list) or len(steps) < 2 or len(steps) > 5):
        raise ValueError("A composite edit needs two to five supported steps")
    if operation in {"compose", "vertical", "logo", "subtitles"}:
        allowed = {"keep_start", "vertical", "logo", "subtitles"}
        if any(not isinstance(step, dict) or step.get("operation") not in allowed for step in steps):
            raise ValueError("This edit combination is not supported")
        if len({step["operation"] for step in steps}) != len(steps):
            raise ValueError("Edit steps cannot be repeated")
        for step in steps:
            if step["operation"] == "keep_start" and not 0 < float(step.get("seconds", 0)) < duration:
                raise ValueError("The requested length must be shorter than the video")
        assets = project.get("assets") or {}
        if any(step["operation"] == "subtitles" for step in steps) and not assets.get("subtitles"):
            raise ValueError("Attach a timed SRT subtitle file to this video before asking to burn subtitles")
        if any(step["operation"] == "logo" for step in steps) and not (assets.get("logo") or brand_logo(ctx.settings.project_root)):
            raise ValueError("Attach a PNG logo before asking for a logo overlay")
    if operation == "remove_range" and not 0 < intent["start_s"] < intent["end_s"] < duration:
        raise ValueError("The removal range must fall inside the video")
    if operation == "keep_range" and not 0 <= intent["start_s"] < intent["end_s"] <= duration:
        raise ValueError("The kept range must fall inside the video")
    if operation == "split" and not 0 < intent["seconds"] < duration:
        raise ValueError("The split time must fall inside the video")
    if operation == "merge":
        clip_value = (project.get("assets") or {}).get("clip")
        if not clip_value:
            raise ValueError("Attach a second video clip before requesting a merge")
        clip = Path(clip_value).resolve()
        root = (_projects_root(ctx) / project["project_id"]).resolve()
        if not clip.is_relative_to(root) or not clip.is_file():
            raise ValueError("Attached second clip is missing from this project")
        second_info = probe(clip)
        if info["has_audio"] != second_info["has_audio"]:
            raise ValueError("Both clips must have audio, or both must be silent, for this merge")
    if operation == "remove_start" and not 0 < intent["seconds"] < duration:
        raise ValueError("The trim time must fall inside the video")
    if operation == "keep_start" and not 0 < intent["seconds"] < duration:
        raise ValueError("The requested length must be shorter than the video")
    if operation == "speed" and not 0.5 <= intent["rate"] <= 2.0:
        raise ValueError("Speed must be between 0.5x and 2x")
    if operation == "rotate" and intent.get("direction") not in {"left", "right"}:
        raise ValueError("Choose a 90-degree left or right rotation")
    version = uuid.uuid4().hex[:12]
    payload = {"agent_id": agent_id, "project_id": project["project_id"], "source": str(source),
               "version": version, "intent": intent}
    if operation == "merge":
        payload["clip"] = str(clip)
    if hasattr(ctx.db, "active_conversation_id"):
        payload["conversation_id"] = ctx.db.active_conversation_id(agent_id)
    job_id = jobs.enqueue("video_edit", payload, lane="production")
    return {"job_id": job_id, "project_id": project["project_id"], "operation": operation}


def _execute(command: list[str], *, cwd: Path | None = None) -> None:
    kwargs = {"capture_output": True, "check": False, "cwd": cwd}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(command, **kwargs)
    if result.returncode:
        raise RenderError(result.stderr.decode("utf-8", errors="replace")[-1500:] or "FFmpeg edit failed")


def _execute_encoded(command: list[str], *, cwd: Path | None = None,
                     profile: str = "youtube_1080p") -> None:
    """Run a command whose __VIDEO_ENCODER__ slot takes encoder_args(); GPU->CPU retry once."""
    from tmi.encoders import run_with_fallback

    if "__VIDEO_ENCODER__" not in command:
        _execute(command, cwd=cwd)
        return

    def build(args: list[str]) -> list[str]:
        out: list[str] = []
        for item in command:
            out.extend(args if item == "__VIDEO_ENCODER__" else [item])
        return out

    run_with_fallback(build, profile, lambda cmd: _execute(cmd, cwd=cwd))


def _run_split(ctx, payload: dict, project: dict, project_file: Path,
               source: Path, info: dict, versions: Path) -> dict:
    """Produce and validate both halves before recording a split version."""
    from tmi.video_qc import validate_video

    at = float(payload["intent"]["seconds"])
    if not 0 < at < info["duration"]:
        raise ValueError("The split time must fall inside the video")
    parts = ((0.0, at), (at, info["duration"] - at))
    outputs = [versions / f"{payload['version']}-{index}.mp4" for index in (1, 2)]
    temporary = [versions / f"{payload['version']}-{index}.tmp.mp4" for index in (1, 2)]
    if any(path.exists() for path in outputs + temporary):
        raise ValueError("Split version already exists")
    reports = []
    try:
        for (offset, length), draft in zip(parts, temporary):
            command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                       "-ss", f"{offset:.3f}", "-i", str(source),
                       "-t", f"{length:.3f}", "-map", "0:v:0", "-map", "0:a:0?",
                       "__VIDEO_ENCODER__"]
            if info["has_audio"]:
                command += ["-c:a", "aac", "-b:a", "192k"]
            command += ["-movflags", "+faststart", str(draft)]
            _execute_encoded(command)
            reports.append(validate_video(draft, expected_duration_s=length,
                                          expected_width=info["width"],
                                          expected_height=info["height"],
                                          require_audio=info["has_audio"]))
        for draft, output in zip(temporary, outputs):
            os.replace(draft, output)
        for report, output in zip(reports, outputs):
            report["path"] = str(output)
            for check in report.get("checks", []):
                if check.get("id") == "file_exists":
                    check["detail"] = str(output)
        qc = {"passed": True, "parts": reports, "paths": [str(path) for path in outputs]}
        qc_file = versions / f"{payload['version']}.qc.json"
        write_json(qc_file, qc)
        project["versions"].append({
            "version": payload["version"], "operation": "split", "input": str(source),
            "output": str(outputs[0]), "outputs": [str(path) for path in outputs],
            "created_at": now(), "qc": qc, "qc_file": str(qc_file),
        })
        write_json(project_file, project)
        return {"status": "done", "project_id": project["project_id"],
                "operation": "split", "output": str(outputs[0]),
                "outputs": [str(path) for path in outputs], "qc": qc,
                "qc_file": str(qc_file)}
    except Exception:
        for output in outputs:
            output.unlink(missing_ok=True)
        raise
    finally:
        for draft in temporary:
            draft.unlink(missing_ok=True)


def run_edit_job(ctx, payload: dict) -> dict:
    """Render, fully validate, then promote a new version without touching source."""
    project_id = payload["project_id"]
    if not re.fullmatch(r"[0-9a-f]{12}", project_id):
        raise ValueError("Invalid project ID")
    root = (_projects_root(ctx) / project_id).resolve()
    if not re.fullmatch(r"[0-9a-f]{12}", payload["version"]):
        raise ValueError("Invalid edit version")
    project_file = root / "project.json"
    project = read_json(project_file, default={}) or {}
    if project.get("owner_agent_id") != payload["agent_id"]:
        raise ValueError("Video project is unavailable to this agent")
    source = Path(payload["source"]).resolve()
    if not source.is_relative_to(root) or not source.is_file():
        raise ValueError("Edit source is outside its project")
    info = probe(source)
    intent = payload["intent"]
    operation = intent["operation"]
    versions = root / "versions"
    versions.mkdir(exist_ok=True)
    extension = ".wav" if operation == "extract_audio" else ".mp4"
    output = versions / f"{payload['version']}{extension}"
    temporary = versions / f"{payload['version']}.rendering{extension}"
    if output.exists() or temporary.exists():
        raise ValueError("Edit version already exists")
    if operation == "split":
        return _run_split(ctx, payload, project, project_file, source, info, versions)
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    expected_duration = info["duration"]
    width, height = info["width"], info["height"]
    has_audio = info["has_audio"]
    composite = operation in {"compose", "vertical", "logo", "subtitles"}
    subtitle_copy = None
    if operation == "remove_start":
        amount = float(intent["seconds"])
        expected_duration -= amount
        command += ["-ss", f"{amount:.3f}", "-i", str(source)]
    else:
        command += ["-i", str(source)]
    if operation == "keep_start":
        expected_duration = float(intent["seconds"])
        command += ["-t", f"{expected_duration:.3f}"]
    elif operation == "keep_range":
        start, end = float(intent["start_s"]), float(intent["end_s"])
        if not 0 <= start < end <= info["duration"]:
            raise ValueError("The kept range must fall inside the video")
        expected_duration = end - start
        command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                   "-ss", f"{start:.3f}", "-i", str(source),
                   "-t", f"{expected_duration:.3f}"]
    elif operation == "remove_range":
        start, end = float(intent["start_s"]), float(intent["end_s"])
        expected_duration -= end - start
        if has_audio:
            graph = (f"[0:v]trim=start=0:end={start},setpts=PTS-STARTPTS[v0];"
                     f"[0:a]atrim=start=0:end={start},asetpts=PTS-STARTPTS[a0];"
                     f"[0:v]trim=start={end},setpts=PTS-STARTPTS[v1];"
                     f"[0:a]atrim=start={end},asetpts=PTS-STARTPTS[a1];"
                     "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
            command += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]"]
        else:
            graph = (f"[0:v]trim=start=0:end={start},setpts=PTS-STARTPTS[v0];"
                     f"[0:v]trim=start={end},setpts=PTS-STARTPTS[v1];"
                     "[v0][v1]concat=n=2:v=1:a=0[v]")
            command += ["-filter_complex", graph, "-map", "[v]"]
    elif operation == "resize":
        width, height = int(intent["width"]), int(intent["height"])
        filter_ = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                   f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2")
        command += ["-vf", filter_]
    elif operation == "speed":
        rate = float(intent["rate"])
        expected_duration /= rate
        command += ["-vf", f"setpts=PTS/{rate}"]
        if has_audio:
            command += ["-af", f"atempo={rate}"]
    elif operation == "rotate":
        direction = intent.get("direction")
        if direction not in {"left", "right"}:
            raise ValueError("Choose a 90-degree left or right rotation")
        width, height = height, width
        command += ["-vf", "transpose=2" if direction == "left" else "transpose=1"]
    elif operation == "extract_audio":
        if not has_audio:
            raise ValueError("This video has no audio stream to extract")
        command += ["-vn", "-c:a", "pcm_s16le", str(temporary)]
    elif operation == "merge":
        clip = Path(payload.get("clip", "")).resolve()
        if not clip.is_relative_to(root) or not clip.is_file():
            raise ValueError("Second clip is outside this project")
        second = probe(clip)
        if info["has_audio"] != second["has_audio"]:
            raise ValueError("Both clips must have audio, or both must be silent")
        expected_duration += second["duration"]
        command += ["-i", str(clip)]
        transform = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                     f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
                     "fps=30,setsar=1,setpts=PTS-STARTPTS")
        if has_audio:
            graph = (f"[0:v]{transform}[v0];[1:v]{transform}[v1];"
                     "[0:a]aresample=48000,asetpts=PTS-STARTPTS[a0];"
                     "[1:a]aresample=48000,asetpts=PTS-STARTPTS[a1];"
                     "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
            command += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]"]
        else:
            graph = (f"[0:v]{transform}[v0];[1:v]{transform}[v1];"
                     "[v0][v1]concat=n=2:v=1:a=0[v]")
            command += ["-filter_complex", graph, "-map", "[v]"]
    elif composite:
        steps = intent.get("steps", [intent]) if operation == "compose" else [intent]
        allowed = {"keep_start", "vertical", "logo", "subtitles"}
        names = [step.get("operation") for step in steps if isinstance(step, dict)]
        if len(names) != len(steps) or len(set(names)) != len(names) or not set(names) <= allowed:
            raise ValueError("Unsupported composite edit steps")
        selected = set(names)
        if "keep_start" in selected:
            length = float(next(step["seconds"] for step in steps if step["operation"] == "keep_start"))
            if not 0 < length < info["duration"]:
                raise ValueError("Requested length must fall inside the video")
            expected_duration = length
        assets = project.get("assets") or {}
        def checked_asset(kind: str) -> Path:
            value = assets.get(kind)
            if kind == "logo" and not value:
                value = brand_logo(ctx.settings.project_root)
            if not value:
                raise ValueError(f"Attach a {kind} asset before this edit")
            path = Path(value).resolve()
            if kind == "subtitles" and not path.is_relative_to(root):
                raise ValueError("Subtitle file is outside this video project")
            if kind == "logo" and not (path.is_relative_to(root) or
                                       path.is_relative_to((ctx.settings.project_root / "brand").resolve())):
                raise ValueError("Logo file is outside the project or brand folder")
            if not path.is_file():
                raise ValueError(f"{kind.title()} file is missing")
            return path
        filters = []
        if "vertical" in selected:
            width, height = 1080, 1920
            filters.append("scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920")
        if "subtitles" in selected:
            original_srt = checked_asset("subtitles")
            subtitle_copy = versions / f"{payload['version']}.srt"
            if subtitle_copy.exists():
                raise ValueError("Subtitle copy for edit version already exists")
            shutil.copy2(original_srt, subtitle_copy)
            sub_filter = f"subtitles=filename='{subtitle_copy.name}'"
            from tmi import effects
            if effects.TELUGU_FONT.is_file() and effects.has_telugu(
                    subtitle_copy.read_text(encoding="utf-8-sig", errors="replace")):
                # Use the bundled Noto Sans Telugu (HarfBuzz-shaped by libass) instead of
                # whatever system fallback font libass would otherwise pick.
                sub_filter += (f":fontsdir={effects.filter_path(effects.FONT_DIR)}"
                               ":force_style='FontName=Noto Sans Telugu'")
            filters.append(sub_filter)
        if "logo" in selected:
            logo = checked_asset("logo")
            command += ["-i", str(logo)]
            if "keep_start" in selected:
                command += ["-t", f"{expected_duration:.3f}"]
            base = ",".join(filters) if filters else "null"
            graph = (f"[0:v]{base}[base];[1:v]scale=160:-1[mark];"
                     "[base][mark]overlay=x=W-w-44:y=90:eof_action=repeat[vout]")
            command += ["-filter_complex", graph, "-map", "[vout]"]
        else:
            if "keep_start" in selected:
                command += ["-t", f"{expected_duration:.3f}"]
            command += ["-vf", ",".join(filters)] if filters else []
            command += ["-map", "0:v:0"]
        command += ["-map", "0:a:0?"]
    elif operation not in ("remove_start", "keep_start"):
        raise ValueError("Unsupported edit operation")
    if operation != "extract_audio":
        command += ["-map", "0:v:0", "-map", "0:a:0?"] if operation not in ("remove_range", "merge") and not composite else []
        command += ["__VIDEO_ENCODER__"]
        if has_audio:
            command += ["-c:a", "aac", "-b:a", "192k"]
        command += ["-movflags", "+faststart", str(temporary)]
    try:
        _execute_encoded(command, cwd=versions if composite else None)
        if operation == "extract_audio":
            check = probe(temporary)
            if not check["has_audio"] or check["duration"] <= 0:
                raise RenderError("Extracted audio failed validation")
            qc = {"passed": True, "metadata": check, "audio_only": True}
        else:
            from tmi.video_qc import validate_video

            qc = validate_video(temporary, expected_duration_s=expected_duration,
                                expected_width=width, expected_height=height,
                                require_audio=has_audio)
        os.replace(temporary, output)
        qc["path"] = str(output)
        for item in qc.get("checks", []):
            if item.get("id") == "file_exists":
                item["detail"] = str(output)
        qc_file = versions / f"{payload['version']}.qc.json"
        write_json(qc_file, qc)
    finally:
        temporary.unlink(missing_ok=True)
        if not output.exists() and subtitle_copy is not None:
            subtitle_copy.unlink(missing_ok=True)
    entry = {"version": payload["version"], "operation": operation, "input": str(source),
             "output": str(output), "created_at": now(), "qc": qc, "qc_file": str(qc_file)}
    project["versions"].append(entry)
    if operation == "extract_audio":
        project["active_audio"] = str(output)
    elif project.get("active_video") and Path(project["active_video"]).resolve() == source:
        # Compare resolved paths: the stored path may be a Windows 8.3 short form
        # (e.g. TECH-G~1) while ``source`` was resolved to its long form.
        project["active_video"] = str(output)
    write_json(project_file, project)
    return {"status": "done", "project_id": project_id, "operation": operation,
            "output": str(output), "qc": qc, "qc_file": str(qc_file)}
