"""Structured Telugu script artifacts; language generation belongs to an adapter."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path

from pipeline.core.io import write_json
from pipeline.core.models import ClaimRecord, StageState

STRUCTURE = ("cold_open", "title_card", "background", "timeline", "evidence", "theories", "confirmed_unknown", "climax", "conclusion", "cta")


@dataclass(frozen=True)
class ScriptSection:
    name: str
    telugu_text: str
    claim_ids: tuple[str, ...]
    direction: str = ""


def build_script_artifacts(output: Path, *, title: str, sections: list[ScriptSection], claims: list[ClaimRecord], words_per_minute: int = 115) -> dict:
    claim_map = {item.claim_id: item for item in claims}
    unknown = sorted({cid for section in sections for cid in section.claim_ids if cid not in claim_map})
    if unknown:
        raise ValueError(f"script references unknown claims: {unknown}")
    names = [item.name for item in sections]
    missing = [name for name in STRUCTURE if name not in names]
    plain = "\n\n".join(item.telugu_text.strip() for item in sections if item.telugu_text.strip())
    word_count = len(re.findall(r"\S+", plain))
    duration = round(word_count / max(words_per_minute, 1) * 60, 2)
    reasons = []
    if missing:
        reasons.append(f"missing required sections: {', '.join(missing)}")
    if word_count < 1200 or word_count > 1400:
        reasons.append(f"script target is 1200–1400 words; current count is {word_count}")
    if any(not item.claim_ids and item.name not in ("title_card", "cta") for item in sections):
        reasons.append("one or more factual sections have no claim references")
    state = StageState.WAITING_FOR_APPROVAL if reasons else StageState.COMPLETED
    output.mkdir(parents=True, exist_ok=True)
    markdown = [f"# {title}", "", "> Standard spoken Telugu; evidence references are machine-readable below.", ""]
    for item in sections:
        markdown.extend([f"## {item.name}", "", item.telugu_text, "", f"Claims: {', '.join(item.claim_ids) or 'none'}", ""])
    (output / "script.md").write_text("\n".join(markdown), encoding="utf-8")
    (output / "script_telugu.txt").write_text(plain + "\n", encoding="utf-8")
    (output / "pronunciation_guide.md").write_text("# Pronunciation guide\n\nAdd names, places, dates, and English technical terms before voice approval.\n", encoding="utf-8")
    report = {
        "title": title,
        "word_count": word_count,
        "words_per_minute": words_per_minute,
        "estimated_duration_s": duration,
        "state": state.value,
        "approval_reasons": reasons,
        "sections": [asdict(item) for item in sections],
        "timing_kind": "estimate_not_provider_alignment",
    }
    write_json(output / "script_timing.json", report)
    return report
