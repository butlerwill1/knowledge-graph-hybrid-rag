"""Stage screenshot-led Databricks conversations for a local Notion import.

The generated directory mirrors the silver archive's ``conversations`` and
``assets`` layout. Markdown links such as ``../../assets/example.png`` therefore
continue to resolve locally before import.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import unquote


OPENING_IMAGE_REASON = "opening_user_image_with_databricks_context"
ASSET_LINK_PATTERN = re.compile(r"\.\./\.\./assets/([^\)]+)")


def build_parser() -> argparse.ArgumentParser:
    """Create the command-line parser."""

    parser = argparse.ArgumentParser(
        description="Stage screenshot-led Databricks conversations for Notion import."
    )
    parser.add_argument("--index", required=True, type=Path, help="ChatGPT SQLite index path.")
    parser.add_argument("--silver-dir", required=True, type=Path, help="ChatGPT silver archive path.")
    parser.add_argument("--destination", required=True, type=Path, help="New staging directory.")
    return parser


def main() -> int:
    """Stage records and print a JSON summary."""

    args = build_parser().parse_args()
    try:
        summary = stage_for_notion(args.index, args.silver_dir, args.destination)
    except (FileExistsError, FileNotFoundError, ValueError, sqlite3.Error) as error:
        print(f"Staging failed: {error}")
        return 1
    print(json.dumps(summary, indent=2))
    return 0


def stage_for_notion(index_path: Path, silver_dir: Path, destination: Path) -> dict[str, Any]:
    """Copy the selected records, their assets and an audit manifest.

    The destination must not already exist. This avoids accidentally mixing a
    freshly selected set with stale files from an earlier staging run.
    """

    index_path = index_path.resolve()
    silver_dir = silver_dir.resolve()
    destination = destination.resolve()
    if not index_path.is_file():
        raise FileNotFoundError(f"Index not found: {index_path}")
    if not silver_dir.is_dir():
        raise FileNotFoundError(f"Silver archive not found: {silver_dir}")
    if destination.exists():
        raise FileExistsError(f"Destination already exists: {destination}")

    conversations = selected_conversations(index_path)
    if not conversations:
        raise ValueError("The index contains no opening-image Databricks candidates.")

    destination.mkdir(parents=True)
    copied_assets: set[str] = set()
    missing_assets: set[str] = set()
    try:
        for conversation in conversations:
            relative_note = safe_relative_path(conversation["markdown_path"])
            source_note = silver_dir / relative_note
            if not source_note.is_file():
                raise FileNotFoundError(f"Source note not found: {source_note}")
            target_note = destination / relative_note
            target_note.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_note, target_note)

            for asset_name in referenced_assets(source_note):
                source_asset = silver_dir / "assets" / asset_name
                if not source_asset.is_file():
                    missing_assets.add(asset_name)
                    continue
                target_asset = destination / "assets" / asset_name
                target_asset.parent.mkdir(parents=True, exist_ok=True)
                if asset_name not in copied_assets:
                    shutil.copy2(source_asset, target_asset)
                    copied_assets.add(asset_name)

        manifest = {
            "selection_rule": (
                "first selected user message has an image and Databricks appears "
                "in title or human-readable conversation text"
            ),
            "conversation_count": len(conversations),
            "asset_count": len(copied_assets),
            "missing_assets": sorted(missing_assets),
            "conversations": conversations,
        }
        (destination / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (destination / "README.txt").write_text(
            import_instructions(), encoding="utf-8"
        )
    except Exception:
        # Retain a partial staging directory for investigation rather than
        # deleting private user data automatically.
        raise

    return {
        "destination": str(destination),
        "conversations": len(conversations),
        "assets": len(copied_assets),
        "missing_assets": len(missing_assets),
    }


def selected_conversations(index_path: Path) -> list[dict[str, str]]:
    """Load distinct candidates and their silver-archive provenance."""

    query = """
        SELECT conversation_id, title, create_time, markdown_path, databricks_reasons
        FROM conversations
        WHERE databricks_reasons LIKE ?
        ORDER BY create_time, conversation_id
    """
    with sqlite3.connect(index_path) as connection:
        rows = connection.execute(query, (f"%{OPENING_IMAGE_REASON}%",)).fetchall()
    return [
        {
            "conversation_id": str(row[0]),
            "title": str(row[1]),
            "create_time": str(row[2] or ""),
            "markdown_path": str(row[3]),
            "databricks_reasons": str(row[4]),
        }
        for row in rows
        if row[3]
    ]


def safe_relative_path(value: str) -> Path:
    """Validate a catalogue path before using it beneath the staging root."""

    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Unsafe archive path in index: {value}")
    return path


def referenced_assets(markdown_path: Path) -> set[str]:
    """Return locally linked shared assets from one silver Markdown note."""

    text = markdown_path.read_text(encoding="utf-8")
    # Markdown links use percent encoding for spaces and other URL characters,
    # whereas the shared asset directory retains the original filename.
    return {unquote(match.group(1)) for match in ASSET_LINK_PATTERN.finditer(text)}


def import_instructions() -> str:
    """Return concise instructions kept beside the staged private files."""

    return (
        "Databricks screenshot-led conversations staged for Notion\n\n"
        "This folder contains faithful ChatGPT Markdown records and their locally "
        "referenced assets. The original archive is unchanged.\n\n"
        "To import as Notion pages, use Settings -> Import -> Text & Markdown, then "
        "select the Markdown files under conversations. Importing Markdown creates pages; "
        "dragging files into a Notion page creates file attachments instead.\n\n"
        "The assets directory is retained so relative image links work locally. If Notion "
        "does not import a local image link, upload that image to the resulting page.\n"
    )


if __name__ == "__main__":
    raise SystemExit(main())
