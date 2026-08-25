"""Repository operations for run state, review queues, leases, and accounting."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import func, select

from app.pipeline_v2.db import PipelineDatabase
from app.pipeline_v2.ids import config_fingerprint, normalise_key, stable_id
from app.pipeline_v2.orm import (
    CanonicalEntityRow,
    ClaimCandidateRow,
    DecisionRow,
    EntityMentionCandidateRow,
    GraphSpaceRow,
    IngestionRunRow,
    LLMCallRow,
    RelationCandidateRow,
    ReviewItemRow,
    StageAttemptRow,
    SourceSegmentRow,
    utc_now,
)
from app.pipeline_v2.schemas import (
    CandidateStatus,
    ReviewAction,
    ReviewDecisionRead,
    ReviewDecisionRequest,
    ReviewItemRead,
    RunRead,
    RunStatus,
)


_CANDIDATE_MODELS = {
    "entity": EntityMentionCandidateRow,
    "claim": ClaimCandidateRow,
    "relation": RelationCandidateRow,
}


class PipelineRepository:
    """Expose cohesive staging operations without leaking sessions to transports."""

    def __init__(self, database: PipelineDatabase) -> None:
        """Bind repository operations to one configured staging database."""

        self.database = database

    def create_run(self, source_path: Path, graph_name: str, use_llm: bool, config: dict) -> RunRead:
        """Register a queued run in a stable graph space."""

        graph_id = stable_id("graph", graph_name.casefold().strip())
        run_id = f"run-{uuid4().hex}"
        with self.database.session() as session:
            graph = session.get(GraphSpaceRow, graph_id)
            if graph is None:
                session.add(GraphSpaceRow(id=graph_id, name=graph_name.strip()))
            session.add(
                IngestionRunRow(
                    id=run_id,
                    graph_id=graph_id,
                    source_path=str(source_path.resolve()),
                    use_llm=use_llm,
                    config_hash=config_fingerprint(config),
                )
            )
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> RunRead:
        """Return run state plus candidate, review, and cost totals."""

        with self.database.session() as session:
            run = session.get(IngestionRunRow, run_id)
            if run is None:
                raise KeyError(f"Unknown ingestion run: {run_id}")
            counts = {
                name: session.scalar(select(func.count()).select_from(model).where(model.run_id == run_id)) or 0
                for name, model in _CANDIDATE_MODELS.items()
            }
            reviews = (
                session.scalar(
                    select(func.count())
                    .select_from(ReviewItemRow)
                    .where(ReviewItemRow.run_id == run_id, ReviewItemRow.status == "OPEN")
                )
                or 0
            )
            cost = (
                session.scalar(
                    select(func.coalesce(func.sum(LLMCallRow.actual_cost_usd), 0.0)).where(LLMCallRow.run_id == run_id)
                )
                or 0.0
            )
            ocr_pages = 0
            if run.source_version_id:
                ocr_pages = (
                    session.scalar(
                        select(func.count())
                        .select_from(SourceSegmentRow)
                        .where(
                            SourceSegmentRow.source_version_id == run.source_version_id,
                            SourceSegmentRow.extraction_status == "NEEDS_OCR",
                        )
                    )
                    or 0
                )
            return RunRead(
                id=run.id,
                graph_id=run.graph_id,
                source_path=run.source_path,
                source_version_id=run.source_version_id,
                status=RunStatus(run.status),
                current_stage=run.current_stage,
                error=run.error,
                created_at=run.created_at,
                updated_at=run.updated_at,
                candidate_counts=counts,
                review_items=reviews,
                llm_cost_usd=float(cost),
                pages_needing_ocr=ocr_pages,
            )

    def set_run_state(self, run_id: str, status: RunStatus, stage: str, error: str | None = None) -> None:
        """Advance or fail a run with one atomic update."""

        with self.database.session() as session:
            run = session.get(IngestionRunRow, run_id)
            if run is None:
                raise KeyError(run_id)
            run.status = status.value
            run.current_stage = stage
            run.error = error
            run.updated_at = utc_now()

    def stage_succeeded(self, run_id: str, stage: str) -> bool:
        """Return whether a stage already completed, enabling crash-safe resume."""

        with self.database.session() as session:
            return bool(
                session.scalar(
                    select(func.count())
                    .select_from(StageAttemptRow)
                    .where(
                        StageAttemptRow.run_id == run_id,
                        StageAttemptRow.stage == stage,
                        StageAttemptRow.status == "SUCCEEDED",
                    )
                )
            )

    def start_attempt(self, run_id: str, stage: str) -> str:
        """Append the next numbered attempt for a stage."""

        with self.database.session() as session:
            previous = (
                session.scalar(
                    select(func.max(StageAttemptRow.attempt)).where(
                        StageAttemptRow.run_id == run_id, StageAttemptRow.stage == stage
                    )
                )
                or 0
            )
            attempt_id = stable_id("attempt", run_id, stage, previous + 1)
            session.add(
                StageAttemptRow(
                    id=attempt_id,
                    run_id=run_id,
                    stage=stage,
                    attempt=previous + 1,
                    status="RUNNING",
                )
            )
            return attempt_id

    def finish_attempt(self, attempt_id: str, succeeded: bool, error: str | None = None) -> None:
        """Close one stage attempt while retaining its diagnostic error."""

        with self.database.session() as session:
            attempt = session.get(StageAttemptRow, attempt_id)
            if attempt is None:
                raise KeyError(attempt_id)
            attempt.status = "SUCCEEDED" if succeeded else "FAILED"
            attempt.error = error
            attempt.finished_at = utc_now()

    def acquire_next_run(self, worker_id: str, lease_seconds: int = 300) -> str | None:
        """Lease the oldest runnable job for one local worker."""

        now = datetime.now(timezone.utc)
        with self.database.session() as session:
            run = session.scalars(
                select(IngestionRunRow)
                .where(
                    IngestionRunRow.status.in_([RunStatus.QUEUED.value, RunStatus.FAILED.value]),
                    (IngestionRunRow.lease_expires_at.is_(None)) | (IngestionRunRow.lease_expires_at < now),
                )
                .order_by(IngestionRunRow.created_at)
                .limit(1)
            ).first()
            if run is None:
                return None
            run.lease_owner = worker_id
            run.lease_expires_at = now + timedelta(seconds=lease_seconds)
            run.status = RunStatus.RUNNING.value
            return run.id

    def release_lease(self, run_id: str) -> None:
        """Clear worker ownership after processing completes or fails."""

        with self.database.session() as session:
            run = session.get(IngestionRunRow, run_id)
            if run:
                run.lease_owner = None
                run.lease_expires_at = None

    def list_reviews(self, run_id: str | None = None, status: str = "OPEN", limit: int = 100) -> list[ReviewItemRead]:
        """List review items with optional run filtering."""

        with self.database.session() as session:
            statement = select(ReviewItemRow).where(ReviewItemRow.status == status).order_by(ReviewItemRow.created_at)
            if run_id:
                statement = statement.where(ReviewItemRow.run_id == run_id)
            rows = session.scalars(statement.limit(limit)).all()
            return [
                ReviewItemRead(
                    id=row.id,
                    run_id=row.run_id,
                    candidate_type=row.candidate_type,
                    candidate_id=row.candidate_id,
                    reason=row.reason,
                    status=row.status,
                    payload=row.payload,
                    created_at=row.created_at,
                )
                for row in rows
            ]

    def get_review(self, review_item_id: str) -> ReviewItemRead:
        """Return one review item regardless of resolution state."""

        with self.database.session() as session:
            row = session.get(ReviewItemRow, review_item_id)
            if row is None:
                raise KeyError(review_item_id)
            return ReviewItemRead(
                id=row.id,
                run_id=row.run_id,
                candidate_type=row.candidate_type,
                candidate_id=row.candidate_id,
                reason=row.reason,
                status=row.status,
                payload=row.payload,
                created_at=row.created_at,
            )

    def apply_review_decision(self, command: ReviewDecisionRequest) -> ReviewDecisionRead:
        """Resolve one review item and append an immutable audit decision."""

        with self.database.session() as session:
            review = session.get(ReviewItemRow, command.review_item_id)
            if review is None:
                raise KeyError(command.review_item_id)
            if review.status != "OPEN":
                raise ValueError("Review item has already been resolved.")
            model = _CANDIDATE_MODELS[review.candidate_type]
            candidate = session.get(model, review.candidate_id)
            if candidate is None:
                raise KeyError(review.candidate_id)

            payload = command.model_dump(mode="json", exclude={"review_item_id", "action", "actor", "reason"})
            if command.action == ReviewAction.REJECT:
                candidate.status = CandidateStatus.REJECTED.value
                candidate.reason = command.reason
            else:
                candidate.status = CandidateStatus.ACCEPTED.value
                candidate.reason = command.reason
                if command.action == ReviewAction.LINK_ENTITY:
                    if review.candidate_type != "entity" or not command.target_entity_id:
                        raise ValueError("LINK_ENTITY requires an entity candidate and target_entity_id.")
                    if session.get(CanonicalEntityRow, command.target_entity_id) is None:
                        raise ValueError("The target canonical entity does not exist.")
                    candidate.resolved_entity_id = command.target_entity_id
                elif command.action == ReviewAction.MAP_RELATION:
                    if review.candidate_type != "relation" or not command.relation_type_id:
                        raise ValueError("MAP_RELATION requires a relation candidate and relation_type_id.")
                    candidate.relation_type_id = command.relation_type_id
                    candidate.taxonomy_version = command.taxonomy_version
                elif command.action == ReviewAction.CREATE_ENTITY:
                    if review.candidate_type != "entity":
                        raise ValueError("CREATE_ENTITY requires an entity candidate.")
                    run = session.get(IngestionRunRow, review.run_id)
                    name = command.canonical_name or candidate.canonical_name
                    entity_type = command.entity_type or candidate.entity_type
                    entity_id = stable_id("ce", run.graph_id, normalise_key(name), entity_type)
                    session.merge(
                        CanonicalEntityRow(
                            id=entity_id,
                            graph_id=run.graph_id,
                            canonical_name=name,
                            normalised_name=normalise_key(name),
                            entity_type=entity_type,
                            aliases=[
                                value
                                for value in dict.fromkeys([*candidate.aliases, candidate.mention_text])
                                if normalise_key(value) != normalise_key(name)
                            ],
                        )
                    )
                    candidate.resolved_entity_id = entity_id
                elif command.action == ReviewAction.APPROVE and review.candidate_type == "entity":
                    run = session.get(IngestionRunRow, review.run_id)
                    entity_id = stable_id(
                        "ce", run.graph_id, normalise_key(candidate.canonical_name), candidate.entity_type
                    )
                    session.merge(
                        CanonicalEntityRow(
                            id=entity_id,
                            graph_id=run.graph_id,
                            canonical_name=candidate.canonical_name,
                            normalised_name=normalise_key(candidate.canonical_name),
                            entity_type=candidate.entity_type,
                            aliases=[
                                value
                                for value in dict.fromkeys([*candidate.aliases, candidate.mention_text])
                                if normalise_key(value) != normalise_key(candidate.canonical_name)
                            ],
                        )
                    )
                    candidate.resolved_entity_id = entity_id
                elif command.action == ReviewAction.APPROVE and review.candidate_type == "relation":
                    if not candidate.relation_type_id:
                        raise ValueError("An unmapped relation must use MAP_RELATION rather than APPROVE.")

            decision_id = f"decision-{uuid4().hex}"
            session.add(
                DecisionRow(
                    id=decision_id,
                    run_id=review.run_id,
                    review_item_id=review.id,
                    candidate_type=review.candidate_type,
                    candidate_id=review.candidate_id,
                    action=command.action.value,
                    actor=command.actor,
                    reason=command.reason,
                    payload=payload,
                )
            )
            review.status = "RESOLVED"
            review.resolved_at = utc_now()
            result_status = CandidateStatus(candidate.status)
        return ReviewDecisionRead(
            decision_id=decision_id,
            review_item_id=command.review_item_id,
            action=command.action,
            candidate_status=result_status,
        )
