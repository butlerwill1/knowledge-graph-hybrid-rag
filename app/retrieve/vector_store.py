"""Store chunk vectors in JSON and rank them with cosine similarity."""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Protocol

from app.models.schemas import ChunkRecord


class TextEmbedder(Protocol):
    """Contract for replaceable deterministic or model-backed text embedders."""

    name: str
    dimensions: int

    def embed(self, text: str) -> list[float]:
        """Return a fixed-size vector for text."""
        ...


class DeterministicHashEmbedder:
    """Provide a reproducible local bag-of-words baseline using BLAKE2 hashes."""

    name = "blake2b-bow-v1"

    def __init__(self, dimensions: int = 256) -> None:
        """Set the fixed output dimensionality."""

        self.dimensions = dimensions

    def embed(self, text: str) -> list[float]:
        """Create a normalised vector that is stable across Python processes."""

        vector = [0.0] * self.dimensions
        for token in re.findall(r"\w+", text.lower()):
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            index = int.from_bytes(digest, "big") % self.dimensions
            vector[index] += 1.0
        norm = math.sqrt(sum(value * value for value in vector))
        return vector if norm == 0 else [value / norm for value in vector]


class FileVectorStore:
    """Persist simple hashed chunk vectors in a local JSON file."""

    def __init__(self, store_path: Path, dimensions: int = 256, embedder: TextEmbedder | None = None) -> None:
        """Load an existing store or initialise an empty in-memory record map."""

        self.store_path = store_path
        self.embedder = embedder or DeterministicHashEmbedder(dimensions)
        self.dimensions = self.embedder.dimensions
        self.records: dict[str, dict[str, object]] = {}
        self._load()

    def add_chunks(self, chunks: list[ChunkRecord]) -> None:
        """Embed and upsert chunks by ID, then persist the complete store."""

        for chunk in chunks:
            self.records[chunk.id] = {
                "chunk": chunk.model_dump(mode="json"),
                "embedding": self.embedder.embed(chunk.text),
                "embedding_model": self.embedder.name,
            }
        self._persist()

    def search(self, query: str, limit: int = 5) -> list[tuple[ChunkRecord, float]]:
        """Rank stored chunks by cosine similarity to the query vector."""

        query_embedding = self.embedder.embed(query)
        scored: list[tuple[ChunkRecord, float]] = []
        for record in self.records.values():
            score = self._cosine_similarity(query_embedding, record["embedding"])
            chunk = ChunkRecord.model_validate(record["chunk"])
            scored.append((chunk, score))
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:limit]

    def _cosine_similarity(self, left: list[float], right: object) -> float:
        """Return a dot product for normalised vectors, or zero for invalid data."""

        if not isinstance(right, list):
            return 0.0
        return sum(left_value * float(right_value) for left_value, right_value in zip(left, right, strict=False))

    def _load(self) -> None:
        """Load records from disk when the configured store already exists."""

        if not self.store_path.exists():
            return
        self.records = json.loads(self.store_path.read_text(encoding="utf-8"))
        changed = False
        for record in self.records.values():
            if record.get("embedding_model") != self.embedder.name:
                chunk = ChunkRecord.model_validate(record["chunk"])
                record["embedding"] = self.embedder.embed(chunk.text)
                record["embedding_model"] = self.embedder.name
                changed = True
        if changed:
            self._persist()

    def _persist(self) -> None:
        """Rewrite the JSON store with the current in-memory records."""

        self.store_path.write_text(json.dumps(self.records, indent=2), encoding="utf-8")
