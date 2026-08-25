"""Orchestrate resumable extraction, curation, review, and v2 graph publication."""

from __future__ import annotations

from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.extract.deterministic import DeterministicExtractor
from app.extract.llm import LLMExtractor
from app.graph.base import GraphStore
from app.models.schemas import ChunkRecord, ClaimRecord, EntityRecord, GraphEdge
from app.pipeline_v2.adapters import PDFTextSourceAdapter, StableChunker
from app.pipeline_v2.db import PipelineDatabase
from app.pipeline_v2.ids import file_checksum, normalise_key, stable_id
from app.pipeline_v2.orm import (
    CanonicalEntityRow,
    ChunkRow,
    ClaimCandidateRow,
    EntityMentionCandidateRow,
    GraphSpaceRow,
    IngestionRunRow,
    LLMCallRow,
    OutboxEventRow,
    RelationCandidateRow,
    ReviewItemRow,
    SourceDocumentRow,
    SourceSegmentRow,
    SourceVersionRow,
    utc_now,
)
from app.pipeline_v2.quality import RuleBasedVerifier, classify_context, find_evidence, relation_evidence
from app.pipeline_v2.repository import PipelineRepository
from app.pipeline_v2.schemas import (
    CandidateStatus,
    ReviewAction,
    ReviewDecisionRead,
    ReviewDecisionRequest,
    RunRead,
    RunStatus,
    VerificationStatus,
)
from app.pipeline_v2.taxonomy import RelationTaxonomy
from app.pipeline_v2.verifier import OpenRouterSemanticVerifier

CandidateRow = EntityMentionCandidateRow | ClaimCandidateRow | RelationCandidateRow


class CurationPipeline:
    """Run a source through durable stages and publish only accepted graph records."""

    STAGES = ("REGISTER_SOURCE", "PARSE_AND_CHUNK", "EXTRACT", "CURATE", "PUBLISH")

    def __init__(
        self,
        settings: Settings,
        database: PipelineDatabase,
        graph_store: GraphStore,
        deterministic_extractor: DeterministicExtractor | None = None,
    ) -> None:
        """Construct the pipeline with explicit storage and extraction dependencies."""

        self.settings = settings
        self.database = database
        self.repository = PipelineRepository(database)
        self.graph_store = graph_store
        self.source_adapter = PDFTextSourceAdapter(settings.v2_scan_text_threshold)
        self.chunker = StableChunker(context_chars=settings.llm_adjacent_context_chars)
        profiles = [value.strip() for value in settings.v2_taxonomy_profiles.split(",") if value.strip()]
        self.taxonomy = RelationTaxonomy.load(profiles)
        self.deterministic_extractor = deterministic_extractor or DeterministicExtractor()
        self.rule_verifier = RuleBasedVerifier()
        self.semantic_verifier = (
            OpenRouterSemanticVerifier(settings) if settings.enable_llm_verification and settings.llm_api_key else None
        )

    def create_run(self, source_path: Path, graph_name: str | None = None, use_llm: bool | None = None) -> RunRead:
        """Queue a source with the material pipeline configuration fingerprinted."""

        if not source_path.exists():
            raise FileNotFoundError(source_path)
        selected_llm = self.settings.llm_extraction_ready if use_llm is None else use_llm
        if selected_llm and not self.settings.llm_extraction_ready:
            raise ValueError("LLM extraction requires ENABLE_LLM_EXTRACTION=true and a configured API key.")
        config = {
            "schema_version": 2,
            "taxonomy_profiles": self.settings.v2_taxonomy_profiles,
            "scan_threshold": self.settings.v2_scan_text_threshold,
            "confidence": self.settings.v2_auto_publish_confidence,
            "extractor_model": self.settings.llm_model if selected_llm else None,
            "verifier_model": self.settings.llm_verifier_model if self.semantic_verifier else None,
        }
        return self.repository.create_run(
            source_path,
            graph_name or self.settings.v2_default_graph,
            selected_llm,
            config,
        )

    def process_run(self, run_id: str) -> RunRead:
        """Resume a run from its first incomplete stage and preserve failed attempts."""

        handlers: dict[str, Callable[[str], None]] = {
            "REGISTER_SOURCE": self._register_source,
            "PARSE_AND_CHUNK": self._parse_and_chunk,
            "EXTRACT": self._extract,
            "CURATE": self._curate,
            "PUBLISH": self.publish_run,
        }
        self.repository.set_run_state(run_id, RunStatus.RUNNING, "STARTING")
        try:
            for stage in self.STAGES:
                if self.repository.stage_succeeded(run_id, stage):
                    continue
                self.repository.set_run_state(run_id, RunStatus.RUNNING, stage)
                attempt_id = self.repository.start_attempt(run_id, stage)
                try:
                    handlers[stage](run_id)
                except Exception as exc:
                    self.repository.finish_attempt(attempt_id, False, str(exc))
                    self.repository.set_run_state(run_id, RunStatus.FAILED, stage, str(exc))
                    raise
                self.repository.finish_attempt(attempt_id, True)
            reviews = self.repository.list_reviews(run_id=run_id)
            summary = self.repository.get_run(run_id)
            if reviews:
                status = RunStatus.NEEDS_REVIEW
            elif summary.pages_needing_ocr:
                status = RunStatus.NEEDS_OCR
            else:
                status = RunStatus.COMPLETED
            self.repository.set_run_state(run_id, status, "DONE")
        finally:
            self.repository.release_lease(run_id)
        return self.repository.get_run(run_id)

    def review(self, command: ReviewDecisionRequest) -> ReviewDecisionRead:
        """Validate a human decision against taxonomy invariants and republish it."""

        review = self.repository.get_review(command.review_item_id)
        if command.action == ReviewAction.MAP_RELATION:
            if not command.relation_type_id:
                raise ValueError("MAP_RELATION requires relation_type_id.")
            mapping = self.taxonomy.map(command.relation_type_id)
            if mapping is None:
                raise ValueError("The selected relation is not in an active taxonomy profile.")
            definition, version = mapping
            with self.database.session() as session:
                relation = session.get(RelationCandidateRow, review.candidate_id)
                if relation is None:
                    raise KeyError(review.candidate_id)
                source = session.get(EntityMentionCandidateRow, relation.source_candidate_id)
                target = session.get(EntityMentionCandidateRow, relation.target_candidate_id)
                if not definition.accepts(source.entity_type, target.entity_type):
                    raise ValueError(f"{definition.id} does not permit {source.entity_type} -> {target.entity_type}.")
            command = command.model_copy(
                update={
                    "relation_type_id": definition.id,
                    "taxonomy_version": version,
                }
            )
        result = self.repository.apply_review_decision(command)
        self.publish_run(review.run_id)
        return result

    def _register_source(self, run_id: str) -> None:
        """Create logical-document and checksum-addressed source-version records."""

        with self.database.session() as session:
            run = self._required_run(session, run_id)
            path = Path(run.source_path)
            checksum = file_checksum(path)
            document_id = stable_id("source", str(path.resolve()).casefold())
            version_id = stable_id("version", document_id, checksum)
            session.merge(SourceDocumentRow(id=document_id, title=path.stem, source_path=str(path.resolve())))
            session.merge(
                SourceVersionRow(
                    id=version_id,
                    document_id=document_id,
                    checksum=checksum,
                    media_type=self.source_adapter.media_type(path),
                    byte_size=path.stat().st_size,
                )
            )
            # Flush the referenced version before updating the run's nullable
            # foreign key; SQLAlchemy cannot infer object ordering from raw IDs.
            session.flush()
            run.source_version_id = version_id

    def _parse_and_chunk(self, run_id: str) -> None:
        """Persist page segments, scan flags, and deterministic chunks."""

        with self.database.session() as session:
            run = self._required_run(session, run_id)
            version_id = self._required_version_id(run)
            pages = self.source_adapter.parse(Path(run.source_path))
            for ordinal, page in enumerate(pages):
                segment_id = stable_id("segment", version_id, page.page_number, page.text)
                session.merge(
                    SourceSegmentRow(
                        id=segment_id,
                        source_version_id=version_id,
                        ordinal=ordinal,
                        page_number=page.page_number,
                        text=page.text,
                        extraction_status=page.extraction_status,
                        char_start=0,
                        char_end=len(page.text),
                    )
                )
                for chunk in self.chunker.chunk_segment(version_id, segment_id, page):
                    session.merge(
                        ChunkRow(
                            id=chunk.id,
                            source_version_id=version_id,
                            segment_id=segment_id,
                            ordinal=chunk.ordinal,
                            page_number=chunk.page_number,
                            section=chunk.section,
                            text=chunk.text,
                            char_start=chunk.char_start,
                            char_end=chunk.char_end,
                            context_before=chunk.context_before,
                            context_after=chunk.context_after,
                        )
                    )

    def _extract(self, run_id: str) -> None:
        """Persist raw deterministic and optional LLM candidates without graph writes."""

        with self.database.session() as session:
            run = self._required_run(session, run_id)
            version_id = self._required_version_id(run)
            chunk_rows = session.scalars(
                select(ChunkRow)
                .where(ChunkRow.source_version_id == version_id)
                .order_by(ChunkRow.page_number, ChunkRow.ordinal)
            ).all()
        chunks = [
            ChunkRecord(
                id=row.id,
                document_id=version_id,
                page=row.page_number,
                text=row.text,
                section=row.section,
                span_start=row.char_start,
                span_end=row.char_end,
            )
            for row in chunk_rows
        ]
        if not chunks:
            return
        entities, claims, edges = self.deterministic_extractor.extract(chunks)
        self._persist_candidates(run_id, chunks, entities, claims, edges)
        if run.use_llm:
            llm = LLMExtractor(self.settings, usage_callback=lambda row: self._record_extraction_usage(run_id, row))
            if llm.enabled and llm.client is not None:
                for index, chunk in enumerate(chunks[: llm.max_chunks]):
                    if self._llm_chunk_complete(run_id, chunk.id):
                        continue
                    previous_chunk = chunks[index - 1] if index else None
                    next_chunk = chunks[index + 1] if index + 1 < len(chunks) else None
                    parsed = llm._extract_chunk(chunk, previous_chunk, next_chunk)
                    llm_entities, llm_claims, llm_edges = llm._to_records(chunk, parsed)
                    # Commit each paid chunk independently so a later provider
                    # failure resumes after the last durable checkpoint.
                    self._persist_candidates(run_id, [chunk], llm_entities, llm_claims, llm_edges)

    def _persist_candidates(
        self,
        run_id: str,
        chunks: list[ChunkRecord],
        entities: list[EntityRecord],
        claims: list[ClaimRecord],
        edges: list[GraphEdge],
    ) -> None:
        """Translate v1-compatible extractor records into immutable stable candidates."""

        entity_ids: dict[str, str] = {}
        claim_ids: dict[str, str] = {}
        entity_rows: dict[str, EntityMentionCandidateRow] = {}
        for entity in entities:
            candidate_id = stable_id(
                "ec",
                run_id,
                entity.chunk_id,
                entity.extractor,
                entity.canonical_name,
                entity.mention_text,
                entity.source_text,
            )
            entity_ids[entity.id] = candidate_id
            entity_rows[candidate_id] = EntityMentionCandidateRow(
                id=candidate_id,
                run_id=run_id,
                chunk_id=entity.chunk_id,
                canonical_name=entity.canonical_name,
                mention_text=entity.mention_text or entity.canonical_name,
                entity_type=entity.label,
                aliases=entity.aliases,
                evidence_text=entity.source_text,
                confidence=entity.confidence,
                extractor=entity.extractor,
            )

        about_by_claim: dict[str, list[str]] = defaultdict(list)
        mentioned_by_claim: dict[str, list[str]] = defaultdict(list)
        works_by_claim: dict[str, list[str]] = defaultdict(list)
        for edge in edges:
            target = entity_ids.get(edge.target_id)
            if target and edge.relation == "ABOUT":
                about_by_claim[edge.source_id].append(target)
            elif target and edge.relation == "MENTIONED_IN":
                mentioned_by_claim[edge.source_id].append(target)
            elif target and edge.relation == "FROM_WORK":
                works_by_claim[edge.source_id].append(target)

        claim_rows: dict[str, ClaimCandidateRow] = {}
        for claim in claims:
            candidate_id = stable_id("cc", run_id, claim.chunk_id, claim.extractor, claim.text, claim.source_text)
            claim_ids[claim.id] = candidate_id
            claim_rows[candidate_id] = ClaimCandidateRow(
                id=candidate_id,
                run_id=run_id,
                chunk_id=claim.chunk_id,
                text=claim.text,
                subject_candidate_ids=list(dict.fromkeys(about_by_claim[claim.id])),
                mentioned_candidate_ids=list(dict.fromkeys(mentioned_by_claim[claim.id])),
                source_work_candidate_ids=list(dict.fromkeys(works_by_claim[claim.id])),
                evidence_text=claim.source_text,
                confidence=claim.confidence,
                extractor=claim.extractor,
            )

        chunk_by_id = {chunk.id: chunk for chunk in chunks}
        relation_rows: dict[str, RelationCandidateRow] = {}
        structural = {"MENTIONS", "MENTIONED_IN", "MAKES_CLAIM", "ABOUT", "FROM_WORK"}
        for edge in edges:
            source_id = entity_ids.get(edge.source_id)
            target_id = entity_ids.get(edge.target_id)
            if edge.relation in structural or not source_id or not target_id:
                continue
            source = entity_rows[source_id]
            target = entity_rows[target_id]
            chunk = chunk_by_id[edge.chunk_id]
            evidence = relation_evidence(chunk.text, source.mention_text, target.mention_text)
            candidate_id = stable_id("rc", run_id, edge.chunk_id, edge.extractor, source_id, edge.relation, target_id)
            relation_rows[candidate_id] = RelationCandidateRow(
                id=candidate_id,
                run_id=run_id,
                chunk_id=edge.chunk_id,
                source_candidate_id=source_id,
                target_candidate_id=target_id,
                raw_relation=edge.relation,
                evidence_text=evidence.text if evidence else "",
                confidence=edge.confidence,
                extractor=edge.extractor,
            )

        with self.database.session() as session:
            for row in [*entity_rows.values(), *claim_rows.values(), *relation_rows.values()]:
                session.merge(row)

    def _curate(self, run_id: str) -> None:
        """Validate evidence, resolve entities, classify context, map relations, and gate quality."""

        with self.database.session() as session:
            run = self._required_run(session, run_id)
            chunks = {
                row.id: row
                for row in session.scalars(select(ChunkRow).where(ChunkRow.source_version_id == run.source_version_id))
            }
            entities = list(
                session.scalars(select(EntityMentionCandidateRow).where(EntityMentionCandidateRow.run_id == run_id))
            )
            claims = list(session.scalars(select(ClaimCandidateRow).where(ClaimCandidateRow.run_id == run_id)))
            relations = list(session.scalars(select(RelationCandidateRow).where(RelationCandidateRow.run_id == run_id)))
            canonical = list(
                session.scalars(select(CanonicalEntityRow).where(CanonicalEntityRow.graph_id == run.graph_id))
            )

            exact_index: dict[str, list[CanonicalEntityRow]] = defaultdict(list)
            for item in canonical:
                for key in {normalise_key(name) for name in [item.canonical_name, *item.aliases]}:
                    exact_index[key].append(item)

            for candidate in entities:
                if candidate.status != CandidateStatus.RAW.value:
                    continue
                chunk = chunks[candidate.chunk_id]
                evidence = find_evidence(chunk.text, candidate.mention_text)
                if evidence is None:
                    self._reject(candidate, "Entity mention is not present in the source chunk.")
                    continue
                candidate.evidence_start = evidence.start
                candidate.evidence_end = evidence.end
                candidate.resolution_candidates = self._rank_entity_candidates(
                    candidate.canonical_name, candidate.entity_type, canonical
                )
                if candidate.confidence < self.settings.v2_auto_publish_confidence:
                    self._quarantine(
                        session, run_id, "entity", candidate, "Entity confidence is below the auto-publish threshold."
                    )
                    continue
                matches = exact_index.get(normalise_key(candidate.canonical_name), [])
                compatible = [item for item in matches if item.entity_type == candidate.entity_type]
                if len(compatible) == 1:
                    resolved = compatible[0]
                    aliases = self._aliases_for(
                        resolved.canonical_name,
                        [*resolved.aliases, *candidate.aliases, candidate.mention_text],
                    )
                    resolved.aliases = aliases
                elif matches:
                    self._quarantine(
                        session,
                        run_id,
                        "entity",
                        candidate,
                        "Canonical name exists with an incompatible or ambiguous type.",
                    )
                    continue
                else:
                    canonical_id = stable_id(
                        "ce", run.graph_id, normalise_key(candidate.canonical_name), candidate.entity_type
                    )
                    aliases = self._aliases_for(candidate.canonical_name, [*candidate.aliases, candidate.mention_text])
                    resolved = CanonicalEntityRow(
                        id=canonical_id,
                        graph_id=run.graph_id,
                        canonical_name=candidate.canonical_name,
                        normalised_name=normalise_key(candidate.canonical_name),
                        entity_type=candidate.entity_type,
                        aliases=aliases,
                    )
                    session.add(resolved)
                    canonical.append(resolved)
                    exact_index[resolved.normalised_name].append(resolved)
                candidate.resolved_entity_id = resolved.id
                candidate.status = CandidateStatus.ACCEPTED.value

            entity_by_id = {item.id: item for item in entities}
            for candidate in claims:
                if candidate.status != CandidateStatus.RAW.value:
                    continue
                chunk = chunks[candidate.chunk_id]
                evidence = find_evidence(chunk.text, candidate.evidence_text)
                if evidence is None:
                    self._reject(candidate, "Claim evidence is not an exact span of the source chunk.")
                    continue
                candidate.evidence_start = evidence.start
                candidate.evidence_end = evidence.end
                subjects = [entity_by_id[item] for item in candidate.subject_candidate_ids if item in entity_by_id]
                if not subjects or any(item.status != CandidateStatus.ACCEPTED.value for item in subjects):
                    self._quarantine(
                        session, run_id, "claim", candidate, "Claim has no fully resolved accepted subject."
                    )
                    continue
                scope, mode = classify_context(candidate.text, f"{chunk.context_before}\n{chunk.context_after}")
                candidate.world_scope = scope.value
                candidate.assertion_mode = mode.value
                verification, reason = self.rule_verifier.verify_claim(candidate.text, evidence.text)
                if self.semantic_verifier and (candidate.extractor != "spacy" or scope.value != "REAL_WORLD"):
                    verification, reason = self._semantic_verify(
                        run_id, candidate.chunk_id, "claim", candidate.text, evidence.text
                    )
                candidate.verification = verification.value
                self._apply_gate(session, run_id, "claim", candidate, verification, reason)

            claim_by_chunk: dict[str, list[ClaimCandidateRow]] = defaultdict(list)
            for claim in claims:
                if claim.status == CandidateStatus.ACCEPTED.value:
                    claim_by_chunk[claim.chunk_id].append(claim)
            for candidate in relations:
                if candidate.status != CandidateStatus.RAW.value:
                    continue
                source = entity_by_id[candidate.source_candidate_id]
                target = entity_by_id[candidate.target_candidate_id]
                if source.status != CandidateStatus.ACCEPTED.value or target.status != CandidateStatus.ACCEPTED.value:
                    self._quarantine(
                        session,
                        run_id,
                        "relation",
                        candidate,
                        "Relation endpoint did not resolve to an accepted entity.",
                    )
                    continue
                mapping = self.taxonomy.map(candidate.raw_relation)
                if mapping is None:
                    self._quarantine(
                        session, run_id, "relation", candidate, "Relation is not in an active taxonomy profile."
                    )
                    continue
                definition, version = mapping
                if not definition.accepts(source.entity_type, target.entity_type):
                    self._quarantine(
                        session,
                        run_id,
                        "relation",
                        candidate,
                        f"{definition.id} does not permit {source.entity_type} -> {target.entity_type}.",
                    )
                    continue
                candidate.relation_type_id = definition.id
                candidate.taxonomy_version = version
                evidence = find_evidence(chunks[candidate.chunk_id].text, candidate.evidence_text)
                if evidence is None:
                    self._reject(candidate, "No exact evidence sentence contains both relation endpoints.")
                    continue
                candidate.evidence_start, candidate.evidence_end = evidence.start, evidence.end
                support = self._supporting_claim(candidate, claim_by_chunk[candidate.chunk_id])
                if support is None:
                    self._quarantine(
                        session, run_id, "relation", candidate, "No accepted claim supports both relation endpoints."
                    )
                    continue
                verification, reason = self.rule_verifier.verify_relation(definition.id, evidence.text)
                if self.semantic_verifier and candidate.extractor != "spacy":
                    statement = f"{source.canonical_name} {definition.id} {target.canonical_name}"
                    verification, reason = self._semantic_verify(
                        run_id, candidate.chunk_id, "relation", statement, evidence.text
                    )
                candidate.verification = verification.value
                self._apply_gate(session, run_id, "relation", candidate, verification, reason)

    def publish_run(self, run_id: str) -> None:
        """Write or retry an outbox payload, then mark accepted candidates published."""

        with self.database.session() as session:
            pending = session.scalars(
                select(OutboxEventRow).where(OutboxEventRow.run_id == run_id, OutboxEventRow.status == "PENDING")
            ).first()
            if pending is None:
                payload = self._build_payload(session, run_id)
                pending = OutboxEventRow(
                    id=f"outbox-{uuid4().hex}",
                    run_id=run_id,
                    event_type="PUBLISH_CURATED_GRAPH_V2",
                    aggregate_id=run_id,
                    payload=payload,
                )
                session.add(pending)
                session.flush()
            event_id = pending.id
            payload = pending.payload
        try:
            self.graph_store.publish_v2(payload)
        except Exception as exc:
            with self.database.session() as session:
                event = session.get(OutboxEventRow, event_id)
                event.attempts += 1
                event.last_error = str(exc)
            raise
        with self.database.session() as session:
            event = session.get(OutboxEventRow, event_id)
            event.status = "PUBLISHED"
            event.attempts += 1
            event.published_at = utc_now()
            for model in (EntityMentionCandidateRow, ClaimCandidateRow, RelationCandidateRow):
                rows = session.scalars(
                    select(model).where(model.run_id == run_id, model.status == CandidateStatus.ACCEPTED.value)
                )
                for row in rows:
                    row.status = CandidateStatus.PUBLISHED.value

    def _build_payload(self, session: Session, run_id: str) -> dict:
        """Project accepted staging rows into the fixed v2 Neo4j contract."""

        run = self._required_run(session, run_id)
        graph = session.get(GraphSpaceRow, run.graph_id)
        version = session.get(SourceVersionRow, self._required_version_id(run))
        document = session.get(SourceDocumentRow, version.document_id)
        segments = list(
            session.scalars(select(SourceSegmentRow).where(SourceSegmentRow.source_version_id == version.id))
        )
        chunks = list(session.scalars(select(ChunkRow).where(ChunkRow.source_version_id == version.id)))
        chunk_by_id = {row.id: row for row in chunks}
        entity_candidates = list(
            session.scalars(
                select(EntityMentionCandidateRow).where(
                    EntityMentionCandidateRow.run_id == run_id,
                    EntityMentionCandidateRow.status.in_(
                        [CandidateStatus.ACCEPTED.value, CandidateStatus.PUBLISHED.value]
                    ),
                )
            )
        )
        claims = list(
            session.scalars(
                select(ClaimCandidateRow).where(
                    ClaimCandidateRow.run_id == run_id,
                    ClaimCandidateRow.status.in_([CandidateStatus.ACCEPTED.value, CandidateStatus.PUBLISHED.value]),
                )
            )
        )
        relations = list(
            session.scalars(
                select(RelationCandidateRow).where(
                    RelationCandidateRow.run_id == run_id,
                    RelationCandidateRow.status.in_([CandidateStatus.ACCEPTED.value, CandidateStatus.PUBLISHED.value]),
                )
            )
        )
        canonical_ids = {item.resolved_entity_id for item in entity_candidates if item.resolved_entity_id}
        canonical = (
            list(session.scalars(select(CanonicalEntityRow).where(CanonicalEntityRow.id.in_(canonical_ids))))
            if canonical_ids
            else []
        )
        mention_by_entity: dict[str, EntityMentionCandidateRow] = {}
        for mention in entity_candidates:
            mention_by_entity.setdefault(mention.resolved_entity_id, mention)
        candidate_by_id = {item.id: item for item in entity_candidates}

        evidence_rows: list[dict] = []
        claim_evidence: list[dict] = []
        claim_subjects: list[dict] = []
        claim_mentions: list[dict] = []
        claim_contexts: list[dict] = []
        context_rows: dict[str, dict] = {}
        claim_payloads: list[dict] = []
        claim_graph_ids: dict[str, str] = {}
        for claim in claims:
            chunk = chunk_by_id[claim.chunk_id]
            claim_graph_id = stable_id(
                "v2claim",
                run.graph_id,
                version.id,
                run.config_hash,
                claim.chunk_id,
                claim.extractor,
                claim.text,
                claim.evidence_start,
                claim.evidence_end,
            )
            claim_graph_ids[claim.id] = claim_graph_id
            evidence_id = stable_id("evidence", claim_graph_id, claim.evidence_start, claim.evidence_end)
            context_id = stable_id("context", run.graph_id, version.id, claim.world_scope, claim.assertion_mode)
            evidence_rows.append(
                {
                    "id": evidence_id,
                    "graph_id": run.graph_id,
                    "schema_version": 2,
                    "segment_id": chunk.segment_id,
                    "chunk_id": chunk.id,
                    "page": chunk.page_number,
                    "text": chunk.text[claim.evidence_start : claim.evidence_end],
                    "start": claim.evidence_start,
                    "end": claim.evidence_end,
                }
            )
            context_rows[context_id] = {
                "id": context_id,
                "graph_id": run.graph_id,
                "schema_version": 2,
                "version_id": version.id,
                "world_scope": claim.world_scope,
                "assertion_mode": claim.assertion_mode,
            }
            claim_payloads.append(
                {
                    "id": claim_graph_id,
                    "graph_id": run.graph_id,
                    "schema_version": 2,
                    "text": claim.text,
                    "document_id": document.id,
                    "chunk_id": chunk.id,
                    "page": chunk.page_number,
                    "confidence": claim.confidence,
                    "extractor": claim.extractor,
                    "source_text": chunk.text[claim.evidence_start : claim.evidence_end],
                    "verification": claim.verification,
                }
            )
            claim_evidence.append({"claim_id": claim_graph_id, "evidence_id": evidence_id})
            claim_contexts.append({"claim_id": claim_graph_id, "context_id": context_id})
            for subject_id in claim.subject_candidate_ids:
                subject = candidate_by_id.get(subject_id)
                if subject and subject.resolved_entity_id:
                    claim_subjects.append({"claim_id": claim_graph_id, "entity_id": subject.resolved_entity_id})
            for mentioned_id in claim.mentioned_candidate_ids:
                mentioned = candidate_by_id.get(mentioned_id)
                if mentioned and mentioned.resolved_entity_id:
                    claim_mentions.append({"claim_id": claim_graph_id, "entity_id": mentioned.resolved_entity_id})

        assertions: list[dict] = []
        assertion_links: list[dict] = []
        relation_types: dict[tuple[str, str], dict] = {}
        claims_by_chunk: dict[str, list[ClaimCandidateRow]] = defaultdict(list)
        for claim in claims:
            claims_by_chunk[claim.chunk_id].append(claim)
        for relation in relations:
            source = candidate_by_id[relation.source_candidate_id]
            target = candidate_by_id[relation.target_candidate_id]
            support = self._supporting_claim(relation, claims_by_chunk[relation.chunk_id])
            if support is None:
                continue
            support_graph_id = claim_graph_ids[support.id]
            assertion_id = stable_id(
                "assertion",
                run.graph_id,
                source.resolved_entity_id,
                relation.relation_type_id,
                target.resolved_entity_id,
                support_graph_id,
            )
            assertions.append(
                {
                    "id": assertion_id,
                    "graph_id": run.graph_id,
                    "schema_version": 2,
                    "confidence": relation.confidence,
                    "extractor": relation.extractor,
                    "verification": relation.verification,
                    "run_id": run.id,
                }
            )
            relation_types[(relation.relation_type_id, relation.taxonomy_version)] = {
                "id": relation.relation_type_id,
                "graph_id": run.graph_id,
                "schema_version": 2,
                "taxonomy_version": relation.taxonomy_version,
            }
            assertion_links.append(
                {
                    "assertion_id": assertion_id,
                    "source_id": source.resolved_entity_id,
                    "target_id": target.resolved_entity_id,
                    "relation_type_id": relation.relation_type_id,
                    "taxonomy_version": relation.taxonomy_version,
                    "graph_id": run.graph_id,
                    "claim_id": support_graph_id,
                }
            )

        return {
            "graph": {"id": graph.id, "name": graph.name, "schema_version": 2},
            "run": {"id": run.id, "graph_id": run.graph_id, "schema_version": 2, "config_hash": run.config_hash},
            "document": {
                "id": document.id,
                "title": document.title,
                "source_path": document.source_path,
                "schema_version": 2,
            },
            "version": {
                "id": version.id,
                "document_id": document.id,
                "checksum": version.checksum,
                "media_type": version.media_type,
                "byte_size": version.byte_size,
                "schema_version": 2,
            },
            "segments": [
                {
                    "id": row.id,
                    "version_id": version.id,
                    "page": row.page_number,
                    "ordinal": row.ordinal,
                    "extraction_status": row.extraction_status,
                    "schema_version": 2,
                }
                for row in segments
            ],
            "chunks": [
                {
                    "id": row.id,
                    "segment_id": row.segment_id,
                    "page": row.page_number,
                    "ordinal": row.ordinal,
                    "text": row.text,
                    "schema_version": 2,
                }
                for row in chunks
            ],
            "entities": [
                {
                    "id": row.id,
                    "graph_id": run.graph_id,
                    "schema_version": 2,
                    "canonical_name": row.canonical_name,
                    "mention_text": mention_by_entity[row.id].mention_text,
                    "label": row.entity_type,
                    "aliases": row.aliases,
                    "document_id": document.id,
                    "chunk_id": mention_by_entity[row.id].chunk_id,
                    "page": chunk_by_id[mention_by_entity[row.id].chunk_id].page_number,
                    "confidence": mention_by_entity[row.id].confidence,
                    "extractor": mention_by_entity[row.id].extractor,
                    "source_text": chunk_by_id[mention_by_entity[row.id].chunk_id].text[
                        mention_by_entity[row.id].evidence_start : mention_by_entity[row.id].evidence_end
                    ],
                }
                for row in canonical
            ],
            "mentions": [
                {
                    "id": stable_id(
                        "mention",
                        run.graph_id,
                        item.chunk_id,
                        item.resolved_entity_id,
                        item.mention_text,
                        item.extractor,
                    ),
                    "chunk_id": item.chunk_id,
                    "entity_id": item.resolved_entity_id,
                    "mention_text": item.mention_text,
                    "confidence": item.confidence,
                    "extractor": item.extractor,
                }
                for item in entity_candidates
            ],
            "claims": claim_payloads,
            "evidence": evidence_rows,
            "contexts": list(context_rows.values()),
            "claim_evidence": claim_evidence,
            "claim_subjects": claim_subjects,
            "claim_mentions": claim_mentions,
            "claim_contexts": claim_contexts,
            "relation_types": list(relation_types.values()),
            "assertions": assertions,
            "assertion_links": assertion_links,
        }

    def _semantic_verify(self, run_id: str, chunk_id: str, kind: str, statement: str, evidence: str):
        """Run the paid verifier and persist its actual provider cost."""

        try:
            result = self.semantic_verifier.verify(kind, statement, evidence)
        except Exception as exc:
            return VerificationStatus.UNCERTAIN, f"Verifier failed: {exc}"
        usage = result.usage
        with self.database.session() as session:
            session.add(
                LLMCallRow(
                    id=f"llmcall-{uuid4().hex}",
                    run_id=run_id,
                    chunk_id=chunk_id,
                    purpose="verification",
                    model=usage.get("model") or self.settings.llm_verifier_model or self.settings.llm_model,
                    provider_response_id=usage.get("response_id"),
                    input_tokens=usage.get("input_tokens"),
                    output_tokens=usage.get("output_tokens"),
                    total_tokens=usage.get("total_tokens"),
                    actual_cost_usd=usage.get("actual_cost_usd"),
                    attempt=usage.get("attempt", 1),
                    status="SUCCEEDED",
                )
            )
        return result.status, result.reason

    def _record_extraction_usage(self, run_id: str, row: dict) -> None:
        """Copy the existing JSONL usage event into authoritative SQLite accounting."""

        with self.database.session() as session:
            session.add(
                LLMCallRow(
                    id=f"llmcall-{uuid4().hex}",
                    run_id=run_id,
                    chunk_id=row["chunk_id"],
                    purpose="extraction",
                    model=row.get("model") or self.settings.llm_model,
                    provider_response_id=row.get("response_id"),
                    input_tokens=row.get("input_tokens"),
                    output_tokens=row.get("output_tokens"),
                    total_tokens=row.get("total_tokens"),
                    actual_cost_usd=row.get("actual_cost"),
                    estimated_cost_usd=row.get("estimated_total_cost"),
                    status="SUCCEEDED",
                    details=row,
                )
            )

    def _llm_chunk_complete(self, run_id: str, chunk_id: str) -> bool:
        """Return whether a paid chunk response and its candidate checkpoint both exist."""

        with self.database.session() as session:
            call = session.scalars(
                select(LLMCallRow)
                .where(
                    LLMCallRow.run_id == run_id,
                    LLMCallRow.chunk_id == chunk_id,
                    LLMCallRow.purpose == "extraction",
                    LLMCallRow.status == "SUCCEEDED",
                )
                .order_by(LLMCallRow.created_at.desc())
            ).first()
            if call is None:
                return False
            expected = sum(
                int(call.details.get(key, 0))
                for key in ("entities_extracted", "claims_extracted", "relations_extracted")
            )
            if expected == 0:
                return True
            actual = 0
            for model in (EntityMentionCandidateRow, ClaimCandidateRow, RelationCandidateRow):
                actual += len(
                    list(
                        session.scalars(
                            select(model.id).where(
                                model.run_id == run_id, model.chunk_id == chunk_id, model.extractor != "spacy"
                            )
                        )
                    )
                )
            return actual > 0

    def _apply_gate(
        self, session: Session, run_id: str, kind: str, candidate: CandidateRow, verification, reason: str
    ) -> None:
        """Apply the common confidence and verifier policy to a candidate."""

        if verification == VerificationStatus.UNSUPPORTED:
            self._reject(candidate, reason)
        elif (
            verification == VerificationStatus.SUPPORTED
            and candidate.confidence >= self.settings.v2_auto_publish_confidence
        ):
            candidate.status = CandidateStatus.ACCEPTED.value
            candidate.reason = reason
        else:
            self._quarantine(session, run_id, kind, candidate, reason)

    @staticmethod
    def _supporting_claim(relation: RelationCandidateRow, claims: list[ClaimCandidateRow]) -> ClaimCandidateRow | None:
        """Find an accepted claim whose resolved candidate subjects include both endpoints."""

        endpoints = {relation.source_candidate_id, relation.target_candidate_id}
        return next(
            (
                claim
                for claim in claims
                if claim.subject_candidate_ids
                and endpoints.issubset(set(claim.subject_candidate_ids) | set(claim.mentioned_candidate_ids))
            ),
            None,
        )

    @staticmethod
    def _reject(candidate: CandidateRow, reason: str) -> None:
        """Mark a validation failure that human review cannot safely repair."""

        candidate.status = CandidateStatus.REJECTED.value
        candidate.reason = reason

    @staticmethod
    def _quarantine(session: Session, run_id: str, kind: str, candidate: CandidateRow, reason: str) -> None:
        """Queue one ambiguous candidate exactly once for review."""

        candidate.status = CandidateStatus.QUARANTINED.value
        candidate.reason = reason
        review_id = stable_id("review", kind, candidate.id)
        if session.get(ReviewItemRow, review_id) is None:
            session.add(
                ReviewItemRow(
                    id=review_id,
                    run_id=run_id,
                    candidate_type=kind,
                    candidate_id=candidate.id,
                    reason=reason,
                    payload={
                        "text": getattr(candidate, "text", None),
                        "canonical_name": getattr(candidate, "canonical_name", None),
                        "raw_relation": getattr(candidate, "raw_relation", None),
                        "evidence_text": getattr(candidate, "evidence_text", None),
                        "confidence": candidate.confidence,
                        "resolution_candidates": getattr(candidate, "resolution_candidates", []),
                    },
                )
            )

    @staticmethod
    def _required_run(session: Session, run_id: str) -> IngestionRunRow:
        """Load a run or fail with a useful domain error."""

        run = session.get(IngestionRunRow, run_id)
        if run is None:
            raise KeyError(f"Unknown ingestion run: {run_id}")
        return run

    @staticmethod
    def _required_version_id(run: IngestionRunRow) -> str:
        """Return the registered source version or reject an invalid stage order."""

        if run.source_version_id is None:
            raise RuntimeError("The source must be registered before this stage.")
        return run.source_version_id

    @staticmethod
    def _aliases_for(canonical_name: str, values: list[str]) -> list[str]:
        """Deduplicate aliases and exclude spelling identical to the canonical name."""

        canonical_key = normalise_key(canonical_name)
        result: list[str] = []
        seen = {canonical_key}
        for value in values:
            key = normalise_key(value)
            if key and key not in seen:
                seen.add(key)
                result.append(value.strip())
        return result

    @staticmethod
    def _rank_entity_candidates(
        canonical_name: str,
        entity_type: str,
        existing: list[CanonicalEntityRow],
    ) -> list[dict]:
        """Rank compatible fuzzy matches for reviewers without auto-merging them."""

        source_key = normalise_key(canonical_name)
        ranked = []
        for item in existing:
            if item.entity_type != entity_type:
                continue
            score = SequenceMatcher(None, source_key, item.normalised_name).ratio()
            if score >= 0.6 and item.normalised_name != source_key:
                ranked.append({"entity_id": item.id, "canonical_name": item.canonical_name, "score": round(score, 4)})
        return sorted(ranked, key=lambda value: value["score"], reverse=True)[:5]
