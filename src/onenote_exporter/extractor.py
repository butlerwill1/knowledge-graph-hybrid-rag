from __future__ import annotations

import logging
from typing import Any

from onenote_exporter.graph_client import GraphClient
from onenote_exporter.models import NotebookNode, PageLinks, PageNode, SectionGroupNode, SectionNode


LOGGER = logging.getLogger(__name__)


class OneNoteExtractor:
    def __init__(self, graph_client: GraphClient) -> None:
        self._graph_client = graph_client

    def extract(self) -> list[NotebookNode]:
        notebooks: list[NotebookNode] = []

        for notebook_data in self._graph_client.list_notebooks():
            notebook = NotebookNode(
                id=notebook_data["id"],
                name=self._display_name(notebook_data),
            )
            notebook.sections = [
                self._build_section(notebook.name, (), section_data)
                for section_data in self._graph_client.list_sections_for_notebook(notebook.id)
            ]
            notebook.section_groups = [
                self._build_section_group(notebook.name, (), section_group_data)
                for section_group_data in self._graph_client.list_section_groups_for_notebook(
                    notebook.id
                )
            ]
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
        section_group.sections = [
            self._build_section(notebook_name, next_path, section_data)
            for section_data in self._graph_client.list_sections_for_section_group(section_group.id)
        ]
        section_group.section_groups = [
            self._build_section_group(notebook_name, next_path, child_group_data)
            for child_group_data in self._graph_client.list_child_section_groups(section_group.id)
        ]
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
        section.pages = [
            self._build_page(notebook_name, section.name, section_group_path, page_data)
            for page_data in self._graph_client.list_pages_for_section(section.id)
        ]
        LOGGER.info(
            "Discovered section '%s' in notebook '%s' with %s pages.",
            section.name,
            notebook_name,
            len(section.pages),
        )
        return section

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
