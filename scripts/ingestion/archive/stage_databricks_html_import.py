"""Build a flat HTML-and-assets ZIP for Notion's local import workflow.

Notion's HTML importer explicitly supports images when their asset files are
included and reachable. This script converts the selected silver Markdown
records into standalone HTML pages and rewrites their local asset links to a
single sibling ``assets`` directory.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import markdown


FRONT_MATTER_PATTERN = re.compile(r"\A---\r?\n.*?\r?\n---\r?\n", re.DOTALL)
FIRST_HEADING_PATTERN = re.compile(r"\A# .*?\r?\n+", re.DOTALL)
ASSET_LINK_PATTERN = re.compile(r"(?P<prefix>(?:\.\./)+assets/)(?P<name>[^)\s]+)")
INVALID_FILENAME_CHARACTERS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def build_parser() -> argparse.ArgumentParser:
    """Create the command-line parser."""

    parser = argparse.ArgumentParser(
        description="Convert staged Databricks conversations into an HTML Notion import ZIP."
    )
    parser.add_argument("--source", required=True, type=Path, help="Staged Markdown directory.")
    parser.add_argument("--destination", required=True, type=Path, help="New HTML staging directory.")
    parser.add_argument("--zip", required=True, type=Path, help="ZIP file to create.")
    return parser


def main() -> int:
    """Build the import package and print its audit summary."""

    args = build_parser().parse_args()
    try:
        summary = build_html_package(args.source, args.destination, args.zip)
    except (FileExistsError, FileNotFoundError, ValueError, OSError, zipfile.BadZipFile) as error:
        print(f"HTML staging failed: {error}")
        return 1
    print(json.dumps(summary, indent=2))
    return 0


def build_html_package(source: Path, destination: Path, zip_path: Path) -> dict[str, Any]:
    """Create flat HTML pages, copy assets, and write an import ZIP.

    Neither destination may already exist. This prevents a zip from silently
    containing stale pages or assets from an earlier conversion.
    """

    source = source.resolve()
    destination = destination.resolve()
    zip_path = zip_path.resolve()
    manifest_path = source / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Staging manifest not found: {manifest_path}")
    if destination.exists():
        raise FileExistsError(f"Destination already exists: {destination}")
    if zip_path.exists():
        raise FileExistsError(f"ZIP already exists: {zip_path}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    conversations = manifest.get("conversations")
    if not isinstance(conversations, list) or not conversations:
        raise ValueError("Staging manifest contains no conversations.")

    destination.mkdir(parents=True)
    copied_assets = copy_assets(source, destination)
    filename_counts: Counter[str] = Counter()
    package_pages: list[dict[str, str]] = []
    for conversation in conversations:
        if not isinstance(conversation, dict):
            raise ValueError("Staging manifest contains an invalid conversation record.")
        title = str(conversation.get("title") or "Untitled conversation")
        markdown_path = source / safe_relative_path(str(conversation.get("markdown_path") or ""))
        if not markdown_path.is_file():
            raise FileNotFoundError(f"Staged Markdown file not found: {markdown_path}")
        filename = unique_html_filename(title, filename_counts)
        target = destination / filename
        source_markdown = markdown_path.read_text(encoding="utf-8")
        target.write_text(render_html_page(title, source_markdown), encoding="utf-8")
        package_pages.append(
            {
                "html_file": filename,
                "conversation_id": str(conversation.get("conversation_id") or ""),
                "title": title,
                "source_markdown_path": str(conversation.get("markdown_path") or ""),
            }
        )

    package_manifest = {
        "format": "HTML for Notion import",
        "page_count": len(package_pages),
        "asset_count": copied_assets,
        "pages": package_pages,
    }
    (destination / "manifest.json").write_text(
        json.dumps(package_manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (destination / "README.txt").write_text(import_instructions(), encoding="utf-8")
    create_zip(destination, zip_path)
    return {
        "destination": str(destination),
        "zip": str(zip_path),
        "html_pages": len(package_pages),
        "assets": copied_assets,
    }


def copy_assets(source: Path, destination: Path) -> int:
    """Copy the staged shared assets into the flat package."""

    source_assets = source / "assets"
    if not source_assets.is_dir():
        raise FileNotFoundError(f"Staged assets directory not found: {source_assets}")
    target_assets = destination / "assets"
    shutil.copytree(source_assets, target_assets)
    return sum(1 for path in target_assets.rglob("*") if path.is_file())


def render_html_page(title: str, source_markdown: str) -> str:
    """Convert one silver note to a Notion-importable HTML document."""

    body = FRONT_MATTER_PATTERN.sub("", source_markdown, count=1)
    body = FIRST_HEADING_PATTERN.sub("", body, count=1)
    body = ASSET_LINK_PATTERN.sub(rewrite_asset_link, body)
    body_html = markdown.markdown(
        body,
        extensions=["extra", "sane_lists", "nl2br"],
        output_format="html5",
    )
    escaped_title = html.escape(title)
    return "\n".join(
        [
            "<!doctype html>",
            '<html lang="en">',
            "<head>",
            '  <meta charset="utf-8">',
            f"  <title>{escaped_title}</title>",
            "</head>",
            "<body>",
            f"  <h1>{escaped_title}</h1>",
            body_html,
            "</body>",
            "</html>",
            "",
        ]
    )


def rewrite_asset_link(match: re.Match[str]) -> str:
    """Point an archive-relative link at this package's shared assets."""

    return "assets/" + unquote(match.group("name"))


def unique_html_filename(title: str, counts: Counter[str]) -> str:
    """Return a title-based filename without a date, adding a suffix only if needed."""

    stem = INVALID_FILENAME_CHARACTERS.sub("-", title).strip(" .") or "Untitled conversation"
    counts[stem.casefold()] += 1
    suffix = "" if counts[stem.casefold()] == 1 else f" ({counts[stem.casefold()]})"
    return f"{stem}{suffix}.html"


def safe_relative_path(value: str) -> Path:
    """Validate manifest paths before using them below the source root."""

    path = Path(value)
    if not value or path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Unsafe staged path: {value}")
    return path


def create_zip(source: Path, zip_path: Path) -> None:
    """Archive package contents without wrapping them in an additional folder."""

    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(source))


def import_instructions() -> str:
    """Return concise instructions included beside the upload package."""

    return (
        "Databricks conversations: HTML import package\n\n"
        "Import the ZIP, rather than dragging individual files into a page. In Notion, use "
        "Settings -> Import -> HTML/ZIP and select the ZIP file. The HTML pages are at the ZIP "
        "root and use title-only names. Images are in the sibling assets directory so Notion can "
        "resolve their relative HTML links while importing.\n"
    )


if __name__ == "__main__":
    raise SystemExit(main())
