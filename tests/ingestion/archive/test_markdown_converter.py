from pathlib import Path

from bs4 import BeautifulSoup

from app.ingest.onenote.markdown_converter import MarkdownConverter
from app.ingest.onenote.models import PageLinks, PageLocation, PageNode


def test_convert_rewrites_internal_links_and_prepends_title() -> None:
    page = PageNode(
        id="page-1",
        title="Source Page",
        created_date=None,
        last_modified_date=None,
        level=None,
        order=None,
        links=PageLinks(
            web_url="https://www.onenote.com/hrd?section-id=section&page-id=page-1",
            client_url="onenote:https://d.docs.live.net/page-1",
        ),
        notebook_name="Notebook",
        section_name="Section",
        output_markdown_path=Path("knowledge/Notebook/Section/Source Page.md"),
    )
    target_page = PageNode(
        id="page-2",
        title="Target Page",
        created_date=None,
        last_modified_date=None,
        level=None,
        order=None,
        links=PageLinks(
            web_url="https://www.onenote.com/hrd?section-id=section&page-id=page-2",
            client_url="onenote:https://d.docs.live.net/page-2",
        ),
        notebook_name="Notebook",
        section_name="Section",
        output_markdown_path=Path("knowledge/Notebook/Section/Target Page.md"),
    )
    converter = MarkdownConverter()
    link_index = converter.build_link_index(
        {
            "page-1": PageLocation(
                page_id="page-1",
                markdown_path=page.output_markdown_path,
                page_title=page.title,
            ),
            "page-2": PageLocation(
                page_id="page-2",
                markdown_path=target_page.output_markdown_path,
                page_title=target_page.title,
            ),
        },
        [page, target_page],
    )

    soup = BeautifulSoup(
        '<html><body><p><a href="https://www.onenote.com/hrd?section-id=section&page-id=page-2">Related</a></p></body></html>',
        "html.parser",
    )
    markdown = converter.convert(soup, page=page, link_index=link_index)

    assert markdown.startswith("# Source Page")
    assert "[Related](Target Page.md)" in markdown
