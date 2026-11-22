"""Editable, local timeline draft for approved episode media.

Edits stay separate from the approved production manifest until exported. This
prevents a canvas adjustment from silently changing an approved scene plan.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from tmi.util import now


@dataclass
class CanvasItem:
    item_id: str
    kind: str
    x: int
    y: int
    width: int
    height: int
    start_s: float
    end_s: float
    text: str = ""
    asset: str = ""

    def validate(self, frame_width: int, frame_height: int, duration: float) -> None:
        if self.kind not in {"text", "image", "shape"}:
            raise ValueError("Canvas item kind must be text, image or shape")
        if not self.item_id or min(self.x, self.y) < 0 or min(self.width, self.height) <= 0:
            raise ValueError("Canvas item geometry is invalid")
        if self.x + self.width > frame_width or self.y + self.height > frame_height:
            raise ValueError("Canvas item extends beyond frame")
        if not 0 <= self.start_s < self.end_s <= duration:
            raise ValueError("Canvas item timing is outside the timeline")
        if self.kind == "text" and not self.text.strip():
            raise ValueError("Text item is empty")
        if self.kind == "image" and not self.asset:
            raise ValueError("Image item needs an asset")


@dataclass
class TimelineClip:
    scene_id: str
    asset: str
    duration_s: float
    source_id: str
    licence_id: str
    asset_type: str
    crop: str = "fill"
    motion: str = "static"

    def validate(self, root: Path) -> None:
        target = (root / self.asset).resolve()
        if not target.is_relative_to(root.resolve()) or not target.is_file():
            raise ValueError("Timeline asset must exist inside the episode folder")
        if not self.scene_id or not self.source_id or not self.licence_id:
            raise ValueError("Timeline clip needs scene, source and licence IDs")
        if not 0.5 <= self.duration_s <= 30:
            raise ValueError("Timeline clip duration must be 0.5–30 seconds")
        if self.crop not in {"fill", "fit"} or self.motion not in {"static", "slow_zoom", "slow_pan"}:
            raise ValueError("Unknown crop or motion preset")


@dataclass
class TimelineProject:
    episode_id: str
    aspect: str
    clips: list[TimelineClip] = field(default_factory=list)
    overlays: list[CanvasItem] = field(default_factory=list)
    revision: int = 0

    @property
    def size(self) -> tuple[int, int]:
        if self.aspect == "16:9":
            return (1920, 1080)
        if self.aspect == "9:16":
            return (1080, 1920)
        raise ValueError("Timeline aspect must be 16:9 or 9:16")

    @property
    def duration_s(self) -> float:
        return sum(clip.duration_s for clip in self.clips)

    def validate(self, root: Path) -> None:
        width, height = self.size
        if not self.episode_id or not self.clips:
            raise ValueError("Timeline needs an episode and clips")
        if len({clip.scene_id for clip in self.clips}) != len(self.clips):
            raise ValueError("Scene IDs must be unique")
        for clip in self.clips:
            clip.validate(root)
        for item in self.overlays:
            item.validate(width, height, self.duration_s)

    def move_clip(self, scene_id: str, new_index: int) -> None:
        if not 0 <= new_index < len(self.clips):
            raise IndexError("Clip destination is outside the timeline")
        index = next((i for i, clip in enumerate(self.clips) if clip.scene_id == scene_id), None)
        if index is None:
            raise KeyError(scene_id)
        self.clips.insert(new_index, self.clips.pop(index))
        self.revision += 1

    def trim_clip(self, scene_id: str, duration_s: float) -> None:
        if not 0.5 <= duration_s <= 30:
            raise ValueError("Clip duration must be 0.5–30 seconds")
        clip = next((clip for clip in self.clips if clip.scene_id == scene_id), None)
        if clip is None:
            raise KeyError(scene_id)
        clip.duration_s = duration_s
        self.revision += 1

    def add_overlay(self, item: CanvasItem) -> None:
        if any(existing.item_id == item.item_id for existing in self.overlays):
            raise ValueError("Canvas item ID already exists")
        item.validate(*self.size, self.duration_s)
        self.overlays.append(item)
        self.revision += 1

    def save(self, path: Path, root: Path) -> None:
        self.validate(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".writing")
        temporary.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)

    @classmethod
    def load(cls, path: Path, root: Path) -> "TimelineProject":
        data = json.loads(path.read_text(encoding="utf-8"))
        project = cls(data["episode_id"], data["aspect"],
                      [TimelineClip(**item) for item in data["clips"]],
                      [CanvasItem(**item) for item in data.get("overlays", [])],
                      int(data.get("revision", 0)))
        project.validate(root)
        return project


def _staged_json(path: Path, value: dict) -> Path:
    """Write a replacement beside its target without touching approved inputs."""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=path.name + ".", suffix=".writing", delete=False) as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        return Path(handle.name)


def _restore_bytes(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=path.name + ".",
                                     suffix=".restore", delete=False) as handle:
        handle.write(data)
        temporary = Path(handle.name)
    os.replace(temporary, path)


def apply_timeline_draft(ctx, episode_id: str) -> dict:
    """Apply an explicitly saved visual timeline to reviewed render inputs.

    The editor currently renders ordered stills only. Overlays, motion, and crop
    presets are rejected until the renderer can execute them. Existing scene,
    asset, voice, and render grants are superseded after a successful change.
    """
    from tmi.pipeline import episode_paths

    root = episode_paths(ctx.settings.data_dir, episode_id)["root"]
    draft = root / "timeline_draft.json"
    if not draft.is_file():
        raise ValueError("Save a timeline draft before applying it")
    project = TimelineProject.load(draft, root)
    if project.episode_id != episode_id or project.aspect != "16:9":
        raise ValueError("Timeline episode ID or aspect does not match the documentary")
    if project.overlays or any(c.crop != "fill" or c.motion != "static" for c in project.clips):
        raise ValueError("Canvas overlays, crop and motion edits cannot yet be rendered")
    owner_path = root / "owner_input.json"
    manifest_path = root / "production_manifest.json"
    if not owner_path.is_file() or not manifest_path.is_file():
        raise ValueError("Reviewed scene input and production manifest are required")
    original_owner = owner_path.read_bytes()
    original_manifest = manifest_path.read_bytes()
    owner = json.loads(original_owner)
    manifest = json.loads(original_manifest)
    scenes = owner.get("scenes") or []
    shots = manifest.get("shots") or []
    scene_by_id = {str(row.get("scene_id")): row for row in scenes}
    shot_by_id = {str(row.get("scene_id")): row for row in shots}
    clip_ids = [clip.scene_id for clip in project.clips]
    if (len(scene_by_id) != len(scenes) or len(shot_by_id) != len(shots)
            or len(clip_ids) != len(scenes) or set(clip_ids) != set(scene_by_id) or set(clip_ids) != set(shot_by_id)):
        raise ValueError("Timeline must contain every reviewed scene and shot exactly once")
    original_total = sum(float(row["duration_s"]) for row in scenes)
    if not 600 <= project.duration_s <= 720 or abs(project.duration_s - original_total) > 0.1:
        raise ValueError("Timeline must preserve the approved 10–12 minute narration duration")
    for clip in project.clips:
        scene = scene_by_id[clip.scene_id]
        shot = shot_by_id[clip.scene_id]
        if not 4 <= clip.duration_s <= 8:
            raise ValueError(f"{clip.scene_id}: scene duration must be 4–8 seconds")
        if (Path(clip.asset) != Path(shot["image"]) or clip.source_id != shot["source_id"]
                or clip.licence_id != shot["licence_id"] or clip.asset_type != shot["asset_type"]
                or clip.asset_type != scene["visual_class"]):
            raise ValueError(f"{clip.scene_id}: timeline asset or attribution differs from reviewed inputs")
    updated_scenes = []
    updated_shots = []
    start = 0.0
    for clip in project.clips:
        scene = dict(scene_by_id[clip.scene_id])
        scene["start_s"] = round(start, 3)
        scene["duration_s"] = clip.duration_s
        updated_scenes.append(scene)
        shot = dict(shot_by_id[clip.scene_id])
        shot["duration_s"] = clip.duration_s
        updated_shots.append(shot)
        start += clip.duration_s
    owner["scenes"] = updated_scenes
    manifest["shots"] = updated_shots
    staged_owner = _staged_json(owner_path, owner)
    try:
        staged_manifest = _staged_json(manifest_path, manifest)
    except Exception:
        staged_owner.unlink(missing_ok=True)
        raise
    grants = [row for row in ctx.db.approvals(status="granted", episode_id=episode_id)
              if row["kind"] == "content" and row["stage"] in {"scenes", "assets", "voice", "render"}]
    try:
        os.replace(staged_owner, owner_path)
        os.replace(staged_manifest, manifest_path)
        for grant in grants:
            ctx.db.set_approval_status(grant["id"], "superseded")
    except Exception:
        _restore_bytes(owner_path, original_owner)
        _restore_bytes(manifest_path, original_manifest)
        for grant in grants:
            ctx.db.set_approval_status(grant["id"], "granted")
        raise
    finally:
        staged_owner.unlink(missing_ok=True)
        staged_manifest.unlink(missing_ok=True)
    report = {
        "episode_id": episode_id,
        "revision": project.revision,
        "applied_at": now(),
        "scene_count": len(project.clips),
        "duration_s": project.duration_s,
        "requires_reapproval": ["scenes", "assets", "voice", "render"],
        "rendered": False,
    }
    marker = _staged_json(root / "timeline_applied.json", report)
    os.replace(marker, root / "timeline_applied.json")
    return report
