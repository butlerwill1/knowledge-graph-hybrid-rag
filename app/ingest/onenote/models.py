from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class PageLinks:
    web_url: str | None = None
    client_url: str | None = None


@dataclass(slots=True)
class DownloadedAsset:
    original_url: str
    relative_path: str
    content_type: str | None
    size_bytes: int
    filename: str


@dataclass(slots=True)
class PageNode:
    id: str
    title: str
    created_date: str | None
    last_modified_date: str | None
    level: int | None
    order: int | None
    links: PageLinks
    notebook_name: str
    section_name: str
    section_group_path: tuple[str, ...] = ()
    output_markdown_path: Path | None = None
    output_metadata_path: Path | None = None
    output_assets_dir: Path | None = None
    exported_assets: list[DownloadedAsset] = field(default_factory=list)

    @property
    def title_or_fallback(self) -> str:
        return self.title.strip() or f"page-{self.id[:8]}"


@dataclass(slots=True)
class SectionNode:
    id: str
    name: str
    pages: list[PageNode] = field(default_factory=list)


@dataclass(slots=True)
class SectionGroupNode:
    id: str
    name: str
    sections: list[SectionNode] = field(default_factory=list)
    section_groups: list["SectionGroupNode"] = field(default_factory=list)


@dataclass(slots=True)
class NotebookNode:
    id: str
    name: str
    sections: list[SectionNode] = field(default_factory=list)
    section_groups: list[SectionGroupNode] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class PageLocation:
    page_id: str
    markdown_path: Path
    page_title: str

