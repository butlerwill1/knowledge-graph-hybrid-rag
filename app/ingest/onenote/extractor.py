from __future__ import annotations

import logging
from typing import Any

from app.ingest.onenote.graph_client import GraphApiError, GraphClient
from app.ingest.onenote.models import NotebookNode, PageLinks, PageNode, SectionGroupNode, SectionNode


LOGGER = logging.getLogger(__name__)


class OneNoteExtractor:
    def __init__(self, graph_client: GraphClient) -> None:
        self._graph_client = graph_client
        self._remaining_pages: int | None = None

    def extract(
        self,
        *,
        notebook_name: str | None = None,
        max_pages: int | None = None,
    ) -> list[NotebookNode]:
        self._remaining_pages = max_pages
        notebooks: list[NotebookNode] = []
        notebook_items = self._graph_client.list_notebooks()

        if notebook_name is not None:
            notebook_items = [
                item
                for item in notebook_items
                if self._display_name(item).casefold() == notebook_name.casefold()
            ]
            if not notebook_items:
                raise ValueError(f"OneNote notebook not found: {notebook_name}")

        for notebook_data in notebook_items:
            notebook = NotebookNode(
                id=notebook_data["id"],
                name=self._display_name(notebook_data),
            )
            for section_data in self._graph_client.list_sections_for_notebook(notebook.id):
                if self._page_limit_reached():
                    break
                notebook.sections.append(self._build_section(notebook.name, (), section_data))

            if not self._page_limit_reached():
                for section_group_data in self._graph_client.list_section_groups_for_notebook(
                    notebook.id
                ):
                    if self._page_limit_reached():
                        break
                    notebook.section_groups.append(
                        self._build_section_group(notebook.name, (), section_group_data)
                    )
            notebooks.append(notebook)
            LOGGER.info(
                "Discovered notebook '%s' with %s root sections and %s root section groups.",
                notebook.name,
                len(notebook.sections),
                len(notebook.section_groups),
            )

        return notebooks

    def _build_section_group(
        self,
        notebook_name: str,
        parent_path: tuple[str, ...],
        section_group_data: dict[str, Any],
    ) -> SectionGroupNode:
        section_group = SectionGroupNode(
            id=section_group_data["id"],
            name=self._display_name(section_group_data),
        )
        next_path = parent_path + (section_group.name,)
        for section_data in self._graph_client.list_sections_for_section_group(section_group.id):
            if self._page_limit_reached():
                break
            section_group.sections.append(
                self._build_section(notebook_name, next_path, section_data)
            )

        if not self._page_limit_reached():
            for child_group_data in self._graph_client.list_child_section_groups(section_group.id):
                if self._page_limit_reached():
                    break
                section_group.section_groups.append(
                    self._build_section_group(notebook_name, next_path, child_group_data)
                )
        return section_group

    def _build_section(
        self,
        notebook_name: str,
        section_group_path: tuple[str, ...],
        section_data: dict[str, Any],
    ) -> SectionNode:
        section = SectionNode(
            id=section_data["id"],
            name=self._display_name(section_data),
        )
        try:
            page_items = self._graph_client.list_pages_for_section(section.id)
        except GraphApiError as exc:
            if "Encrypted sections are not accessible" not in str(exc):
                raise
            LOGGER.warning(
                "Skipping encrypted section '%s' in notebook '%s'.",
                section.name,
                notebook_name,
            )
            return section
        if self._remaining_pages is not None:
            page_items = page_items[: self._remaining_pages]
        section.pages = [
            self._build_page(notebook_name, section.name, section_group_path, page_data)
            for page_data in page_items
        ]
        if self._remaining_pages is not None:
            self._remaining_pages -= len(section.pages)
        LOGGER.info(
            "Discovered section '%s' in notebook '%s' with %s pages.",
            section.name,
            notebook_name,
            len(section.pages),
        )
        return section

    def _page_limit_reached(self) -> bool:
        return self._remaining_pages is not None and self._remaining_pages <= 0

    @staticmethod
    def _build_page(
        notebook_name: str,
        section_name: str,
        section_group_path: tuple[str, ...],
        page_data: dict[str, Any],
    ) -> PageNode:
        links = page_data.get("links", {})
        client_url = ((links.get("oneNoteClientUrl") or {}).get("href")) if links else None
        web_url = ((links.get("oneNoteWebUrl") or {}).get("href")) if links else None

        return PageNode(
            id=page_data["id"],
            title=(page_data.get("title") or "").strip() or "Untitled",
            created_date=page_data.get("createdDateTime"),
            last_modified_date=page_data.get("lastModifiedDateTime"),
            level=page_data.get("level"),
            order=page_data.get("order"),
            links=PageLinks(web_url=web_url, client_url=client_url),
            notebook_name=notebook_name,
            section_name=section_name,
            section_group_path=section_group_path,
        )

    @staticmethod
    def _display_name(item: dict[str, Any]) -> str:
        return (item.get("displayName") or item.get("name") or "Untitled").strip() or "Untitled"
