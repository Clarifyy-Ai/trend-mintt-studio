"""Shared schemas. Values deliberately match the owner's specification."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class EvidenceLabel(StrEnum):
    VERIFIED_FACT = "VERIFIED FACT"
    HISTORICAL_ACCOUNT = "HISTORICAL ACCOUNT"
    SCIENTIFIC_THEORY = "SCIENTIFIC THEORY"
    LEGEND = "LEGEND"
    UNCONFIRMED_CLAIM = "UNCONFIRMED CLAIM"
    STILL_UNKNOWN = "STILL UNKNOWN"


class StageState(StrEnum):
    NOT_STARTED = "NOT_STARTED"
    RUNNING = "RUNNING"
    WAITING_FOR_APPROVAL = "WAITING_FOR_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    COMPLETED = "COMPLETED"
    SKIPPED = "SKIPPED"


@dataclass(frozen=True)
class SourceRecord:
    source_id: str
    title: str
    organisation: str
    url: str
    accessed_at: str
    source_type: str
    passage: str = ""
    limitations: str = ""
    retrieved: bool = False
    reviewed: bool = False
    verified: bool = False

    def validate(self) -> None:
        if not self.source_id.strip() or not self.title.strip():
            raise ValueError("source_id and title are required")
        if not self.url.startswith(("https://", "http://")):
            raise ValueError("source URL must be absolute HTTP(S)")
        if self.verified and not (self.retrieved and self.reviewed):
            raise ValueError("verified sources must first be retrieved and reviewed")


@dataclass(frozen=True)
class ClaimRecord:
    claim_id: str
    text: str
    label: EvidenceLabel
    source_ids: tuple[str, ...] = field(default_factory=tuple)
    limitations: str = ""
    resolved: bool = False

    def validate(self, valid_source_ids: set[str]) -> None:
        if not self.claim_id.strip() or not self.text.strip():
            raise ValueError("claim_id and claim text are required")
        missing = set(self.source_ids) - valid_source_ids
        if missing:
            raise ValueError(f"unknown source ids: {sorted(missing)}")
        if self.label == EvidenceLabel.VERIFIED_FACT and len(self.source_ids) < 1:
            raise ValueError("VERIFIED FACT requires at least one source")


@dataclass(frozen=True)
class ApprovalCheckpoint:
    number: int
    stage: str
    state: StageState
    blocking_reasons: tuple[str, ...] = field(default_factory=tuple)
