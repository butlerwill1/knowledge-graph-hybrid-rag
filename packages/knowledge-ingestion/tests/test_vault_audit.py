from pathlib import Path

from onenote_exporter.vault_audit import audit_vault


def make_vault(root: Path) -> None:
    (root / "OneNote").mkdir(parents=True)
    (root / "ChatGPT").mkdir(parents=True)
    (root / "Topics").mkdir()
    (root / "AI").mkdir()
    (root / "Home.md").write_text("# Home\n", encoding="utf-8")


def test_audit_accepts_local_assets_and_external_schemes(tmp_path: Path) -> None:
    make_vault(tmp_path)
    assets = tmp_path / "OneNote" / "Page.assets"
    assets.mkdir()
    (assets / "diagram (1).png").write_bytes(b"png")
    (tmp_path / "OneNote" / "Page.md").write_text(
        "---\nsource: onenote\nsource_id: page-1\n---\n\n"
        "![Diagram](<Page.assets/diagram (1).png>)\n"
        "[Call](tel:+441234) [Old](onenote:#Page) [Web](https://example.com)\n",
        encoding="utf-8",
    )

    report = audit_vault(tmp_path)

    assert report.ok
    assert report.local_links == 1


def test_audit_reports_broken_links_invalid_yaml_and_unexpected_files(tmp_path: Path) -> None:
    make_vault(tmp_path)
    (tmp_path / "unexpected.txt").write_text("x", encoding="utf-8")
    (tmp_path / "AI" / "Bad.md").write_text(
        "---\ntags: [broken\n---\n\n[Missing](nope.pdf)\n", encoding="utf-8"
    )

    report = audit_vault(tmp_path)

    assert not report.ok
    assert report.unexpected_top_level == ["unexpected.txt"]
    assert len(report.invalid_properties) == 1
    assert report.broken_links == ["AI/Bad.md -> nope.pdf"]


def test_audit_only_treats_shared_assets_as_generated_chatgpt_links(tmp_path: Path) -> None:
    make_vault(tmp_path)
    conversation = tmp_path / "ChatGPT" / "conversations" / "2025" / "01"
    conversation.mkdir(parents=True)
    (conversation / "Example.md").write_text(
        "# Example\n\n[Code](LICENSE)\n\n[[i for i in range(7)]]\n\n"
        "![Missing](../../../assets/missing.png)\n",
        encoding="utf-8",
    )

    report = audit_vault(tmp_path)

    assert report.broken_links == [
        "ChatGPT/conversations/2025/01/Example.md -> ../../../assets/missing.png"
    ]


def test_audit_ignores_migration_conflicts(tmp_path: Path) -> None:
    make_vault(tmp_path)
    conflict = tmp_path / ".migration" / "conflicts" / "stamp"
    conflict.mkdir(parents=True)
    (conflict / "Home.md").write_text("[Old](Sources/ChatGPT/)\n", encoding="utf-8")

    assert audit_vault(tmp_path).ok
