"""Source parsing and deterministic chunking adapters for PDF and text inputs."""

from __future__ import annotations

import mimetypes
import re
from dataclasses import dataclass
from pathlib import Path

from app.pipeline_v2.ids import stable_id


@dataclass(frozen=True)
class SourcePage:
    """One page-like source segment before persistence."""

    page_number: int
    text: str
    extraction_status: str


@dataclass(frozen=True)
class SourceChunk:
    """One stable extraction unit with source-relative offsets and context."""

    id: str
    segment_id: str
    ordinal: int
    page_number: int
    text: str
    char_start: int
    char_end: int
    context_before: str = ""
    context_after: str = ""
    section: str = "Body"


class PDFTextSourceAdapter:
    """Parse UTF-8 text and PDF text layers while detecting likely scanned pages."""

    def __init__(self, scan_text_threshold: int = 50) -> None:
        """Set the non-whitespace character threshold used for scan detection."""

        self.scan_text_threshold = scan_text_threshold

    def media_type(self, path: Path) -> str:
        """Return a stable media type for supported file extensions."""

        return mimetypes.guess_type(path.name)[0] or "application/octet-stream"

    def parse(self, path: Path) -> list[SourcePage]:
        """Extract source pages and mark sparse PDF pages as needing OCR."""

        suffix = path.suffix.casefold()
        if suffix == ".txt":
            return [SourcePage(page_number=1, text=path.read_text(encoding="utf-8"), extraction_status="TEXT")]
        if suffix != ".pdf":
            raise ValueError(f"Unsupported source type: {suffix}")

        import fitz  # type: ignore

        with fitz.open(path) as document:
            pages = []
            for index, page in enumerate(document):
                text = page.get_text("text")
                visible_chars = len(re.sub(r"\s+", "", text))
                status = "TEXT" if visible_chars >= self.scan_text_threshold else "NEEDS_OCR"
                pages.append(SourcePage(page_number=index + 1, text=text, extraction_status=status))
            return pages


class StableChunker:
    """Build page-scoped chunks whose IDs and offsets survive identical reruns."""

    def __init__(self, target_chars: int = 1200, context_chars: int = 2000) -> None:
        """Configure chunk and adjacent-context bounds."""

        self.target_chars = target_chars
        self.context_chars = context_chars

    def chunk_segment(self, version_id: str, segment_id: str, page: SourcePage) -> list[SourceChunk]:
        """Group paragraphs without crossing page boundaries or extracting scans."""

        if page.extraction_status != "TEXT" or not page.text.strip():
            return []
        spans = [
            (match.start(), match.end(), match.group().strip())
            for match in re.finditer(r"\S(?:.*?\S)?(?=\n\s*\n|\Z)", page.text, re.DOTALL)
        ]
        groups: list[tuple[int, int, str]] = []
        current_start: int | None = None
        current_end = 0
        parts: list[str] = []
        for start, end, paragraph in spans:
            candidate = "\n\n".join([*parts, paragraph])
            if parts and len(candidate) > self.target_chars:
                groups.append((current_start or 0, current_end, "\n\n".join(parts)))
                current_start, parts = start, [paragraph]
            else:
                current_start = start if current_start is None else current_start
                parts.append(paragraph)
            current_end = end
        if parts:
            groups.append((current_start or 0, current_end, "\n\n".join(parts)))

        chunks = [
            SourceChunk(
                id=stable_id("v2chunk", version_id, page.page_number, ordinal, start, end, text),
                segment_id=segment_id,
                ordinal=ordinal,
                page_number=page.page_number,
                text=text,
                char_start=start,
                char_end=end,
            )
            for ordinal, (start, end, text) in enumerate(groups)
        ]
        return [
            SourceChunk(
                **{
                    **chunk.__dict__,
                    "context_before": chunks[index - 1].text[-self.context_chars :] if index else "",
                    "context_after": chunks[index + 1].text[: self.context_chars] if index + 1 < len(chunks) else "",
                }
            )
            for index, chunk in enumerate(chunks)
        ]
