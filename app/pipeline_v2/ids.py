"""Create deterministic identifiers for rerun-safe pipeline records."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any


def stable_id(prefix: str, *parts: object) -> str:
    """Hash canonical JSON parts into a compact stable identifier."""

    encoded = json.dumps(parts, ensure_ascii=True, separators=(",", ":"), sort_keys=True, default=str)
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:32]
    return f"{prefix}-{digest}"


def file_checksum(path: Path) -> str:
    """Return the SHA-256 checksum of a source file without loading it all at once."""

    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalise_key(value: str) -> str:
    """Normalise a name for exact canonical and alias comparison."""

    return re.sub(r"\s+", " ", value).strip().casefold()


def config_fingerprint(value: dict[str, Any]) -> str:
    """Identify the material configuration used to produce candidates."""

    return stable_id("cfg", value)
