from __future__ import annotations

import json
from pathlib import Path

import yaml

from onenote_exporter.vault_builder import GDPVAL_PDF, KnowledgeVaultBuilder


def create_sources(root: Path) -> dict[str, Path]:
    cleaned = root / "cleaned-with-images" / "Personal (Web)" / "Tech Learning"
    cleaned.mkdir(parents=True)
    (cleaned / "Café (notes).md").write_text(
        "# Café notes\n\n![Image](<Café (notes).assets/image 1.png>)\n\n"
        "[Workbook](<Café (notes).assets/example (final).docx>)\n",
        encoding="utf-8",
    )
    clean_assets = cleaned / "Café (notes).assets"
    clean_assets.mkdir()
    (clean_assets / "image 1.png").write_bytes(b"image")

    raw = root / "knowledge" / "Personal (Web)" / "Tech Learning"
    raw.mkdir(parents=True)
    (raw / "Café (notes).assets").mkdir()
    (raw / "Café (notes).assets" / "example (final).docx").write_bytes(b"document")
    (raw / "Café (notes).metadata.json").write_text(
        json.dumps(
            {
                "page_id": "page-1",
                "notebook_name": "Personal (Web)",
                "section_name": "Tech Learning",
                "section_group_path": ["Courses"],
                "created_date": "2024-01-02T03:04:05Z",
                "last_modified_date": "2024-02-03T04:05:06Z",
            }
        ),
        encoding="utf-8",
    )

    chatgpt = root / "knowledge" / "ChatGPT"
    conversation = chatgpt / "conversations" / "2025" / "01"
    conversation.mkdir(parents=True)
    (conversation / "Conversation.md").write_text(
        "---\ntype: chatgpt-conversation\nconversation_id: chat-1\n"
        "source: chatgpt\n---\n\n![Screenshot](../../../assets/image.png)\n",
        encoding="utf-8",
    )
    (chatgpt / "assets").mkdir()
    (chatgpt / "assets" / "image.png").write_bytes(b"chat image")
    (chatgpt / "assets" / GDPVAL_PDF).write_bytes(b"oversized pdf")
    conversation_note = conversation / "Conversation.md"
    conversation_note.write_text(
        conversation_note.read_text(encoding="utf-8")
        + f"\n[GDPval](../../../assets/{GDPVAL_PDF})\n",
        encoding="utf-8",
    )
    (chatgpt / "archive.sqlite").write_bytes(b"exclude")
    (chatgpt / "attachment.zip").write_bytes(b"keep")

    topics = root / "knowledge" / "topics" / "databricks"
    topics.mkdir(parents=True)
    (topics / "Synthesis.md").write_text(
        "# Synthesis\n\n[Report](../../index/databricks-candidates.csv)\n",
        encoding="utf-8",
    )
    index = root / "knowledge" / "index"
    index.mkdir()
    (index / "databricks-candidates.csv").write_text("title\nExample\n", encoding="utf-8")
    (index / "chatgpt.sqlite").write_bytes(b"exclude")
    docs = root / "docs"
    docs.mkdir()
    (docs / "chatgpt-index-guide.md").write_text("# Index guide\n", encoding="utf-8")
    return {"cleaned": cleaned.parent, "raw": raw.parent}


def read_frontmatter(path: Path) -> dict[str, object]:
    text = path.read_text(encoding="utf-8")
    end = text.index("\n---\n", 4)
    return yaml.safe_load(text[4:end])


def test_build_creates_portable_combined_vault_and_is_idempotent(tmp_path: Path) -> None:
    create_sources(tmp_path)
    vault = tmp_path / "vault"
    builder = KnowledgeVaultBuilder(
        repository_root=tmp_path,
        vault_dir=vault,
        include_onenote=True,
        include_topics=True,
    )

    first = builder.build()

    note = vault / "OneNote" / "Tech Learning" / "Café (notes).md"
    attachment = (
        vault
        / "OneNote"
        / "Tech Learning"
        / "Café (notes).assets"
        / "example (final).docx"
    )
    assert first.audit and first.audit.ok
    assert first.recovered_attachments == 1
    assert first.onenote_pages == 1
    assert first.chatgpt_pages == 1
    assert attachment.read_bytes() == b"document"
    assert read_frontmatter(note) == {
        "source": "onenote",
        "source_id": "page-1",
        "notebook": "Personal (Web)",
        "section": "Tech Learning",
        "section_group": ["Courses"],
        "created": "2024-01-02T03:04:05Z",
        "updated": "2024-02-03T04:05:06Z",
    }
    assert not (vault / "ChatGPT" / "archive.sqlite").exists()
    assert (vault / "ChatGPT" / "attachment.zip").is_file()
    assert not (vault / "ChatGPT" / "assets" / GDPVAL_PDF).exists()
    assert "Attachment omitted: GDPval PDF" in (
        vault / "ChatGPT" / "conversations" / "2025" / "01" / "Conversation.md"
    ).read_text(encoding="utf-8")
    assert not (vault / "ChatGPT" / "index" / "chatgpt.sqlite").exists()
    assert (vault / "ChatGPT" / "docs" / "chatgpt-index-guide.md").is_file()
    topic = vault / "Topics" / "databricks" / "Synthesis.md"
    assert "../../ChatGPT/index/databricks-candidates.csv" in topic.read_text(
        encoding="utf-8"
    )

    (vault / "AI" / "Mine.md").parent.mkdir()
    (vault / "AI" / "Mine.md").write_text("# Mine\n", encoding="utf-8")
    second = builder.build()

    assert second.created == 0
    assert second.updated == 0
    assert second.conflicts == []
    assert second.preserved_edits == 0
    assert (vault / "AI" / "Mine.md").is_file()


def test_build_preserves_edit_conflicts_and_source_orphans(tmp_path: Path) -> None:
    create_sources(tmp_path)
    vault = tmp_path / "vault"
    builder = KnowledgeVaultBuilder(
        repository_root=tmp_path,
        vault_dir=vault,
        include_onenote=True,
        include_topics=True,
    )
    builder.build()
    vault_note = vault / "OneNote" / "Tech Learning" / "Café (notes).md"
    source_note = (
        tmp_path
        / "cleaned-with-images"
        / "Personal (Web)"
        / "Tech Learning"
        / "Café (notes).md"
    )

    vault_note.write_text(vault_note.read_text(encoding="utf-8") + "\nVault edit\n", encoding="utf-8")
    source_note.write_text(source_note.read_text(encoding="utf-8") + "\nSource edit\n", encoding="utf-8")
    conflict_result = builder.build()

    relative = "OneNote/Tech Learning/Café (notes).md"
    assert conflict_result.conflicts == [relative]
    assert "Vault edit" in vault_note.read_text(encoding="utf-8")
    conflict_files = list((vault / ".migration" / "conflicts").rglob("Café (notes).md"))
    assert len(conflict_files) == 1
    assert "Source edit" in conflict_files[0].read_text(encoding="utf-8")

    source_note.unlink()
    orphan_result = builder.build()

    assert relative in orphan_result.orphans
    assert vault_note.is_file()


def test_default_scope_prunes_unchanged_optional_archives_but_preserves_notion(tmp_path: Path) -> None:
    create_sources(tmp_path)
    vault = tmp_path / "vault"
    KnowledgeVaultBuilder(
        repository_root=tmp_path,
        vault_dir=vault,
        include_onenote=True,
        include_topics=True,
    ).build()
    (vault / "AI").mkdir()
    notion_note = vault / "AI" / "Imported.md"
    notion_note.write_text("# Imported\n", encoding="utf-8")

    result = KnowledgeVaultBuilder(
        repository_root=tmp_path,
        vault_dir=vault,
        prune_managed=True,
    ).build()

    assert result.pruned > 0
    assert not (vault / "OneNote").exists()
    assert not (vault / "Topics").exists()
    assert notion_note.is_file()
    assert (vault / "ChatGPT" / "conversations" / "2025" / "01" / "Conversation.md").is_file()
