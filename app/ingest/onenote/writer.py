from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.ingest.onenote.models import PageNode


class ExportWriter:
    def __init__(self, overwrite: bool) -> None:
        self._overwrite = overwrite

    def write_page(self, page: PageNode, markdown: str, metadata: dict[str, Any]) -> None:
        if page.output_markdown_path is None or page.output_metadata_path is None:
            raise ValueError("Page paths have not been assigned before writing output.")

        self._write_text(page.output_markdown_path, markdown)
        self._write_text(page.output_metadata_path, json.dumps(metadata, indent=2, sort_keys=True))

    def _write_text(self, path: Path, content: str) -> None:
        if path.exists() and not self._overwrite:
            raise FileExistsError(
                f"{path} already exists. Re-run with overwrite enabled to replace prior output."
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content + ("" if content.endswith("\n") else "\n"), encoding="utf-8")
