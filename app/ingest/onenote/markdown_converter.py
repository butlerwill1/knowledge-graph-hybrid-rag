from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from bs4 import BeautifulSoup
from markdownify import markdownify as html_to_markdown

from app.ingest.onenote.models import PageLocation, PageNode


def _normalise_link_key(value: str) -> str:
    parsed = urlparse(unquote(value))
    path = parsed.path.rstrip("/")
    query = "&".join(
        f"{key}={','.join(values)}" for key, values in sorted(parse_qs(parsed.query).items())
    )
    base = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{path}"
    if query:
        return f"{base}?{query}"
    return base


def _extract_page_id_from_url(value: str) -> str | None:
    parsed = urlparse(value)
    query = parse_qs(parsed.query)
    for key in ("page-id", "pageId", "id"):
        values = query.get(key)
        if values:
            return values[0]

    segments = [segment for segment in parsed.path.split("/") if segment]
    if "pages" in segments:
        index = segments.index("pages")
        if index + 1 < len(segments):
            return segments[index + 1]
    return None


class MarkdownConverter:
    def build_link_index(self, page_locations: dict[str, PageLocation], pages: list[PageNode]) -> dict[str, Path]:
        link_index: dict[str, Path] = {}

        for page in pages:
            if page.output_markdown_path is None:
                continue
            link_index[page.id] = page.output_markdown_path
            if page.links.web_url:
                link_index[_normalise_link_key(page.links.web_url)] = page.output_markdown_path
            if page.links.client_url:
                link_index[_normalise_link_key(page.links.client_url)] = page.output_markdown_path

        for page_id, location in page_locations.items():
            link_index[page_id] = location.markdown_path

        return link_index

    def convert(
        self,
        soup: BeautifulSoup,
        *,
        page: PageNode,
        link_index: dict[str, Path],
    ) -> str:
        self._rewrite_links(soup, page, link_index)
        self._strip_noise(soup)

        body = soup.body or soup
        markdown = html_to_markdown(
            str(body),
            heading_style="ATX",
            bullets="-",
            wrap=False,
        ).strip()
        markdown = self._clean_markdown(markdown)

        title_heading = f"# {page.title.strip() or 'Untitled'}"
        if not markdown.startswith("# "):
            markdown = f"{title_heading}\n\n{markdown}" if markdown else title_heading
        return markdown.strip() + "\n"

    def _rewrite_links(
        self,
        soup: BeautifulSoup,
        page: PageNode,
        link_index: dict[str, Path],
    ) -> None:
        if page.output_markdown_path is None:
            return

        current_dir = page.output_markdown_path.parent
        for anchor in soup.find_all("a"):
            href = anchor.get("href")
            if not href:
                continue

            target_path = self._resolve_link_target(href, link_index)
            if not target_path:
                continue

            anchor["href"] = Path(os.path.relpath(target_path, start=current_dir)).as_posix()

    def _resolve_link_target(self, href: str, link_index: dict[str, Path]) -> Path | None:
        direct_match = link_index.get(href)
        if direct_match:
            return direct_match

        normalised = _normalise_link_key(href)
        direct_match = link_index.get(normalised)
        if direct_match:
            return direct_match

        page_id = _extract_page_id_from_url(href)
        if page_id:
            return link_index.get(page_id)
        return None

    @staticmethod
    def _strip_noise(soup: BeautifulSoup) -> None:
        for tag_name in ("script", "style"):
            for tag in soup.find_all(tag_name):
                tag.decompose()

    @staticmethod
    def _clean_markdown(markdown: str) -> str:
        markdown = markdown.replace("\r\n", "\n")
        markdown = re.sub(r"\n{3,}", "\n\n", markdown)
        return markdown.strip()
