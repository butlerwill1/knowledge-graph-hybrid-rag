import json
from pathlib import Path

from app.ingest.onenote.models import PageLinks, PageNode
from app.ingest.onenote.writer import ExportWriter


def test_write_page_persists_markdown_and_metadata(tmp_path: Path) -> None:
    page = PageNode(
        id="page-1",
        title="Example",
        created_date=None,
        last_modified_date=None,
        level=None,
        order=None,
        links=PageLinks(),
        notebook_name="Notebook",
        section_name="Section",
        output_markdown_path=tmp_path / "Example.md",
        output_metadata_path=tmp_path / "Example.metadata.json",
    )
    writer = ExportWriter(overwrite=True)

    writer.write_page(page, "# Example\n", {"page_id": "page-1"})

    assert page.output_markdown_path.read_text(encoding="utf-8") == "# Example\n"
    assert json.loads(page.output_metadata_path.read_text(encoding="utf-8")) == {
        "page_id": "page-1"
    }
