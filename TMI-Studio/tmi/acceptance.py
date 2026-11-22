"""Twenty checks for the mocked Jagannath Temple package.

These checks are the ones this build runs. The owner's spec file was not on the
machine, so this list is taken from the task: a 10–12 minute 16:9 film, 5–6
vertical shorts, thumbnails, metadata, QC, a cost ledger, an approval gate, a
budget gate, private-only YouTube, and a chat path that does not wait on render.
"""

from __future__ import annotations

import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from tmi.config import load_settings
from tmi.db import Database
from tmi.errors import ApprovalRequired, BudgetExceeded, MissingCredential, PrivacyError
from tmi.gate import Gate
from tmi.http_client import HttpResponse
from tmi.jobs import JobRunner
from tmi.pipeline import episode_paths
from tmi.render import decode_one_frame, probe
from tmi.util import read_json, write_json, write_text
from tmi.youtube import start_resumable_upload


def evaluate(ctx, episode_id: str) -> list[dict]:
    paths = episode_paths(ctx.settings.data_dir, episode_id)
    record = read_json(paths["episode"]) or {}
    research = read_json(paths["research"]) or {}
    scenes_doc = read_json(paths["scenes"]) or {}
    scenes = scenes_doc.get("scenes") or []
    meta = read_json(paths["metadata"]) or {}
    stamps = read_json(paths["timestamps"]) or {}
    licences = read_json(paths["audio"] / "licences.json") or {}
    script = paths["script"].read_text(encoding="utf-8") if paths["script"].is_file() else ""
    checks = [
        _c01(record),
        _c02(research, paths["research"]),
        _c03(script),
        _c04(scenes, research),
        _c05(scenes),
        _c06(record, scenes_doc),
        _c07(paths, stamps),
        _c08(licences),
        _c09(paths),
        _c10(ctx, episode_id, paths),
        _c11(),
        _c12(),
        _c13(paths),
        _c14(paths),
        _c15(paths),
        _c16(meta),
        _c17(ctx, episode_id, paths),
        _c18(paths),
        _c19(),
        _c20(paths),
    ]
    return checks


def persist_qc(ctx, episode_id: str) -> dict:
    checks = evaluate(ctx, episode_id)
    paths = episode_paths(ctx.settings.data_dir, episode_id)
    passed = sum(1 for item in checks if item["passed"])
    report = {
        "episode_id": episode_id,
        "passed": passed,
        "total": len(checks),
        "publish_ready": False,
        "checks": checks,
    }
    write_json(paths["qc_json"], report)
    lines = [
        f"# QC {episode_id}",
        "",
        f"{passed}/{len(checks)} checks passed. publish_ready is false for a mock package.",
        "",
    ]
    for item in checks:
        mark = "PASS" if item["passed"] else "FAIL"
        lines.append(f"- {item['id']} {mark} — {item['name']}: {item['detail']}")
    write_text(paths["qc_md"], "\n".join(lines) + "\n")
    package = paths["package"]
    if package.is_dir():
        write_json(package / "qc_report.json", report)
        write_text(package / "qc_report.md", "\n".join(lines) + "\n")
    record = read_json(paths["episode"]) or {}
    record.setdefault("stages", {})["qc"] = {
        "status": "done" if passed == len(checks) else "failed",
        "detail": f"{passed}/{len(checks)}",
    }
    write_json(paths["episode"], record)
    return report


def _result(number: int, name: str, passed: bool, detail: str) -> dict:
    return {"id": f"C{number:02d}", "name": name, "passed": bool(passed), "detail": detail}


def _c01(record: dict) -> dict:
    topic = record.get("topic") or ""
    ok = "jagannath" in topic.lower()
    return _result(1, "Episode topic is Jagannath Temple", ok, topic or "missing episode")


def _c02(research: dict, path: Path) -> dict:
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    ok = (
        research.get("retrieved") is False
        and research.get("results") == []
        and "http://" not in text
        and "https://" not in text
    )
    return _result(2, "Mock research has no fabricated URLs", ok, research.get("note") or "missing")


def _c03(script: str) -> dict:
    telugu = any("\u0c00" <= ch <= "\u0c7f" for ch in script)
    return _result(3, "Script contains Telugu", telugu, f"{len(script)} characters")


def _c04(scenes: list, research: dict) -> dict:
    bad = []
    source_ids = set()
    for item in research.get("results") or []:
        if item.get("id"):
            source_ids.add(item["id"])
    for scene in scenes:
        for claim in scene.get("claims") or []:
            status = claim.get("status")
            ids = claim.get("source_ids") or []
            if status == "unverified":
                continue
            if status == "sourced" and ids and set(ids) <= source_ids:
                continue
            bad.append(claim.get("text", "")[:40])
    ok = bool(scenes) and not bad
    return _result(4, "Claims are unverified or tied to a stored source", ok, "ok" if ok else str(bad[:3]))


def _c05(scenes: list) -> dict:
    total = sum(float(scene.get("duration_s") or 0) for scene in scenes)
    ok = 600 <= total <= 720 and len(scenes) >= 8
    return _result(5, "Scene durations sum to 10–12 minutes", ok, f"{total:.1f}s across {len(scenes)} scenes")


def _c06(record: dict, scenes_doc: dict) -> dict:
    ok = record.get("width") == 1920 and record.get("height") == 1080 and scenes_doc.get("aspect") == "16:9"
    return _result(6, "Master format is 1920x1080 16:9", ok, f"{record.get('width')}x{record.get('height')}")


def _c07(paths: dict, stamps: dict) -> dict:
    if not paths["narration"].is_file() or not paths["long"].is_file():
        return _result(7, "Narration audio matches the film and has cues", False, "missing audio or video")
    audio = probe(paths["narration"])
    video = probe(paths["long"])
    delta = abs(audio["duration"] - video["duration"])
    ok = delta <= 1.5 and stamps.get("mock") is True and bool(stamps.get("cues"))
    return _result(7, "Narration audio matches the film and has cues", ok, f"delta {delta:.3f}s, cues {len(stamps.get('cues') or [])}")


def _c08(licences: dict) -> dict:
    text = (licences.get("music") or {}).get("licence") or ""
    ok = text == "none — local tone, not a music licence"
    return _result(8, "Music licence is not invented", ok, text or "missing")


def _c09(paths: dict) -> dict:
    path = paths["contact"]
    ok = path.is_file() and path.stat().st_size > 1000
    return _result(9, "Contact sheet exists", ok, path.name if ok else "missing")


def _c10(ctx, episode_id: str, paths: dict) -> dict:
    granted = ctx.gate.content_granted(episode_id, "visuals")
    blocked = False
    try:
        ctx.gate.require_content(episode_id + "-no-such", "visuals")
    except ApprovalRequired:
        blocked = True
    order_ok = False
    if granted and paths["long"].is_file():
        approved_at = datetime.fromisoformat(granted["created_at"])
        if approved_at.tzinfo is None:
            approved_at = approved_at.replace(tzinfo=timezone.utc)
        video_at = datetime.fromtimestamp(paths["long"].stat().st_mtime, timezone.utc)
        order_ok = approved_at <= video_at
    ok = bool(granted) and blocked and order_ok
    return _result(10, "Render requires a content approval, and this film has one", ok, "granted and unapproved probe blocked" if ok else "failed")


def _c11() -> dict:
    called = {"n": 0}

    def transport(*_args, **_kwargs):
        called["n"] += 1
        return HttpResponse(200, {}, b"{}")

    with tempfile.TemporaryDirectory() as tmp:
        settings = load_settings(Path(tmp), env_file=Path(tmp) / "none", use_process_env=False, environ={"TMI_PROVIDER_MODE": "live", "TMI_BUDGET_USD": "10"})
        db = Database(Path(tmp) / "studio.db")
        gate = Gate(settings, db)
        try:
            gate.run_paid(
                provider="openai",
                operation="chat",
                estimate_usd=0.1,
                approval_id="",
                episode_id="probe",
                call=lambda: transport(),
            )
            blocked = False
        except ApprovalRequired:
            blocked = True
        db.close()
    ok = blocked and called["n"] == 0
    return _result(11, "Paid call without approval does not touch the network", ok, f"calls {called['n']}")


def _c12() -> dict:
    called = {"n": 0}

    def transport(*_args, **_kwargs):
        called["n"] += 1
        return HttpResponse(200, {}, b"{}")

    with tempfile.TemporaryDirectory() as tmp:
        settings = load_settings(
            Path(tmp),
            env_file=Path(tmp) / "none",
            use_process_env=False,
            environ={"TMI_PROVIDER_MODE": "live", "TMI_BUDGET_USD": "1"},
        )
        db = Database(Path(tmp) / "studio.db")
        gate = Gate(settings, db)
        gate.db.add_ledger(
            episode_id="probe",
            provider="openai",
            operation="earlier",
            estimated_usd=0.9,
            actual_usd=0.9,
            mock=False,
            approval_id="",
            note="probe spend already on the ledger",
        )
        approval = gate.request_spend(provider="openai", operation="chat", amount_usd=0.5, episode_id="probe", note="probe")
        gate.grant(approval["id"])
        try:
            gate.run_paid(
                provider="openai",
                operation="chat",
                estimate_usd=0.5,
                approval_id=approval["id"],
                episode_id="probe",
                call=lambda: transport(),
            )
            blocked = False
        except BudgetExceeded:
            blocked = True
        db.close()
    ok = blocked and called["n"] == 0
    return _result(12, "Over-budget call does not touch the network", ok, f"calls {called['n']}")


def _c13(paths: dict) -> dict:
    path = paths["long"]
    if not path.is_file():
        return _result(13, "Long video is playable 1080p between 10 and 12 minutes", False, "missing")
    info = probe(path)
    decode_one_frame(path)
    ok = (
        info["width"] == 1920
        and info["height"] == 1080
        and info["has_audio"]
        and 600 <= info["duration"] <= 720
    )
    return _result(13, "Long video is playable 1080p between 10 and 12 minutes", ok, f"{info['width']}x{info['height']} {info['duration']:.1f}s audio={info['has_audio']}")


def _c14(paths: dict) -> dict:
    files = sorted(paths["shorts"].glob("*.mp4")) if paths["shorts"].is_dir() else []
    if not 5 <= len(files) <= 6:
        return _result(14, "Five or six vertical shorts", False, f"{len(files)} files")
    details = []
    ok = True
    for item in files:
        info = probe(item)
        decode_one_frame(item)
        good = info["width"] == 1080 and info["height"] == 1920 and info["has_audio"] and 15 <= info["duration"] <= 60
        ok = ok and good
        details.append(f"{item.name}:{info['duration']:.1f}s")
    return _result(14, "Five or six vertical shorts", ok, ", ".join(details))


def _c15(paths: dict) -> dict:
    files = sorted(paths["thumbs"].glob("*.png")) if paths["thumbs"].is_dir() else []
    ok_files = []
    for item in files:
        with Image.open(item) as img:
            if img.size == (1280, 720):
                ok_files.append(item.name)
    ok = len(ok_files) >= 2
    return _result(15, "Thumbnails are 1280x720", ok, ", ".join(ok_files) or "none")


def _c16(meta: dict) -> dict:
    description = meta.get("description") or ""
    ok = (
        meta.get("publish_ready") is False
        and meta.get("privacyStatus") == "private"
        and "not publish-ready" in description
        and "http://" not in description
        and "https://" not in description
        and "according to" not in description.lower()
        and bool(meta.get("title"))
        and bool(meta.get("tags"))
        and bool(meta.get("chapters"))
    )
    return _result(16, "Metadata stays private, unsourced, and not publish-ready", ok, meta.get("title") or "missing")


def _c17(ctx, episode_id: str, paths: dict) -> dict:
    rows = ctx.db.ledger(episode_id)
    total = sum(float(row["actual_usd"] or 0) for row in rows)
    operations = {row["operation"] for row in rows}
    needed = {"research", "voice", "visuals", "music", "render", "thumbnails"}
    text = paths["costs"].read_text(encoding="utf-8") if paths["costs"].is_file() else ""
    ok = (
        abs(total) < 1e-9
        and needed <= operations
        and all(row["mock"] for row in rows)
        and "sk-" not in text
    )
    return _result(17, "Mock ledger is zero and covers the stages", ok, f"{len(rows)} rows, ${total:.2f}")


def _c18(paths: dict) -> dict:
    bad = []
    for path in paths["root"].rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() in {".mp4", ".wav", ".png", ".ttf"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if "sk-" in text or "AIza" in text or "tvly-" in text:
            bad.append(path.name)
        if path.name == ".env":
            bad.append(".env")
    return _result(18, "Episode folder has no secrets", not bad, "clean" if not bad else ",".join(bad))


def _c19() -> dict:
    calls = {"n": 0}

    def transport(*_args, **_kwargs):
        calls["n"] += 1
        raise AssertionError("transport should not run")

    with tempfile.TemporaryDirectory() as tmp:
        settings = load_settings(
            Path(tmp),
            env_file=Path(tmp) / "none",
            use_process_env=False,
            environ={"TMI_PROVIDER_MODE": "live", "TMI_BUDGET_USD": "5"},
        )
        db = Database(Path(tmp) / "studio.db")
        gate = Gate(settings, db)
        video = Path(tmp) / "clip.mp4"
        video.write_bytes(b"not-a-real-mp4")
        public_blocked = False
        try:
            start_resumable_upload(
                settings,
                gate,
                transport,
                video_path=video,
                title="t",
                description="d",
                tags=["a"],
                privacy="public",
                approval_id="none",
                episode_id="probe",
            )
        except PrivacyError:
            public_blocked = True
        private_blocked = False
        approval = gate.request_spend(provider="youtube", operation="upload_session", amount_usd=0, episode_id="probe", note="probe")
        gate.grant(approval["id"])
        try:
            start_resumable_upload(
                settings,
                gate,
                transport,
                video_path=video,
                title="t",
                description="d",
                tags=["a"],
                privacy="private",
                approval_id=approval["id"],
                episode_id="probe",
            )
        except MissingCredential:
            private_blocked = True
        db.close()
    ok = public_blocked and private_blocked and calls["n"] == 0
    return _result(19, "YouTube upload is private-only and does not send without credentials", ok, f"calls {calls['n']}")


def _c20(paths: dict) -> dict:
    started = threading.Event()
    finished = threading.Event()

    def slow(_payload):
        started.set()
        time.sleep(0.8)
        finished.set()
        return {"ok": True}

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "studio.db")
        runner = JobRunner(db)
        runner.register("slow", slow)
        runner.register(
            "chat",
            lambda payload: {"reply": "queued-reply", "echo": payload.get("text", "")},
        )
        runner.start()
        slow_id = runner.enqueue("slow", {}, lane="production")
        if not started.wait(2):
            runner.stop()
            db.close()
            return _result(20, "Chat returns while a production job is still running", False, "slow job did not start")
        t0 = time.perf_counter()
        chat_id = runner.enqueue("chat", {"text": "hello"}, lane="interactive")
        chat_job = runner.wait(chat_id, timeout=2)
        elapsed = time.perf_counter() - t0
        still_running = not finished.is_set()
        runner.wait(slow_id, timeout=2)
        runner.stop()
        db.close()
    package = paths["package"]
    needed = [
        package / "LONG" / "long.mp4",
        package / "metadata.json",
        package / "script.md",
    ]
    shorts = list((package / "SHORTS").glob("*.mp4")) if (package / "SHORTS").is_dir() else []
    thumbs = list((package / "THUMBNAILS").glob("*.png")) if (package / "THUMBNAILS").is_dir() else []
    packaged = all(item.is_file() for item in needed) and len(shorts) >= 5 and len(thumbs) >= 2
    ok = chat_job.get("status") == "done" and elapsed < 0.6 and still_running and packaged
    return _result(
        20,
        "Chat lane returns during a production job, and the package is complete",
        ok,
        f"chat {elapsed:.3f}s running={still_running} shorts={len(shorts)} thumbs={len(thumbs)}",
    )
