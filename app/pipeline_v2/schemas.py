"""Domain enums and API contracts for the versioned curation pipeline."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class RunStatus(StrEnum):
    """Lifecycle states for a resumable ingestion run."""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    NEEDS_OCR = "NEEDS_OCR"


class CandidateStatus(StrEnum):
    """Quality-gate states shared by all extracted candidates."""

    RAW = "RAW"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    QUARANTINED = "QUARANTINED"
    PUBLISHED = "PUBLISHED"


class VerificationStatus(StrEnum):
    """Possible outcomes from semantic evidence verification."""

    SUPPORTED = "SUPPORTED"
    UNSUPPORTED = "UNSUPPORTED"
    UNCERTAIN = "UNCERTAIN"


class WorldScope(StrEnum):
    """The world in which a statement is intended to hold."""

    REAL_WORLD = "REAL_WORLD"
    SIMULATION = "SIMULATION"
    HYPOTHETICAL = "HYPOTHETICAL"
    FICTIONAL = "FICTIONAL"
    UNKNOWN = "UNKNOWN"


class AssertionMode(StrEnum):
    """How a source presents a statement rather than where it came from."""

    AUTHOR_ASSERTION = "AUTHOR_ASSERTION"
    REPORTED_RESULT = "REPORTED_RESULT"
    QUOTED_SPEECH = "QUOTED_SPEECH"
    EXAMPLE = "EXAMPLE"
    INSTRUCTION = "INSTRUCTION"


class ReviewAction(StrEnum):
    """Auditable actions a reviewer can apply to a quarantined candidate."""

    APPROVE = "APPROVE"
    REJECT = "REJECT"
    LINK_ENTITY = "LINK_ENTITY"
    CREATE_ENTITY = "CREATE_ENTITY"
    MAP_RELATION = "MAP_RELATION"


class RunRead(BaseModel):
    """Public status projection for one ingestion run."""

    id: str
    graph_id: str
    source_path: str
    source_version_id: str | None = None
    status: RunStatus
    current_stage: str
    error: str | None = None
    created_at: datetime
    updated_at: datetime
    candidate_counts: dict[str, int] = Field(default_factory=dict)
    review_items: int = 0
    llm_cost_usd: float = 0.0
    pages_needing_ocr: int = 0


class ReviewItemRead(BaseModel):
    """A quarantined item with enough context for a human decision."""

    id: str
    run_id: str
    candidate_type: str
    candidate_id: str
    reason: str
    status: str
    payload: dict[str, Any]
    created_at: datetime


class ReviewDecisionRequest(BaseModel):
    """Command supplied by the CLI or API to resolve one review item."""

    review_item_id: str
    action: ReviewAction
    actor: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    target_entity_id: str | None = None
    relation_type_id: str | None = None
    taxonomy_version: str | None = None
    canonical_name: str | None = None
    entity_type: str | None = None


class ReviewDecisionRead(BaseModel):
    """Result of applying an immutable review decision."""

    decision_id: str
    review_item_id: str
    action: ReviewAction
    candidate_status: CandidateStatus


CandidateKind = Literal["entity", "claim", "relation"]
