from __future__ import annotations

import argparse
import os
from pathlib import Path

from dotenv import load_dotenv

from app.integrations.notion.client import NotionClient
from app.integrations.notion.sync import NotionDirectorySync


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Synchronise cleaned Markdown notes and local images into Notion."
    )
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument("--parent-page-id")
    parser.add_argument("--section-title")
    parser.add_argument(
        "--state-path", type=Path, default=Path(".cache/notion-sync-state.json")
    )
    parser.add_argument("--max-pages", type=int)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Perform writes. Without this flag, only show the proposed changes.",
    )
    return parser


def main() -> int:
    load_dotenv()
    args = build_parser().parse_args()
    token = os.getenv("NOTION_API_TOKEN", "").strip()
    parent_page_id = (
        args.parent_page_id or os.getenv("NOTION_PARENT_PAGE_ID", "")
    ).strip()
    if not token and args.apply:
        raise SystemExit("Missing NOTION_API_TOKEN in the environment or .env file.")
    if not parent_page_id:
        raise SystemExit("Missing --parent-page-id or NOTION_PARENT_PAGE_ID.")
    if args.max_pages is not None and args.max_pages < 1:
        raise SystemExit("--max-pages must be at least 1.")

    client = NotionClient(
        token or "dry-run-token",
        api_version=os.getenv("NOTION_API_VERSION", "2026-03-11"),
        timeout_seconds=int(os.getenv("NOTION_TIMEOUT_SECONDS", "60")),
        max_retries=int(os.getenv("NOTION_MAX_RETRIES", "5")),
    )
    sync = NotionDirectorySync(
        client,
        source_dir=args.source_dir,
        parent_page_id=parent_page_id,
        state_path=args.state_path,
        section_title=args.section_title,
    )
    plan = sync.plan()
    print(f"Section: {plan.section_title}")
    print(f"Create section page: {plan.create_section}")
    print(f"Create notes: {len(plan.create_notes)}")
    print(f"Update notes: {len(plan.update_notes)}")
    print(f"Unchanged notes: {len(plan.unchanged_notes)}")
    print(f"Inline image uploads: {plan.image_references}")
    print(f"Image data: {plan.image_bytes / (1024 * 1024):.2f} MiB")
    print(f"Largest image: {plan.largest_image_bytes / (1024 * 1024):.2f} MiB")
    if not args.apply:
        print("Dry run only. Re-run with --apply to write to Notion.")
        return 0

    sync.apply(max_pages=args.max_pages)
    print("Notion synchronisation completed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
