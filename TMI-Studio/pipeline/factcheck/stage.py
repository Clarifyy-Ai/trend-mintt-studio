from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from pipeline.core.io import write_json
from pipeline.core.models import ClaimRecord, EvidenceLabel, SourceRecord, StageState


def run_fact_check(output: Path, *, claims: list[ClaimRecord], sources: list[SourceRecord]) -> dict:
    source_map = {item.source_id: item for item in sources}
    verified = {item.source_id for item in sources if item.verified}

    def canonical_url(source: SourceRecord) -> str:
        parts = urlsplit(source.url)
        return f"{parts.scheme.lower()}://{(parts.hostname or '').lower()}{parts.path.rstrip('/')}"

    def publisher(source: SourceRecord) -> str:
        return source.organisation.strip().casefold() or (urlsplit(source.url).hostname or "").lower()

    findings = []
    for claim in claims:
        problems = []
        if not claim.resolved:
            problems.append("claim is unresolved")
        if claim.label == EvidenceLabel.VERIFIED_FACT and not set(claim.source_ids).issubset(verified):
            problems.append("verified fact cites a source that is not independently verified")
        if claim.label == EvidenceLabel.VERIFIED_FACT:
            cited = [source_map[sid] for sid in set(claim.source_ids) if sid in source_map]
            if len({canonical_url(source) for source in cited}) < 3 or len({publisher(source) for source in cited}) < 3:
                problems.append("major verified claim has fewer than three independent source URLs and publishers")
            if any(not source.passage.strip() for source in cited):
                problems.append("verified source has no recorded evidence passage")
        findings.append({"claim_id": claim.claim_id, "label": claim.label.value, "passed": not problems, "problems": problems})
    blockers = [item for item in findings if not item["passed"]]
    if not findings:
        blockers.append({"claim_id": "NONE", "passed": False, "problems": ["no claims supplied"]})
    state = StageState.WAITING_FOR_APPROVAL if blockers else StageState.COMPLETED
    report = {"state": state.value, "paid_production_blocked": bool(blockers),
              "semantic_verification_performed": False,
              "note": "Structural source checks cannot establish that passages support a claim; owner evidence review remains required.",
              "findings": findings}
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "fact_check_report.json", report)
    (output / "fact_check_report.md").write_text(
        "# Independent fact-check\n\n"
        f"Paid production blocked: **{str(bool(blockers)).lower()}**\n\n"
        + ("\n".join(f"- {item['claim_id']}: {'PASS' if item['passed'] else '; '.join(item['problems'])}" for item in findings) or "- No claims supplied; research is incomplete.")
        + "\n",
        encoding="utf-8",
    )
    return report
