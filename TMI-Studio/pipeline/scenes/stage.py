from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from pipeline.core.io import write_json, write_rows
from pipeline.core.models import StageState

VISUAL_CLASSES = {
    "AUTHENTIC_ARCHIVAL_PHOTO", "LICENSED_STOCK_MEDIA", "PUBLIC_DOMAIN_ASSET",
    "AI_RECONSTRUCTION", "MAP_OR_DIAGRAM", "USER_PROVIDED_ASSET", "ORIGINAL_GENERATED_IMAGE",
}


@dataclass(frozen=True)
class Scene:
    scene_id: str
    chapter: str
    start_s: float
    duration_s: float
    narration: str
    purpose: str
    visual_description: str
    image_prompt: str
    video_prompt: str
    camera: str
    on_screen_text: str
    music_cue: str
    sfx_cue: str
    transition: str
    source_refs: tuple[str, ...]
    licence_refs: tuple[str, ...]
    continuity: str
    visual_class: str

    def validate(self) -> None:
        if not self.scene_id or self.duration_s <= 0:
            raise ValueError("scene id and positive duration are required")
        if not 4 <= self.duration_s <= 8:
            raise ValueError(f"{self.scene_id}: scene duration must be 4–8 seconds")
        if self.visual_class not in VISUAL_CLASSES:
            raise ValueError(f"{self.scene_id}: unsupported visual classification")
        if self.visual_class == "AI_RECONSTRUCTION" and "reconstruction" not in (self.on_screen_text + self.visual_description).lower():
            raise ValueError(f"{self.scene_id}: AI reconstruction must be visibly labelled")


def build_scene_plan(output: Path, *, scenes: list[Scene], known_source_ids: set[str], known_licence_ids: set[str]) -> dict:
    ids = set()
    reasons = []
    for scene in scenes:
        scene.validate()
        if scene.scene_id in ids:
            raise ValueError(f"duplicate scene id: {scene.scene_id}")
        ids.add(scene.scene_id)
        missing_sources = set(scene.source_refs) - known_source_ids
        missing_licences = set(scene.licence_refs) - known_licence_ids
        if missing_sources:
            reasons.append(f"{scene.scene_id}: unknown sources {sorted(missing_sources)}")
        if scene.visual_class not in {"AI_RECONSTRUCTION", "MAP_OR_DIAGRAM", "ORIGINAL_GENERATED_IMAGE"} and missing_licences:
            reasons.append(f"{scene.scene_id}: unknown licences {sorted(missing_licences)}")
    if not 120 <= len(scenes) <= 150:
        reasons.append(f"scene target is 120–150; current count is {len(scenes)}")
    state = StageState.WAITING_FOR_APPROVAL if reasons else StageState.COMPLETED
    output.mkdir(parents=True, exist_ok=True)
    rows = [asdict(item) for item in scenes]
    for row in rows:
        row["source_refs"] = list(row["source_refs"])
        row["licence_refs"] = list(row["licence_refs"])
    payload = {"state": state.value, "approval_reasons": reasons, "scene_count": len(scenes), "scenes": rows}
    write_json(output / "scenes.json", payload)
    (output / "scene_plan.md").write_text(
        "# Scene plan\n\n" + ("\n".join(f"- {s.scene_id} · {s.chapter} · {s.duration_s}s · {s.visual_class}" for s in scenes) or "- No scenes planned.") + "\n",
        encoding="utf-8",
    )
    manifest = []
    for scene in scenes:
        manifest.append({
            "scene_id": scene.scene_id,
            "visual_class": scene.visual_class,
            "source_refs": "|".join(scene.source_refs),
            "licence_refs": "|".join(scene.licence_refs),
            "status": "PLANNED",
            "local_path": "",
            "watermark_check": "PENDING",
            "human_review": "REQUIRED",
        })
    write_rows(output / "visual_asset_manifest.csv", manifest, ["scene_id", "visual_class", "source_refs", "licence_refs", "status", "local_path", "watermark_check", "human_review"])
    return payload
