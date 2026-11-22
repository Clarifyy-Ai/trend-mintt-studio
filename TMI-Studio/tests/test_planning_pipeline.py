import csv
import json

import pytest

from pipeline.core.models import ClaimRecord, EvidenceLabel, SourceRecord, StageState
from pipeline.factcheck import run_fact_check
from pipeline.research import build_research_bundle
from pipeline.scenes import Scene, build_scene_plan
from pipeline.scripting import ScriptSection, build_script_artifacts


def source(source_id="S01", *, verified=True):
    return SourceRecord(source_id, "Archive record", "Archive", "https://example.test/record", "2026-11-20", "primary", retrieved=True, reviewed=True, verified=verified)


def claim(source_ids=("S01",), *, resolved=True, label=EvidenceLabel.HISTORICAL_ACCOUNT):
    return ClaimRecord("C01", "A documented historical account exists.", label, source_ids, resolved=resolved)


def test_empty_research_is_explicitly_blocked(tmp_path):
    bundle = build_research_bundle(tmp_path, topic="New topic")
    assert bundle.state == StageState.WAITING_FOR_APPROVAL
    assert bundle.counts == {"discovered": 0, "retrieved": 0, "reviewed": 0, "verified": 0}
    assert (tmp_path / "source_register.csv").is_file()
    quality = json.loads((tmp_path / "research_quality_report.json").read_text(encoding="utf-8"))
    assert quality["network_used"] is False
    assert quality["fabricated_sources"] is False


def test_research_never_upgrades_source_state(tmp_path):
    item = source(verified=False)
    bundle = build_research_bundle(tmp_path, topic="Topic", sources=[item], claims=[claim(resolved=False)])
    assert bundle.counts["verified"] == 0
    rows = list(csv.DictReader((tmp_path / "source_register.csv").open(encoding="utf-8-sig")))
    assert rows[0]["verified"] == "False"


def test_verified_fact_requires_source():
    with pytest.raises(ValueError, match="requires at least one source"):
        build_research_bundle(pytest.TempPathFactory, topic="x", claims=[claim((), label=EvidenceLabel.VERIFIED_FACT)])


def test_script_reports_structure_and_length(tmp_path):
    sections = [ScriptSection("cold_open", "ఇది చిన్న ముసాయిదా.", ("C01",))]
    report = build_script_artifacts(tmp_path, title="శీర్షిక", sections=sections, claims=[claim()])
    assert report["state"] == "WAITING_FOR_APPROVAL"
    assert report["timing_kind"] == "estimate_not_provider_alignment"
    assert (tmp_path / "script_telugu.txt").is_file()


def test_factcheck_blocks_unverified_major_claim(tmp_path):
    report = run_fact_check(tmp_path, claims=[claim(label=EvidenceLabel.VERIFIED_FACT)], sources=[source(verified=False)])
    assert report["paid_production_blocked"] is True


def test_factcheck_requires_independent_publishers_and_passages(tmp_path):
    sources = [SourceRecord(f"S{i}", "Record", "Same archive", f"https://archive.test/item/{i}",
                            "2026-11-20", "primary", "", retrieved=True, reviewed=True,
                            verified=True) for i in range(3)]
    finding = ClaimRecord("C", "A documented event occurred", EvidenceLabel.VERIFIED_FACT,
                          tuple(source.source_id for source in sources), resolved=True)
    report = run_fact_check(tmp_path, claims=[finding], sources=sources)
    assert report["paid_production_blocked"] is True
    assert report["semantic_verification_performed"] is False
    assert any("independent" in item for item in report["findings"][0]["problems"])
    assert any("passage" in item for item in report["findings"][0]["problems"])


def test_factcheck_clearance_remains_structural_not_semantic(tmp_path):
    sources = [SourceRecord(f"S{i}", "Record", f"Archive {i}", f"https://archive{i}.test/item",
                            "2026-11-20", "primary", "The account describes an event.",
                            retrieved=True, reviewed=True, verified=True) for i in range(3)]
    finding = ClaimRecord("C", "An event occurred", EvidenceLabel.VERIFIED_FACT,
                          tuple(source.source_id for source in sources), resolved=True)
    report = run_fact_check(tmp_path, claims=[finding], sources=sources)
    assert report["paid_production_blocked"] is False
    assert report["semantic_verification_performed"] is False


def scene(index, visual="MAP_OR_DIAGRAM"):
    return Scene(
        f"S{index:03d}", "chapter", index * 5.0, 5.0, "నేరేషన్", "explain", "Original diagram",
        "diagram prompt", "slow push", "static", "", "ambient", "", "cut", ("SRC",), (), "match palette", visual,
    )


def test_complete_scene_schema_and_target(tmp_path):
    scenes = [scene(i) for i in range(120)]
    report = build_scene_plan(tmp_path, scenes=scenes, known_source_ids={"SRC"}, known_licence_ids=set())
    assert report["state"] == "COMPLETED"
    assert len(report["scenes"][0]) == 18
    assert (tmp_path / "visual_asset_manifest.csv").is_file()


def test_ai_reconstruction_requires_label(tmp_path):
    with pytest.raises(ValueError, match="visibly labelled"):
        build_scene_plan(tmp_path, scenes=[scene(1, "AI_RECONSTRUCTION")], known_source_ids={"SRC"}, known_licence_ids=set())
