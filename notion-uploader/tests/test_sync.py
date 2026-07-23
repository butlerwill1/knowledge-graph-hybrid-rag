import json
from pathlib import Path
from unittest.mock import Mock

from notion_uploader.sync import (
    ImageReference,
    MarkdownToNotion,
    NotionDirectorySync,
)


def test_markdown_parser_preserves_image_position_and_formatting(tmp_path: Path):
    assets = tmp_path / "Note.assets"
    assets.mkdir()
    image = assets / "image-01.png"
    image.write_bytes(b"image")
    note = tmp_path / "Note.md"
    note.write_text(
        "# Note\n\n## Summary\n\nA **bold** idea.\n\n"
        "![A useful diagram](<Note.assets/image-01.png>)\n\n- Final point\n",
        encoding="utf-8",
    )

    items = MarkdownToNotion(tmp_path).parse(note)

    assert items[0]["type"] == "heading_2"
    assert items[1]["paragraph"]["rich_text"][1]["annotations"]["bold"] is True
    assert isinstance(items[2], ImageReference)
    assert items[2].path == image.resolve()
    assert items[3]["type"] == "bulleted_list_item"


def test_markdown_parser_converts_checklists_to_notion_todos(tmp_path: Path):
    note = tmp_path / "London.md"
    note.write_text(
        "# London\n\n- [ ] Visit a museum\n- [x] Booked activity\n",
        encoding="utf-8",
    )

    items = MarkdownToNotion(tmp_path).parse(note)

    assert items[0]["type"] == "to_do"
    assert items[0]["to_do"]["checked"] is False
    assert items[1]["type"] == "to_do"
    assert items[1]["to_do"]["checked"] is True


def test_plan_is_idempotent_when_manifest_fingerprint_matches(tmp_path: Path):
    note = tmp_path / "Note.md"
    note.write_text("# Note\n\nContent\n", encoding="utf-8")
    state_path = tmp_path / "state.json"
    client = Mock()
    sync = NotionDirectorySync(
        client,
        source_dir=tmp_path,
        parent_page_id="parent",
        state_path=state_path,
        section_title="Psychology",
    )
    fingerprint = sync._fingerprint(note)
    state_path.write_text(
        json.dumps(
            {
                "version": 1,
                "section_page_id": "section",
                "pages": {
                    "Note.md": {"page_id": "page", "fingerprint": fingerprint}
                },
            }
        ),
        encoding="utf-8",
    )

    plan = sync.plan()

    assert plan.create_section is False
    assert plan.unchanged_notes == ("Note",)
    assert plan.create_notes == ()
    assert plan.update_notes == ()
    assert plan.image_references == 0


def test_apply_uploads_local_image_and_records_page_id(tmp_path: Path):
    assets = tmp_path / "Note.assets"
    assets.mkdir()
    image = assets / "image.png"
    image.write_bytes(b"image")
    note = tmp_path / "Note.md"
    note.write_text(
        "# Note\n\nBefore\n\n![Diagram](<Note.assets/image.png>)\n",
        encoding="utf-8",
    )
    state_path = tmp_path / "state.json"
    client = Mock()
    client.create_child_page.side_effect = [{"id": "section"}, {"id": "note"}]
    client.upload_file.return_value = "upload"
    sync = NotionDirectorySync(
        client,
        source_dir=tmp_path,
        parent_page_id="parent",
        state_path=state_path,
        section_title="Psychology",
    )

    sync.apply()

    client.upload_file.assert_called_once_with(image.resolve())
    blocks = client.append_blocks.call_args.args[1]
    assert blocks[1]["image"]["file_upload"]["id"] == "upload"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["section_page_id"] == "section"
    assert state["pages"]["Note.md"]["page_id"] == "note"


def test_plan_reports_images_that_will_be_uploaded(tmp_path: Path):
    assets = tmp_path / "Note.assets"
    assets.mkdir()
    image = assets / "image.png"
    image.write_bytes(b"123456")
    (tmp_path / "Note.md").write_text(
        "# Note\n\n![Diagram](<Note.assets/image.png>)\n", encoding="utf-8"
    )
    sync = NotionDirectorySync(
        Mock(),
        source_dir=tmp_path,
        parent_page_id="parent",
        state_path=tmp_path / "state.json",
    )

    plan = sync.plan()

    assert plan.image_references == 1
    assert plan.image_bytes == 6
    assert plan.largest_image_bytes == 6
