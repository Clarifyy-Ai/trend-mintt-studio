"""Build a local production manifest from reviewed sources and imported media.

This module records operator decisions. It does not certify licences, source
accuracy, watermarks, narration quality, or subtitle alignment.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import wave
from pathlib import Path

from PIL import Image

from tmi.media import SubtitleCue
from tmi.util import read_json, write_json


class ManifestBuilder:
    def __init__(self, episode_root: Path):
        self.root = Path(episode_root).resolve()
        supplied = read_json(self.root / "owner_input.json", default={}) or {}
        self.scenes = supplied.get("scenes") or []
        if not self.scenes:
            raise ValueError("Add a reviewed scene plan to owner_input.json before importing media")
        ids = [str(row.get("scene_id") or "") for row in self.scenes]
        if not all(ids) or len(ids) != len(set(ids)):
            raise ValueError("Scene IDs must be present and unique")
        self.scene_by_id = dict(zip(ids, self.scenes))
        self.source_ids = {row["source_id"] for row in supplied.get("sources", []) if row.get("source_id")}
        self.licence_ids = set(supplied.get("licence_ids", []))
        self.path = self.root / "production_manifest.json"
        plan = read_json(self.root / "production_plan.json", default={}) or {}
        self.shorts_target = plan.get("shorts_target")
        if self.shorts_target is not None and (not isinstance(self.shorts_target, int)
                                               or isinstance(self.shorts_target, bool)
                                               or not 0 <= self.shorts_target <= 12):
            raise ValueError("Production plan Shorts target must be a whole number from 0 to 12")
        self.manifest = read_json(self.path, default={}) or {}
        self.manifest.setdefault("title", supplied.get("title") or "")
        self.manifest.setdefault("shots", [])
        self.manifest.setdefault("narration", {})
        self.manifest.setdefault("subtitle_cues", [])
        self.manifest.setdefault("shorts", [])

    def _save(self) -> dict:
        order = {scene["scene_id"]: index for index, scene in enumerate(self.scenes)}
        self.manifest["shots"].sort(key=lambda row: order[row["scene_id"]])
        write_json(self.path, self.manifest)
        return self.status()

    def _provenance(self, source_id: str, licence_id: str, licence: str, *, scene: dict | None = None) -> None:
        if source_id not in self.source_ids:
            raise ValueError(f"Unknown reviewed source ID: {source_id}")
        if licence_id not in self.licence_ids or not licence.strip():
            raise ValueError("A reviewed licence ID and licence text are required")
        if scene is not None:
            if scene.get("source_refs") and source_id not in scene["source_refs"]:
                raise ValueError("Source ID is not referenced by this scene")
            if scene.get("licence_refs") and licence_id not in scene["licence_refs"]:
                raise ValueError("Licence ID is not referenced by this scene")

    def _import(self, source: Path, *, kind: str, image: bool) -> str:
        source = Path(source).expanduser().resolve()
        if not source.is_file():
            raise ValueError(f"Media file does not exist: {source}")
        if image:
            try:
                with Image.open(source) as opened:
                    opened.verify()
            except Exception as exc:
                raise ValueError("Image file could not be decoded") from exc
        else:
            if source.suffix.lower() not in {".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg"}:
                raise ValueError("Narration must be a WAV, MP3, M4A, FLAC, AAC, or OGG audio file")
            if source.suffix.lower() == ".wav":
                try:
                    with wave.open(os.fspath(source), "rb") as opened:
                        if opened.getnframes() <= 0 or opened.getframerate() <= 0:
                            raise ValueError("Narration audio is empty")
                except (wave.Error, EOFError) as exc:
                    raise ValueError("Narration WAV could not be decoded") from exc
            else:
                if not shutil.which("ffprobe"):
                    raise ValueError("FFprobe is required to validate compressed narration")
                result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                         "-of", "json", os.fspath(source)], capture_output=True,
                                        text=True, timeout=30, check=False)
                try:
                    duration = float(json.loads(result.stdout)["format"]["duration"])
                except (ValueError, KeyError, TypeError) as exc:
                    raise ValueError("Narration audio could not be decoded") from exc
                if result.returncode or duration <= 0:
                    raise ValueError("Narration audio could not be decoded")
        digest_state = hashlib.sha256()
        with source.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest_state.update(chunk)
        digest = digest_state.hexdigest()[:12]
        safe_kind = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in kind)
        relative = Path("assets") / "imported" / f"{safe_kind}-{digest}{source.suffix.lower()}"
        target = self.root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if source != target and not target.is_file():
            temp = target.with_name(target.name + ".importing")
            shutil.copy2(source, temp)
            os.replace(temp, target)
        return relative.as_posix()

    def set_title(self, title: str) -> dict:
        if not title.strip():
            raise ValueError("A documentary title is required")
        self.manifest["title"] = title.strip()
        return self._save()

    def set_shot(self, scene_id: str, image_path: Path, source_id: str, licence_id: str, licence: str) -> dict:
        scene = self.scene_by_id.get(scene_id)
        if scene is None:
            raise ValueError(f"Unknown scene ID: {scene_id}")
        self._provenance(source_id, licence_id, licence, scene=scene)
        image = self._import(image_path, kind=f"scene-{scene_id}", image=True)
        row = {"scene_id": scene_id, "image": image, "source_id": source_id,
               "licence_id": licence_id, "licence": licence.strip(), "asset_type": scene["visual_class"]}
        self.manifest["shots"] = [item for item in self.manifest["shots"] if item["scene_id"] != scene_id] + [row]
        return self._save()

    def set_narration(self, audio_path: Path, source: str, licence: str,
                      *, pre_mastered: bool | None = None) -> dict:
        if not source.strip() or not licence.strip():
            raise ValueError("Narration source and usage rights are required")
        if pre_mastered is None:
            status = read_json(self.root / "drafts" / "voice" / "draft_status.json", default={}) or {}
            pre_mastered = (Path(audio_path).resolve() == (self.root / "drafts" / "voice" / "narration.wav")
                            and status.get("playback_speed") == 1.05)
        file = self._import(audio_path, kind="main-narration", image=False)
        self.manifest["narration"] = {"file": file, "source": source.strip(), "licence": licence.strip(),
                                      "pre_mastered": bool(pre_mastered)}
        return self._save()

    @staticmethod
    def _cues(cues: list[dict], duration_s: float) -> list[dict]:
        if not cues:
            raise ValueError("Timed subtitle cues are required")
        output = []
        previous_end = 0.0
        for row in cues:
            cue = SubtitleCue(**row)
            cue.validate()
            if cue.start_s < previous_end - 0.01 or cue.end_s > duration_s + 0.1:
                raise ValueError("Subtitle cues overlap or exceed the planned duration")
            output.append({"start_s": cue.start_s, "end_s": cue.end_s, "text": cue.text})
            previous_end = cue.end_s
        return output

    def set_subtitles(self, cues: list[dict], *, provider_alignment_confirmed: bool) -> dict:
        if not provider_alignment_confirmed:
            raise ValueError("Confirm these timestamps came from provider alignment before importing")
        duration = sum(float(scene["duration_s"]) for scene in self.scenes)
        self.manifest["subtitle_cues"] = self._cues(cues, duration)
        self.manifest["timing_kind"] = "provider_alignment"
        return self._save()

    def add_short(self, *, title: str, start_s: float, duration_s: float, context_checked: bool) -> int:
        total = sum(float(scene["duration_s"]) for scene in self.scenes)
        if not title.strip() or not context_checked or not 30 <= duration_s <= 60 or start_s < 0 or start_s + duration_s > total + 0.1:
            raise ValueError("Short needs a title, checked context, and 30–60 seconds inside the film")
        self.manifest["shorts"].append({"title": title.strip(), "start_s": start_s,
                                        "duration_s": duration_s, "context_checked": True,
                                        "shots": [], "narration": {}, "subtitle_cues": []})
        self._save()
        return len(self.manifest["shorts"]) - 1

    def add_short_shot(self, short_index: int, image_path: Path, *, duration_s: float,
                       source_id: str, licence_id: str, licence: str, asset_type: str) -> dict:
        from pipeline.scenes.stage import VISUAL_CLASSES

        beat = self.manifest["shorts"][short_index]
        self._provenance(source_id, licence_id, licence)
        if asset_type not in VISUAL_CLASSES or not 0.5 <= duration_s <= 30:
            raise ValueError("Short shot needs a supported visual class and 0.5–30 second duration")
        file = self._import(image_path, kind=f"short-{short_index+1}-{len(beat['shots'])+1}", image=True)
        beat["shots"].append({"image": file, "duration_s": duration_s, "source_id": source_id,
                              "licence_id": licence_id, "licence": licence.strip(), "asset_type": asset_type})
        return self._save()

    def set_short_narration(self, short_index: int, audio_path: Path, source: str, licence: str,
                            *, pre_mastered: bool = False) -> dict:
        if not source.strip() or not licence.strip():
            raise ValueError("Short narration source and usage rights are required")
        file = self._import(audio_path, kind=f"short-{short_index+1}-narration", image=False)
        self.manifest["shorts"][short_index]["narration"] = {"file": file, "source": source.strip(),
                                                              "licence": licence.strip(),
                                                              "pre_mastered": bool(pre_mastered)}
        return self._save()

    def set_short_subtitles(self, short_index: int, cues: list[dict], *, provider_alignment_confirmed: bool) -> dict:
        if not provider_alignment_confirmed:
            raise ValueError("Confirm provider-aligned Short timestamps before importing")
        beat = self.manifest["shorts"][short_index]
        beat["subtitle_cues"] = self._cues(cues, float(beat["duration_s"]))
        return self._save()

    def status(self) -> dict:
        def available(value: str) -> bool:
            if not value:
                return False
            path = (self.root / value).resolve()
            return path.is_relative_to(self.root) and path.is_file()

        present = {row.get("scene_id") for row in self.manifest["shots"]
                   if row.get("scene_id") in self.scene_by_id and available(row.get("image", ""))
                   and row.get("source_id") in self.source_ids and row.get("licence_id") in self.licence_ids
                   and row.get("licence")}
        missing = [scene["scene_id"] for scene in self.scenes if scene["scene_id"] not in present]
        shorts = self.manifest["shorts"]
        missing_short_parts = []
        for index, beat in enumerate(shorts, 1):
            narration = beat.get("narration") or {}
            shots = beat.get("shots") or []
            shots_valid = bool(shots) and all(available(row.get("image", "")) and row.get("source_id") in self.source_ids
                                              and row.get("licence_id") in self.licence_ids and row.get("licence") for row in shots)
            duration_valid = abs(sum(float(row.get("duration_s") or 0) for row in shots) - float(beat.get("duration_s") or 0)) <= 0.1
            if not (shots_valid and duration_valid and available(narration.get("file", ""))
                    and narration.get("source") and narration.get("licence") and beat.get("subtitle_cues")
                    and beat.get("context_checked") and beat.get("title")):
                missing_short_parts.append(index)
        main_narration = self.manifest["narration"]
        narration_ready = (available(main_narration.get("file", "")) and bool(main_narration.get("source"))
                           and bool(main_narration.get("licence")))
        short_count_ok = ((5 <= len(shorts) <= 6) if self.shorts_target is None
                          else len(shorts) == self.shorts_target)
        ready = (not missing and narration_ready and bool(self.manifest["subtitle_cues"])
                 and self.manifest.get("timing_kind") == "provider_alignment"
                 and short_count_ok and not missing_short_parts and bool(self.manifest["title"]))
        return {"manifest": str(self.path), "scene_count": len(self.scenes), "mapped_scenes": len(present),
                "missing_scenes": missing, "narration_ready": narration_ready,
                "short_count": len(shorts), "required_short_count": self.shorts_target,
                "incomplete_shorts": missing_short_parts,
                "ready_for_review": ready}
