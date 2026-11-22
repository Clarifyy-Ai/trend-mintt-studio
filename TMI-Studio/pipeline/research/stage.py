"""Research artifact builder. It never searches or upgrades evidence by itself."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from pipeline.core.io import write_json, write_rows
from pipeline.core.models import ClaimRecord, EvidenceLabel, SourceRecord, StageState


@dataclass(frozen=True)
class ResearchBundle:
    topic: str
    sources: tuple[SourceRecord, ...]
    claims: tuple[ClaimRecord, ...]
    state: StageState
    approval_reasons: tuple[str, ...]
    counts: dict[str, int]


def build_research_bundle(
    output: Path,
    *,
    topic: str,
    sources: list[SourceRecord] | None = None,
    claims: list[ClaimRecord] | None = None,
    discovered_count: int | None = None,
) -> ResearchBundle:
    """Validate supplied evidence and write the five mandatory research artifacts.

    Empty input creates an explicitly unverified template. This function does not
    contact a provider and never converts discovered links into reviewed sources.
    """
    if not topic.strip():
        raise ValueError("topic is required")
    sources = sources or []
    claims = claims or []
    for source in sources:
        source.validate()
    source_ids = {item.source_id for item in sources}
    if len(source_ids) != len(sources):
        raise ValueError("duplicate source_id")
    for claim in claims:
        claim.validate(source_ids)
    claim_ids = {item.claim_id for item in claims}
    if len(claim_ids) != len(claims):
        raise ValueError("duplicate claim_id")

    counts = {
        "discovered": max(discovered_count if discovered_count is not None else len(sources), len(sources)),
        "retrieved": sum(item.retrieved for item in sources),
        "reviewed": sum(item.reviewed for item in sources),
        "verified": sum(item.verified for item in sources),
    }
    reasons: list[str] = []
    if counts["reviewed"] < 30:
        reasons.append(f"reviewed source target is 30–40; current count is {counts['reviewed']}")
    if not claims:
        reasons.append("no claims have been entered")
    unresolved = [item.claim_id for item in claims if not item.resolved]
    if unresolved:
        reasons.append(f"unresolved claims: {', '.join(unresolved)}")
    state = StageState.WAITING_FOR_APPROVAL if reasons else StageState.COMPLETED
    bundle = ResearchBundle(topic, tuple(sources), tuple(claims), state, tuple(reasons), counts)
    _write(output, bundle)
    return bundle


def _write(output: Path, bundle: ResearchBundle) -> None:
    output.mkdir(parents=True, exist_ok=True)
    source_rows = [asdict(item) for item in bundle.sources]
    claim_rows = [asdict(item) for item in bundle.claims]
    for row in claim_rows:
        row["label"] = row["label"].value
        row["source_ids"] = "|".join(row["source_ids"])
    write_rows(
        output / "source_register.csv",
        source_rows,
        ["source_id", "title", "organisation", "url", "accessed_at", "source_type", "passage", "limitations", "retrieved", "reviewed", "verified"],
    )
    write_rows(
        output / "evidence_ledger.csv",
        claim_rows,
        ["claim_id", "text", "label", "source_ids", "limitations", "resolved"],
    )
    labels = {label.value: 0 for label in EvidenceLabel}
    for claim in bundle.claims:
        labels[claim.label.value] += 1
    report = {
        "topic": bundle.topic,
        "state": bundle.state.value,
        "counts": bundle.counts,
        "evidence_labels": labels,
        "approval_reasons": bundle.approval_reasons,
        "network_used": False,
        "fabricated_sources": False,
    }
    write_json(output / "research_quality_report.json", report)
    (output / "research_quality_report.md").write_text(
        "# Research quality report\n\n"
        f"State: **{bundle.state.value}**\n\n"
        + "\n".join(f"- {name}: {count}" for name, count in bundle.counts.items())
        + "\n\n## Blocking reasons\n\n"
        + ("\n".join(f"- {reason}" for reason in bundle.approval_reasons) or "- None")
        + "\n",
        encoding="utf-8",
    )
    (output / "research.md").write_text(
        f"# {bundle.topic}\n\n"
        "This file contains only supplied, validated records. No search was run by this stage.\n\n"
        "## Claims\n\n"
        + ("\n".join(f"- [{c.label.value}] {c.text} ({', '.join(c.source_ids) or 'no source'})" for c in bundle.claims) or "- No claims entered.")
        + "\n",
        encoding="utf-8",
    )
    (output / "timeline.md").write_text(
        "# Timeline\n\nNo timeline entries are inferred. Add dated, source-linked entries during research.\n",
        encoding="utf-8",
    )
