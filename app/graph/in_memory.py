"""Provide an ephemeral dictionary-backed graph store for tests and development."""

from __future__ import annotations

from collections import defaultdict

from app.models.schemas import ChunkRecord, ClaimRecord, DocumentRecord, EntityRecord, GraphEdge


class InMemoryGraphStore:
    """Store graph records and a minimal claim index in process memory."""

    def __init__(self) -> None:
        """Initialise empty record dictionaries and entity-to-claim index."""

        self.documents: dict[str, DocumentRecord] = {}
        self.chunks: dict[str, ChunkRecord] = {}
        self.entities: dict[str, EntityRecord] = {}
        self.claims: dict[str, ClaimRecord] = {}
        self.edges: dict[str, GraphEdge] = {}
        self.entity_claim_index: dict[str, list[str]] = defaultdict(list)
        self.v2_payloads: dict[str, dict] = {}

    def ensure_schema(self) -> None:
        """Perform no work because dictionary storage has no schema."""

        return

    def upsert_document(self, document: DocumentRecord) -> None:
        """Insert or replace a document by ID."""

        self.documents[document.id] = document

    def upsert_chunks(self, chunks: list[ChunkRecord]) -> None:
        """Insert or replace chunks by ID."""

        for chunk in chunks:
            self.chunks[chunk.id] = chunk

    def upsert_entities(self, entities: list[EntityRecord]) -> None:
        """Insert or replace entities by ID."""

        for entity in entities:
            self.entities[entity.id] = entity

    def upsert_claims(self, claims: list[ClaimRecord]) -> None:
        """Insert or replace claims by ID."""

        for claim in claims:
            self.claims[claim.id] = claim

    def upsert_edges(self, edges: list[GraphEdge]) -> None:
        """Insert edges and index claim-to-entity ABOUT relationships."""

        for edge in edges:
            self.edges[edge.id] = edge
            # Retrieval only traverses ABOUT from entities back to claims, so a
            # compact index is sufficient for this backend.
            if edge.relation == "ABOUT" and edge.source_id.startswith("claim-"):
                self.entity_claim_index[edge.target_id].append(edge.source_id)

    def get_chunks(self, chunk_ids: list[str]) -> list[ChunkRecord]:
        """Return existing chunks in requested-ID order."""

        return [self.chunks[chunk_id] for chunk_id in chunk_ids if chunk_id in self.chunks]

    def search_entities(self, query: str, limit: int = 5) -> list[EntityRecord]:
        """Find entities with case-insensitive canonical-name containment."""

        lowered = query.lower()
        matches = [
            entity
            for entity in self.entities.values()
            if lowered in entity.canonical_name.lower() or entity.canonical_name.lower() in lowered
        ]
        for payload in self.v2_payloads.values():
            for item in payload.get("entities", []):
                aliases = item.get("aliases", [])
                if lowered in item["canonical_name"].lower() or any(lowered in alias.lower() for alias in aliases):
                    matches.append(EntityRecord.model_validate(item))
        return list({item.id: item for item in matches}.values())[:limit]

    def claims_for_entities(self, entity_ids: list[str], limit: int = 10) -> list[ClaimRecord]:
        """Expand entity IDs to unique ABOUT claims."""

        claim_ids: list[str] = []
        for entity_id in entity_ids:
            claim_ids.extend(self.entity_claim_index.get(entity_id, []))
        unique_ids = list(dict.fromkeys(claim_ids))
        claims = [self.claims[claim_id] for claim_id in unique_ids if claim_id in self.claims]
        for payload in self.v2_payloads.values():
            subject_links = payload.get("claim_subjects", [])
            allowed_claim_ids = {link["claim_id"] for link in subject_links if link["entity_id"] in entity_ids}
            claims.extend(
                ClaimRecord.model_validate(item)
                for item in payload.get("claims", [])
                if item["id"] in allowed_claim_ids
            )
        return list({item.id: item for item in claims}.values())[:limit]

    def publish_v2(self, payload: dict) -> None:
        """Retain the latest idempotent graph-space/run payload for tests."""

        self.v2_payloads[payload["run"]["id"]] = payload

    def assertions_for_entities(self, entity_ids: list[str], limit: int = 10) -> list[str]:
        """Render curated assertions with supporting claim, page, and context."""

        facts: list[str] = []
        seen: set[str] = set()
        for payload in self.v2_payloads.values():
            entities = {item["id"]: item["canonical_name"] for item in payload.get("entities", [])}
            claims = {item["id"]: item for item in payload.get("claims", [])}
            contexts = {item["id"]: item for item in payload.get("contexts", [])}
            claim_contexts = {item["claim_id"]: item["context_id"] for item in payload.get("claim_contexts", [])}
            for link in payload.get("assertion_links", []):
                if not ({link["source_id"], link["target_id"]} & set(entity_ids)):
                    continue
                claim = claims[link["claim_id"]]
                context = contexts.get(claim_contexts.get(claim["id"]), {})
                fact = (
                    f"{entities[link['source_id']]} {link['relation_type_id']} {entities[link['target_id']]} "
                    f"(page {claim['page']}, {context.get('world_scope', 'UNKNOWN')}): {claim['text']}"
                )
                if fact not in seen:
                    seen.add(fact)
                    facts.append(fact)
                if len(facts) >= limit:
                    return facts
        return facts

    def close(self) -> None:
        """Perform no work because there are no external resources."""

        return
