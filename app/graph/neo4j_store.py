"""Persist and retrieve graph records through the Neo4j Python driver."""

from __future__ import annotations

from app.config import Settings
from app.models.schemas import ChunkRecord, ClaimRecord, DocumentRecord, EntityRecord, GraphEdge


class Neo4jGraphStore:
    """Implement graph persistence and retrieval against a Neo4j DBMS."""

    _SCHEMA_STATEMENTS = (
        "CREATE CONSTRAINT document_id IF NOT EXISTS FOR (n:Document) REQUIRE n.id IS UNIQUE",
        "CREATE CONSTRAINT chunk_id IF NOT EXISTS FOR (n:Chunk) REQUIRE n.id IS UNIQUE",
        "CREATE CONSTRAINT entity_id IF NOT EXISTS FOR (n:Entity) REQUIRE n.id IS UNIQUE",
        "CREATE CONSTRAINT claim_id IF NOT EXISTS FOR (n:Claim) REQUIRE n.id IS UNIQUE",
        "CREATE CONSTRAINT v2_graph_space_id IF NOT EXISTS FOR (n:GraphSpace) REQUIRE n.id IS UNIQUE",
        "CREATE CONSTRAINT v2_source_document_id IF NOT EXISTS FOR (n:SourceDocument) REQUIRE n.id IS UNIQUE",
        "CREATE CONSTRAINT v2_source_version_id IF NOT EXISTS FOR (n:SourceVersion) REQUIRE n.id IS UNIQUE",
        "CREATE CONSTRAINT v2_source_segment_id IF NOT EXISTS FOR (n:SourceSegment) REQUIRE n.id IS UNIQUE",
        "CREATE CONSTRAINT v2_source_chunk_id IF NOT EXISTS FOR (n:SourceChunk) REQUIRE n.id IS UNIQUE",
        "CREATE CONSTRAINT v2_evidence_span_id IF NOT EXISTS FOR (n:EvidenceSpan) REQUIRE n.id IS UNIQUE",
        "CREATE CONSTRAINT v2_canonical_entity_id IF NOT EXISTS FOR (n:CanonicalEntity) REQUIRE n.id IS UNIQUE",
        "CREATE CONSTRAINT v2_assertion_id IF NOT EXISTS FOR (n:Assertion) REQUIRE n.id IS UNIQUE",
        "CREATE CONSTRAINT v2_relation_type_id IF NOT EXISTS FOR (n:RelationType) REQUIRE (n.graph_id, n.id, n.taxonomy_version) IS UNIQUE",
        "CREATE CONSTRAINT v2_context_id IF NOT EXISTS FOR (n:Context) REQUIRE n.id IS UNIQUE",
        "CREATE CONSTRAINT v2_extraction_run_id IF NOT EXISTS FOR (n:ExtractionRun) REQUIRE n.id IS UNIQUE",
    )

    def __init__(self, settings: Settings) -> None:
        """Open the Neo4j driver and ensure required ID constraints exist."""

        self.settings = settings
        try:
            from neo4j import GraphDatabase  # type: ignore
        except ImportError as exc:
            raise RuntimeError("Install the 'neo4j' extra to use the Neo4j graph backend.") from exc
        self._driver = GraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_user, settings.neo4j_password),
        )
        self.ensure_schema()

    def ensure_schema(self) -> None:
        """Create idempotent uniqueness constraints for persisted node labels."""

        with self._driver.session() as session:
            for statement in self._SCHEMA_STATEMENTS:
                session.run(statement).consume()

    def upsert_document(self, document: DocumentRecord) -> None:
        """Merge one document node by generated ID."""

        payload = document.model_dump(mode="json")
        with self._driver.session() as session:
            session.run(
                """
                MERGE (d:Document {id: $row.id})
                SET d += $row
                """,
                row=payload,
            ).consume()

    def upsert_chunks(self, chunks: list[ChunkRecord]) -> None:
        """Merge chunk nodes in one UNWIND operation."""

        rows = [chunk.model_dump(mode="json") for chunk in chunks]
        if not rows:
            return
        with self._driver.session() as session:
            session.run(
                """
                UNWIND $rows AS row
                MERGE (c:Chunk {id: row.id})
                SET c += row
                """,
                rows=rows,
            ).consume()

    def upsert_entities(self, entities: list[EntityRecord]) -> None:
        """Merge entity nodes in one UNWIND operation."""

        rows = [entity.model_dump(mode="json") for entity in entities]
        if not rows:
            return
        with self._driver.session() as session:
            session.run(
                """
                UNWIND $rows AS row
                MERGE (e:Entity {id: row.id})
                SET e += row
                """,
                rows=rows,
            ).consume()

    def upsert_claims(self, claims: list[ClaimRecord]) -> None:
        """Merge claim nodes in one UNWIND operation."""

        rows = [claim.model_dump(mode="json") for claim in claims]
        if not rows:
            return
        with self._driver.session() as session:
            session.run(
                """
                UNWIND $rows AS row
                MERGE (c:Claim {id: row.id})
                SET c += row
                """,
                rows=rows,
            ).consume()

    def upsert_edges(self, edges: list[GraphEdge]) -> None:
        """Merge relationships after grouping records by Cypher type."""

        if not edges:
            return
        # Cypher relationship types can't be parameterised, so group by relation type
        # and issue one UNWIND statement per type.
        by_type: dict[str, list[dict]] = {}
        for edge in edges:
            row = edge.model_dump(mode="json")
            by_type.setdefault(edge.relation, []).append(row)

        with self._driver.session() as session:
            for rel_type, rows in by_type.items():
                import re as _re

                # The relationship type is the only interpolated part of this
                # query, so normalise it to a restricted identifier alphabet.
                safe_type = _re.sub(r"[^A-Z0-9_]", "_", rel_type.upper().replace(" ", "_").replace("-", "_"))
                session.run(
                    f"""
                    UNWIND $rows AS row
                    MATCH (source {{id: row.source_id}})
                    MATCH (target {{id: row.target_id}})
                    MERGE (source)-[rel:`{safe_type}` {{id: row.id}}]->(target)
                    SET rel += row
                    """,
                    rows=rows,
                ).consume()

    def get_chunks(self, chunk_ids: list[str]) -> list[ChunkRecord]:
        """Fetch requested chunk nodes and validate them as application records."""

        if not chunk_ids:
            return []
        with self._driver.session() as session:
            result = session.run(
                """
                UNWIND $chunk_ids AS chunk_id
                MATCH (c:Chunk {id: chunk_id})
                RETURN c
                """,
                chunk_ids=chunk_ids,
            )
            return [ChunkRecord.model_validate(dict(record["c"])) for record in result]

    def search_entities(self, query: str, limit: int = 5) -> list[EntityRecord]:
        """Search canonical names using case-insensitive substring containment."""

        lowered_query = query.lower()
        with self._driver.session() as session:
            result = session.run(
                """
                CALL {
                    MATCH (e:Entity)
                    WHERE toLower(e.canonical_name) CONTAINS $query
                       OR $query CONTAINS toLower(e.canonical_name)
                    RETURN e
                    UNION
                    MATCH (e:CanonicalEntity {schema_version: 2})
                    WHERE toLower(e.canonical_name) CONTAINS $query
                       OR $query CONTAINS toLower(e.canonical_name)
                       OR any(alias IN coalesce(e.aliases, []) WHERE toLower(alias) CONTAINS $query)
                    RETURN e
                }
                RETURN e
                ORDER BY e.confidence DESC, e.canonical_name ASC
                LIMIT $limit
                """,
                query=lowered_query,
                limit=limit,
            )
            return [EntityRecord.model_validate(dict(record["e"])) for record in result]

    def claims_for_entities(self, entity_ids: list[str], limit: int = 10) -> list[ClaimRecord]:
        """Return distinct claims connected to entities through ABOUT edges."""

        if not entity_ids:
            return []
        with self._driver.session() as session:
            result = session.run(
                """
                UNWIND $entity_ids AS entity_id
                MATCH (c:Claim)-[rel:ABOUT]->(e {id: entity_id})
                WHERE e:Entity OR e:CanonicalEntity
                RETURN DISTINCT c
                ORDER BY c.confidence DESC, c.id ASC
                LIMIT $limit
                """,
                entity_ids=entity_ids,
                limit=limit,
            )
            return [ClaimRecord.model_validate(dict(record["c"])) for record in result]

    def publish_v2(self, payload: dict) -> None:
        """Publish accepted v2 nodes and fixed relationship types idempotently."""

        with self._driver.session() as session:
            session.run(
                """
                MERGE (g:GraphSpace {id: $graph.id}) SET g += $graph
                MERGE (r:ExtractionRun {id: $run.id}) SET r += $run
                MERGE (g)-[:HAS_RUN]->(r)
                MERGE (d:SourceDocument {id: $document.id}) SET d += $document
                MERGE (g)-[:HAS_SOURCE]->(d)
                MERGE (v:SourceVersion {id: $version.id}) SET v += $version
                MERGE (d)-[:HAS_VERSION]->(v)
                MERGE (r)-[:PROCESSED]->(v)
                """,
                graph=payload["graph"],
                run=payload["run"],
                document=payload["document"],
                version=payload["version"],
            ).consume()
            for key, label in (
                ("segments", "SourceSegment"),
                ("chunks", "SourceChunk"),
                ("entities", "CanonicalEntity"),
                ("claims", "Claim"),
                ("evidence", "EvidenceSpan"),
                ("contexts", "Context"),
                ("assertions", "Assertion"),
            ):
                rows = payload.get(key, [])
                if rows:
                    session.run(
                        f"UNWIND $rows AS row MERGE (n:{label} {{id: row.id}}) SET n += row",
                        rows=rows,
                    ).consume()
            if payload.get("relation_types"):
                session.run(
                    """
                    UNWIND $rows AS row
                    MERGE (n:RelationType {
                        graph_id: row.graph_id,
                        id: row.id,
                        taxonomy_version: row.taxonomy_version
                    })
                    SET n += row
                    """,
                    rows=payload["relation_types"],
                ).consume()
            relationship_queries = (
                (
                    "segments",
                    "MATCH (v:SourceVersion {id: row.version_id}), (s:SourceSegment {id: row.id}) MERGE (s)-[:PART_OF]->(v)",
                ),
                (
                    "chunks",
                    "MATCH (s:SourceSegment {id: row.segment_id}), (c:SourceChunk {id: row.id}) MERGE (c)-[:PART_OF]->(s)",
                ),
                (
                    "mentions",
                    "MATCH (c:SourceChunk {id: row.chunk_id}), (e:CanonicalEntity {id: row.entity_id}) MERGE (c)-[m:MENTIONS {id: row.id}]->(e) SET m += row",
                ),
                (
                    "evidence",
                    "MATCH (e:EvidenceSpan {id: row.id}), (s:SourceSegment {id: row.segment_id}) MERGE (e)-[:PART_OF]->(s)",
                ),
                (
                    "claim_evidence",
                    "MATCH (c:Claim {id: row.claim_id}), (e:EvidenceSpan {id: row.evidence_id}) MERGE (c)-[:EVIDENCED_BY]->(e)",
                ),
                (
                    "claim_subjects",
                    "MATCH (c:Claim {id: row.claim_id}), (e:CanonicalEntity {id: row.entity_id}) MERGE (c)-[:ABOUT]->(e)",
                ),
                (
                    "claim_mentions",
                    "MATCH (c:Claim {id: row.claim_id}), (e:CanonicalEntity {id: row.entity_id}) MERGE (c)-[:MENTIONS]->(e)",
                ),
                (
                    "claim_contexts",
                    "MATCH (c:Claim {id: row.claim_id}), (x:Context {id: row.context_id}) MERGE (c)-[:IN_CONTEXT]->(x)",
                ),
                (
                    "contexts",
                    "MATCH (x:Context {id: row.id}), (v:SourceVersion {id: row.version_id}) MERGE (x)-[:SCOPED_TO]->(v)",
                ),
                (
                    "assertion_links",
                    "MATCH (a:Assertion {id: row.assertion_id}), (s:CanonicalEntity {id: row.source_id}), (o:CanonicalEntity {id: row.target_id}), (t:RelationType {id: row.relation_type_id, taxonomy_version: row.taxonomy_version, graph_id: row.graph_id}), (c:Claim {id: row.claim_id}) MERGE (a)-[:SUBJECT]->(s) MERGE (a)-[:OBJECT]->(o) MERGE (a)-[:USES_RELATION]->(t) MERGE (a)-[:SUPPORTED_BY]->(c)",
                ),
            )
            for key, query in relationship_queries:
                rows = payload.get(key, [])
                if rows:
                    session.run(f"UNWIND $rows AS row {query}", rows=rows).consume()

    def assertions_for_entities(self, entity_ids: list[str], limit: int = 10) -> list[str]:
        """Traverse curated assertion nodes and include their evidence context."""

        if not entity_ids:
            return []
        with self._driver.session() as session:
            rows = session.run(
                """
                UNWIND $entity_ids AS entity_id
                MATCH (focus:CanonicalEntity {id: entity_id})
                MATCH (a:Assertion)-[:SUBJECT]->(subject:CanonicalEntity)
                MATCH (a)-[:OBJECT]->(object:CanonicalEntity)
                WHERE focus = subject OR focus = object
                MATCH (a)-[:USES_RELATION]->(relation:RelationType)
                MATCH (a)-[:SUPPORTED_BY]->(claim:Claim)-[:EVIDENCED_BY]->(evidence:EvidenceSpan)
                OPTIONAL MATCH (claim)-[:IN_CONTEXT]->(context:Context)
                RETURN DISTINCT subject.canonical_name AS subject,
                       relation.id AS relation,
                       object.canonical_name AS object,
                       claim.text AS claim,
                       evidence.page AS page,
                       coalesce(context.world_scope, 'UNKNOWN') AS world_scope
                ORDER BY a.confidence DESC, claim.id
                LIMIT $limit
                """,
                entity_ids=entity_ids,
                limit=limit,
            )
            return [
                f"{row['subject']} {row['relation']} {row['object']} "
                f"(page {row['page']}, {row['world_scope']}): {row['claim']}"
                for row in rows
            ]

    def close(self) -> None:
        """Close the shared Neo4j driver and its connection pool."""

        self._driver.close()
