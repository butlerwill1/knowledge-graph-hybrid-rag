"""Focused tests for v2 staging, quality gates, and idempotent publication."""

from __future__ import annotations

from app.config import Settings
from app.graph.in_memory import InMemoryGraphStore
from app.models.schemas import ChunkRecord, ClaimRecord, EntityRecord, GraphEdge
from app.pipeline_v2.adapters import PDFTextSourceAdapter
from app.pipeline_v2.db import PipelineDatabase
from app.pipeline_v2.orm import RelationCandidateRow, ReviewItemRow, StageAttemptRow
from app.pipeline_v2.quality import classify_context, find_evidence
from app.pipeline_v2.schemas import AssertionMode, RunStatus, WorldScope
from app.pipeline_v2.service import CurationPipeline
from app.pipeline_v2.taxonomy import RelationTaxonomy
from app.retrieve.vector_store import DeterministicHashEmbedder
from sqlalchemy import func, select


class UsefulExtractor:
    """Return a small evidence-grounded graph without loading spaCy in tests."""

    def extract(self, chunks: list[ChunkRecord]):
        chunk = chunks[0]
        alice = EntityRecord(
            id="entity-alice",
            canonical_name="Alice",
            mention_text="Alice",
            label="Person",
            document_id=chunk.document_id,
            chunk_id=chunk.id,
            page=chunk.page,
            confidence=0.95,
            extractor="fixture",
            source_text=chunk.text,
        )
        acme = EntityRecord(
            id="entity-acme",
            canonical_name="Acme Ltd",
            mention_text="Acme Ltd",
            label="Organisation",
            document_id=chunk.document_id,
            chunk_id=chunk.id,
            page=chunk.page,
            confidence=0.95,
            extractor="fixture",
            source_text=chunk.text,
        )
        claim = ClaimRecord(
            id="claim-work",
            text="Alice works at Acme Ltd.",
            document_id=chunk.document_id,
            chunk_id=chunk.id,
            page=chunk.page,
            confidence=0.95,
            extractor="fixture",
            source_text="Alice works at Acme Ltd.",
        )
        edges = [
            GraphEdge(
                source_id=claim.id,
                target_id=alice.id,
                relation="ABOUT",
                document_id=chunk.document_id,
                chunk_id=chunk.id,
                page=1,
            ),
            GraphEdge(
                source_id=claim.id,
                target_id=acme.id,
                relation="ABOUT",
                document_id=chunk.document_id,
                chunk_id=chunk.id,
                page=1,
            ),
            GraphEdge(
                source_id=alice.id,
                target_id=acme.id,
                relation="works_at",
                document_id=chunk.document_id,
                chunk_id=chunk.id,
                page=1,
                confidence=0.95,
                extractor="fixture",
            ),
        ]
        return [alice, acme], [claim], edges


class BadEndpointExtractor(UsefulExtractor):
    """Mis-type the WORKS_AT target to exercise endpoint quarantine."""

    def extract(self, chunks: list[ChunkRecord]):
        entities, claims, edges = super().extract(chunks)
        entities[1] = entities[1].model_copy(
            update={"label": "Object", "canonical_name": "desk", "mention_text": "desk"}
        )
        chunks[0].text = "Alice works at desk."
        claims[0] = claims[0].model_copy(update={"text": chunks[0].text, "source_text": chunks[0].text})
        return entities, claims, edges


class FailOnceGraphStore(InMemoryGraphStore):
    """Fail the first publication to verify outbox and stage resume behaviour."""

    def __init__(self):
        super().__init__()
        self.publish_attempts = 0

    def publish_v2(self, payload: dict) -> None:
        self.publish_attempts += 1
        if self.publish_attempts == 1:
            raise RuntimeError("temporary graph outage")
        super().publish_v2(payload)


def make_pipeline(tmp_path, extractor, graph=None):
    """Build an isolated SQLite/in-memory graph pipeline."""

    settings = Settings(
        PIPELINE_DATABASE_URL=f"sqlite:///{tmp_path / 'pipeline.db'}",
        ENABLE_LLM_EXTRACTION=False,
        ENABLE_LLM_VERIFICATION=False,
        V2_AUTO_PUBLISH_CONFIDENCE=0.7,
    )
    database = PipelineDatabase(settings.pipeline_database_url)
    database.initialise()
    graph = graph or InMemoryGraphStore()
    return CurationPipeline(settings, database, graph, deterministic_extractor=extractor), database, graph


def test_taxonomy_normalises_spouse_variants_and_checks_types():
    taxonomy = RelationTaxonomy.load(["core"])
    spouse, _version = taxonomy.map("has wife")
    works_at, _version = taxonomy.map("WORKS_AT")

    assert spouse.id == "SPOUSE_OF"
    assert spouse.accepts("Person", "Person")
    assert works_at.accepts("Person", "Organisation")
    assert not works_at.accepts("Person", "Object")


def test_evidence_matching_preserves_source_offsets_across_line_breaks():
    source = "Alice works\nat Acme Ltd."
    match = find_evidence(source, "Alice works at Acme Ltd.")

    assert match is not None
    assert source[match.start : match.end] == match.text
    assert "\n" in match.text


def test_context_distinguishes_simulation_scope_from_source_provenance():
    scope, mode = classify_context(
        "Klaus Mueller is 20 years old.",
        "The following events take place in the Smallville simulation.",
    )

    assert scope == WorldScope.SIMULATION
    assert mode == AssertionMode.AUTHOR_ASSERTION


def test_v2_pipeline_publishes_and_reruns_idempotently(tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("Alice works at Acme Ltd.", encoding="utf-8")
    pipeline, database, graph = make_pipeline(tmp_path, UsefulExtractor())

    run = pipeline.create_run(source, use_llm=False)
    completed = pipeline.process_run(run.id)
    repeated = pipeline.process_run(run.id)
    second_run = pipeline.create_run(source, use_llm=False)
    pipeline.process_run(second_run.id)

    assert completed.status == RunStatus.COMPLETED
    assert repeated.status == RunStatus.COMPLETED
    assert completed.review_items == 0
    payload = graph.v2_payloads[run.id]
    assert len(payload["entities"]) == 2
    assert len(payload["claims"]) == 1
    assert len(payload["assertions"]) == 1
    assert payload["relation_types"][0]["id"] == "WORKS_AT"
    assert payload["evidence"][0]["text"] == "Alice works at Acme Ltd."
    assert payload["evidence"][0]["page"] == 1
    second_payload = graph.v2_payloads[second_run.id]
    assert second_payload["claims"][0]["id"] == payload["claims"][0]["id"]
    assert second_payload["assertions"][0]["id"] == payload["assertions"][0]["id"]
    alice_id = next(item["id"] for item in payload["entities"] if item["canonical_name"] == "Alice")
    facts = graph.assertions_for_entities([alice_id])
    assert facts == ["Alice WORKS_AT Acme Ltd (page 1, REAL_WORLD): Alice works at Acme Ltd."]
    with database.session() as session:
        successful_stages = session.scalar(
            select(func.count()).select_from(StageAttemptRow).where(StageAttemptRow.status == "SUCCEEDED")
        )
    assert successful_stages == len(CurationPipeline.STAGES) * 2


def test_failed_publication_resumes_without_repeating_prior_stages(tmp_path):
    source = tmp_path / "resume.txt"
    source.write_text("Alice works at Acme Ltd.", encoding="utf-8")
    graph = FailOnceGraphStore()
    pipeline, database, _graph = make_pipeline(tmp_path, UsefulExtractor(), graph)
    run = pipeline.create_run(source, use_llm=False)

    try:
        pipeline.process_run(run.id)
    except RuntimeError as exc:
        assert "temporary graph outage" in str(exc)
    resumed = pipeline.process_run(run.id)

    assert resumed.status == RunStatus.COMPLETED
    assert graph.publish_attempts == 2
    with database.session() as session:
        successful = session.scalar(
            select(func.count()).select_from(StageAttemptRow).where(StageAttemptRow.status == "SUCCEEDED")
        )
        failed = session.scalar(
            select(func.count()).select_from(StageAttemptRow).where(StageAttemptRow.status == "FAILED")
        )
    assert successful == len(CurationPipeline.STAGES)
    assert failed == 1


def test_invalid_relation_endpoint_is_quarantined(tmp_path):
    source = tmp_path / "bad.txt"
    source.write_text("Alice works at desk.", encoding="utf-8")
    pipeline, database, graph = make_pipeline(tmp_path, BadEndpointExtractor())

    run = pipeline.create_run(source, use_llm=False)
    result = pipeline.process_run(run.id)

    assert result.status == RunStatus.NEEDS_REVIEW
    with database.session() as session:
        relation = session.scalars(select(RelationCandidateRow)).one()
        review = session.scalars(select(ReviewItemRow).where(ReviewItemRow.candidate_type == "relation")).one()
    assert relation.status == "QUARANTINED"
    assert "does not permit Person -> Object" in review.reason
    assert not graph.v2_payloads[run.id]["assertions"]


def test_pdf_adapter_marks_sparse_pages_for_ocr(tmp_path):
    import fitz

    path = tmp_path / "scan.pdf"
    document = fitz.open()
    document.new_page()
    document.save(path)
    document.close()
    adapter = PDFTextSourceAdapter(scan_text_threshold=50)

    pages = adapter.parse(path)

    assert pages[0].extraction_status == "NEEDS_OCR"


def test_hash_embedder_is_deterministic():
    first = DeterministicHashEmbedder(32).embed("stable graph embeddings")
    second = DeterministicHashEmbedder(32).embed("stable graph embeddings")

    assert first == second
    assert sum(value * value for value in first) > 0.99
