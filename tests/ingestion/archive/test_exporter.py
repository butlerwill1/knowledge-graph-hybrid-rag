from unittest.mock import Mock

from app.ingest.onenote.exporter import OneNoteKnowledgeExporter
from app.ingest.onenote.graph_client import GraphApiError
from app.ingest.onenote.models import PageLinks, PageNode


def test_unavailable_page_is_skipped(tmp_path):
    graph_client = Mock()
    graph_client.get_page_content.side_effect = GraphApiError(
        "page no longer exists",
        status_code=404,
    )
    exporter = OneNoteKnowledgeExporter(
        graph_client,
        output_root=tmp_path,
        overwrite=False,
    )
    page = PageNode(
        id="missing-page",
        title="Missing page",
        created_date=None,
        last_modified_date=None,
        level=None,
        order=None,
        links=PageLinks(),
        notebook_name="Personal (Web)",
        section_name="Legacy",
    )

    result = exporter._export_page_safely(page, {})

    assert result == (0, 1)
