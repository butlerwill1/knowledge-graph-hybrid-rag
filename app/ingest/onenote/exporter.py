from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import Any

from app.ingest.onenote.asset_downloader import AssetDownloader
from app.ingest.onenote.extractor import OneNoteExtractor
from app.ingest.common.filesystem import ExportPathPlanner
from app.ingest.onenote.graph_client import GraphApiError, GraphClient
from app.ingest.onenote.html_parser import OneNoteHtmlParser
from app.ingest.onenote.markdown_converter import MarkdownConverter
from app.ingest.onenote.models import NotebookNode, PageNode, SectionGroupNode, SectionNode
from app.ingest.onenote.writer import ExportWriter


LOGGER = logging.getLogger(__name__)


class OneNoteKnowledgeExporter:
    def __init__(
        self,
        graph_client: GraphClient,
        *,
        output_root: Path,
        overwrite: bool,
    ) -> None:
        self._graph_client = graph_client
        self._extractor = OneNoteExtractor(graph_client)
        self._path_planner = ExportPathPlanner(output_root)
        self._html_parser = OneNoteHtmlParser()
        self._asset_downloader = AssetDownloader(graph_client)
        self._markdown_converter = MarkdownConverter()
        self._writer = ExportWriter(overwrite=overwrite)

    def export(
        self,
        *,
        notebook_name: str | None = None,
        max_pages: int | None = None,
        workers: int = 1,
        resume: bool = False,
    ) -> dict[str, int]:
        notebooks = self._extractor.extract(
            notebook_name=notebook_name,
            max_pages=max_pages,
        )
        page_locations = self._path_planner.assign_paths(notebooks)
        pages = list(self._iter_pages(notebooks))
        link_index = self._markdown_converter.build_link_index(page_locations, pages)
        pending_pages = [page for page in pages if not resume or not self._is_exported(page)]

        if resume:
            LOGGER.info(
                "Resuming export with %s of %s pages remaining.",
                len(pending_pages),
                len(pages),
            )

        if workers == 1:
            results = [
                self._export_page_safely(page, link_index) for page in pending_pages
            ]
        else:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                results = list(
                    executor.map(
                        lambda page: self._export_page_safely(page, link_index),
                        pending_pages,
                    )
                )

        exported_assets = sum(assets for assets, _ in results)
        failed_pages = sum(failed for _, failed in results)
        summary = {
            "notebooks": len(notebooks),
            "pages": len(pages),
            "assets": exported_assets,
            "failed_pages": failed_pages,
        }
        LOGGER.info("Export complete: %s", summary)
        return summary

    def _export_page_safely(
        self,
        page: PageNode,
        link_index: dict[str, Path],
    ) -> tuple[int, int]:
        try:
            return self._export_page(page, link_index), 0
        except GraphApiError as exc:
            if exc.status_code != 404:
                raise
            LOGGER.warning(
                "Skipping unavailable page '%s' (%s): %s",
                page.title,
                page.id,
                exc,
            )
            return 0, 1

    def _export_page(self, page: PageNode, link_index: dict[str, Path]) -> int:
        html = self._graph_client.get_page_content(page.id)
        soup = self._html_parser.parse(html)
        asset_references = self._html_parser.find_asset_references(soup)

        downloaded_assets = []
        if page.output_assets_dir is not None:
            downloaded_assets = self._asset_downloader.download_assets(
                soup,
                asset_references,
                page.output_assets_dir,
            )
        page.exported_assets = downloaded_assets

        markdown = self._markdown_converter.convert(soup, page=page, link_index=link_index)
        metadata = self._build_metadata(page)
        self._writer.write_page(page, markdown, metadata)

        LOGGER.info(
            "Exported page '%s' with %s assets to %s.",
            page.title,
            len(downloaded_assets),
            page.output_markdown_path,
        )
        return len(downloaded_assets)

    @staticmethod
    def _is_exported(page: PageNode) -> bool:
        return bool(
            page.output_markdown_path
            and page.output_metadata_path
            and page.output_markdown_path.exists()
            and page.output_metadata_path.exists()
        )

    def _build_metadata(self, page: PageNode) -> dict[str, Any]:
        return {
            "page_id": page.id,
            "page_title": page.title,
            "created_date": page.created_date,
            "last_modified_date": page.last_modified_date,
            "notebook_name": page.notebook_name,
            "section_name": page.section_name,
            "section_group_path": list(page.section_group_path),
            "page_level": page.level,
            "page_order": page.order,
            "links": asdict(page.links),
            "export_paths": {
                "markdown": str(page.output_markdown_path) if page.output_markdown_path else None,
                "metadata": str(page.output_metadata_path) if page.output_metadata_path else None,
                "assets_dir": str(page.output_assets_dir) if page.output_assets_dir else None,
            },
            "assets": [asdict(asset) for asset in page.exported_assets],
        }

    @staticmethod
    def _iter_pages(notebooks: list[NotebookNode]) -> list[PageNode]:
        pages: list[PageNode] = []
        for notebook in notebooks:
            for section in notebook.sections:
                pages.extend(section.pages)
            for section_group in notebook.section_groups:
                pages.extend(OneNoteKnowledgeExporter._iter_section_group_pages(section_group))
        return pages

    @staticmethod
    def _iter_section_group_pages(section_group: SectionGroupNode) -> list[PageNode]:
        pages: list[PageNode] = []
        for section in section_group.sections:
            pages.extend(section.pages)
        for child_group in section_group.section_groups:
            pages.extend(OneNoteKnowledgeExporter._iter_section_group_pages(child_group))
        return pages
