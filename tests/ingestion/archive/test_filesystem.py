from pathlib import Path

from app.ingest.common.filesystem import ExportPathPlanner, sanitize_path_component
from app.ingest.onenote.models import NotebookNode, PageLinks, PageNode, SectionNode


def test_sanitize_path_component_handles_invalid_characters_and_reserved_names() -> None:
    assert sanitize_path_component('Project: <Alpha>?') == "Project- -Alpha--"
    assert sanitize_path_component("CON") == "CON-item"


def test_assign_paths_disambiguates_duplicate_page_names(tmp_path: Path) -> None:
    planner = ExportPathPlanner(tmp_path / "knowledge")
    section = SectionNode(
        id="section-1",
        name="Notes",
        pages=[
            PageNode(
                id="page-1",
                title="Daily Log",
                created_date=None,
                last_modified_date=None,
                level=None,
                order=None,
                links=PageLinks(),
                notebook_name="Notebook",
                section_name="Notes",
            ),
            PageNode(
                id="page-2",
                title="Daily Log",
                created_date=None,
                last_modified_date=None,
                level=None,
                order=None,
                links=PageLinks(),
                notebook_name="Notebook",
                section_name="Notes",
            ),
        ],
    )
    notebooks = [NotebookNode(id="notebook-1", name="Notebook", sections=[section])]

    locations = planner.assign_paths(notebooks)

    assert locations["page-1"].markdown_path.name == "Daily Log.md"
    assert locations["page-2"].markdown_path.name == "Daily Log-2.md"
