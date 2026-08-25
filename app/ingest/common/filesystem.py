from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

from app.ingest.onenote.models import NotebookNode, PageLocation, PageNode, SectionGroupNode, SectionNode


WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "COM1",
    "COM2",
    "COM3",
    "COM4",
    "COM5",
    "COM6",
    "COM7",
    "COM8",
    "COM9",
    "LPT1",
    "LPT2",
    "LPT3",
    "LPT4",
    "LPT5",
    "LPT6",
    "LPT7",
    "LPT8",
    "LPT9",
}


def sanitize_path_component(value: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1F]', "-", value).strip().rstrip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        cleaned = "untitled"
    if cleaned.upper() in WINDOWS_RESERVED_NAMES:
        cleaned = f"{cleaned}-item"
    return cleaned[:120]


class ExportPathPlanner:
    def __init__(self, output_root: Path) -> None:
        self._output_root = output_root
        self._used_components: dict[Path, set[str]] = defaultdict(set)

    def assign_paths(self, notebooks: Iterable[NotebookNode]) -> dict[str, PageLocation]:
        page_locations: dict[str, PageLocation] = {}
        for notebook in notebooks:
            notebook_dir = self._unique_child_path(
                self._output_root,
                sanitize_path_component(notebook.name),
            )
            for section in notebook.sections:
                self._assign_section_paths(notebook_dir, section, page_locations)
            for section_group in notebook.section_groups:
                self._assign_section_group_paths(notebook_dir, section_group, page_locations)
        return page_locations

    def _assign_section_group_paths(
        self,
        parent_dir: Path,
        section_group: SectionGroupNode,
        page_locations: dict[str, PageLocation],
    ) -> None:
        group_dir = self._unique_child_path(parent_dir, sanitize_path_component(section_group.name))
        for section in section_group.sections:
            self._assign_section_paths(group_dir, section, page_locations)
        for child_group in section_group.section_groups:
            self._assign_section_group_paths(group_dir, child_group, page_locations)

    def _assign_section_paths(
        self,
        parent_dir: Path,
        section: SectionNode,
        page_locations: dict[str, PageLocation],
    ) -> None:
        section_dir = self._unique_child_path(parent_dir, sanitize_path_component(section.name))
        for page in section.pages:
            base_name = sanitize_path_component(page.title_or_fallback)
            markdown_path = self._unique_file_path(section_dir, base_name, ".md")
            page.output_markdown_path = markdown_path
            page.output_metadata_path = markdown_path.with_suffix(".metadata.json")
            page.output_assets_dir = markdown_path.with_suffix(".assets")
            page_locations[page.id] = PageLocation(
                page_id=page.id,
                markdown_path=markdown_path,
                page_title=page.title,
            )

    def _unique_child_path(self, parent: Path, name: str) -> Path:
        used = self._used_components[parent]
        candidate = name
        counter = 2
        while candidate.lower() in used:
            candidate = f"{name}-{counter}"
            counter += 1
        used.add(candidate.lower())
        return parent / candidate

    def _unique_file_path(self, parent: Path, stem: str, suffix: str) -> Path:
        used = self._used_components[parent]
        candidate = f"{stem}{suffix}"
        counter = 2
        while candidate.lower() in used:
            candidate = f"{stem}-{counter}{suffix}"
            counter += 1
        used.add(candidate.lower())
        return parent / candidate
