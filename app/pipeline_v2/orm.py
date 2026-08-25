"""SQLAlchemy models for authoritative v2 staging, review, and outbox state."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utc_now() -> datetime:
    """Return a timezone-aware timestamp for SQL defaults."""

    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """Declarative base for every local staging table."""


class GraphSpaceRow(Base):
    """Isolate independently curated graphs inside shared physical stores."""

    __tablename__ = "v2_graph_spaces"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SourceDocumentRow(Base):
    """Track the logical source separately from immutable file versions."""

    __tablename__ = "v2_source_documents"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    source_path: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SourceVersionRow(Base):
    """Represent one checksum-addressed version of a source document."""

    __tablename__ = "v2_source_versions"
    __table_args__ = (UniqueConstraint("document_id", "checksum", name="uq_v2_source_version"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("v2_source_documents.id"), index=True)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    media_type: Mapped[str] = mapped_column(String(100), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SourceSegmentRow(Base):
    """Store a page or text segment and its scan-detection state."""

    __tablename__ = "v2_source_segments"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_version_id: Mapped[str] = mapped_column(ForeignKey("v2_source_versions.id"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    extraction_status: Mapped[str] = mapped_column(String(32), nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, default=0)
    char_end: Mapped[int] = mapped_column(Integer, default=0)


class ChunkRow(Base):
    """Persist deterministic chunks and bounded neighbouring context."""

    __tablename__ = "v2_chunks"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_version_id: Mapped[str] = mapped_column(ForeignKey("v2_source_versions.id"), index=True)
    segment_id: Mapped[str] = mapped_column(ForeignKey("v2_source_segments.id"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    section: Mapped[str] = mapped_column(String(300), default="Body")
    text: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    context_before: Mapped[str] = mapped_column(Text, default="")
    context_after: Mapped[str] = mapped_column(Text, default="")


class IngestionRunRow(Base):
    """Track resumable stage progress for one source and graph space."""

    __tablename__ = "v2_ingestion_runs"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    graph_id: Mapped[str] = mapped_column(ForeignKey("v2_graph_spaces.id"), index=True)
    source_path: Mapped[str] = mapped_column(Text, nullable=False)
    source_version_id: Mapped[str | None] = mapped_column(ForeignKey("v2_source_versions.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="QUEUED")
    current_stage: Mapped[str] = mapped_column(String(64), nullable=False, default="REGISTERED")
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    use_llm: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(200), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class StageAttemptRow(Base):
    """Keep the outcome of each retry instead of overwriting run history."""

    __tablename__ = "v2_stage_attempts"
    __table_args__ = (UniqueConstraint("run_id", "stage", "attempt", name="uq_v2_stage_attempt"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("v2_ingestion_runs.id"), index=True)
    stage: Mapped[str] = mapped_column(String(64), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LLMCallRow(Base):
    """Store provider accounting and outcomes per chunk and purpose."""

    __tablename__ = "v2_llm_calls"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("v2_ingestion_runs.id"), index=True)
    chunk_id: Mapped[str] = mapped_column(ForeignKey("v2_chunks.id"), index=True)
    purpose: Mapped[str] = mapped_column(String(40), nullable=False)
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    provider_response_id: Mapped[str | None] = mapped_column(String(300), nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actual_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    estimated_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class CanonicalEntityRow(Base):
    """Hold canonical identities independently of source mentions."""

    __tablename__ = "v2_canonical_entities"
    __table_args__ = (UniqueConstraint("graph_id", "normalised_name", "entity_type", name="uq_v2_entity_key"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    graph_id: Mapped[str] = mapped_column(ForeignKey("v2_graph_spaces.id"), index=True)
    canonical_name: Mapped[str] = mapped_column(String(500), nullable=False)
    normalised_name: Mapped[str] = mapped_column(String(500), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(100), nullable=False)
    aliases: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class EntityMentionCandidateRow(Base):
    """Preserve one extractor's immutable entity mention candidate."""

    __tablename__ = "v2_entity_candidates"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("v2_ingestion_runs.id"), index=True)
    chunk_id: Mapped[str] = mapped_column(ForeignKey("v2_chunks.id"), index=True)
    canonical_name: Mapped[str] = mapped_column(String(500), nullable=False)
    mention_text: Mapped[str] = mapped_column(String(500), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(100), nullable=False)
    aliases: Mapped[list] = mapped_column(JSON, default=list)
    resolution_candidates: Mapped[list] = mapped_column(JSON, default=list)
    evidence_text: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    extractor: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="RAW", index=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_entity_id: Mapped[str | None] = mapped_column(ForeignKey("v2_canonical_entities.id"), nullable=True)


class ClaimCandidateRow(Base):
    """Preserve a claim plus subjects, evidence, scope, and verification."""

    __tablename__ = "v2_claim_candidates"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("v2_ingestion_runs.id"), index=True)
    chunk_id: Mapped[str] = mapped_column(ForeignKey("v2_chunks.id"), index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    subject_candidate_ids: Mapped[list] = mapped_column(JSON, default=list)
    mentioned_candidate_ids: Mapped[list] = mapped_column(JSON, default=list)
    source_work_candidate_ids: Mapped[list] = mapped_column(JSON, default=list)
    evidence_text: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    extractor: Mapped[str] = mapped_column(String(100), nullable=False)
    world_scope: Mapped[str] = mapped_column(String(32), default="UNKNOWN")
    assertion_mode: Mapped[str] = mapped_column(String(32), default="AUTHOR_ASSERTION")
    verification: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="RAW", index=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class RelationCandidateRow(Base):
    """Preserve a proposed predicate before taxonomy mapping and publication."""

    __tablename__ = "v2_relation_candidates"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("v2_ingestion_runs.id"), index=True)
    chunk_id: Mapped[str] = mapped_column(ForeignKey("v2_chunks.id"), index=True)
    source_candidate_id: Mapped[str] = mapped_column(ForeignKey("v2_entity_candidates.id"), index=True)
    target_candidate_id: Mapped[str] = mapped_column(ForeignKey("v2_entity_candidates.id"), index=True)
    raw_relation: Mapped[str] = mapped_column(String(500), nullable=False)
    relation_type_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    taxonomy_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    evidence_text: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    extractor: Mapped[str] = mapped_column(String(100), nullable=False)
    verification: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="RAW", index=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class ReviewItemRow(Base):
    """Queue an ambiguous candidate without mutating the raw candidate itself."""

    __tablename__ = "v2_review_items"
    __table_args__ = (UniqueConstraint("candidate_type", "candidate_id", name="uq_v2_review_candidate"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("v2_ingestion_runs.id"), index=True)
    candidate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    candidate_id: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="OPEN", index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DecisionRow(Base):
    """Append an immutable human or automatic decision to the audit trail."""

    __tablename__ = "v2_decisions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("v2_ingestion_runs.id"), index=True)
    review_item_id: Mapped[str | None] = mapped_column(ForeignKey("v2_review_items.id"), nullable=True)
    candidate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    candidate_id: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    actor: Mapped[str] = mapped_column(String(200), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class OutboxEventRow(Base):
    """Make Neo4j publication retryable after the SQLite transaction commits."""

    __tablename__ = "v2_outbox_events"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("v2_ingestion_runs.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
