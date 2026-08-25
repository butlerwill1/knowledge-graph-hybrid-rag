"""Command-line interface for the local ChatGPT retrieval index."""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
from pathlib import Path

from onenote_exporter.chatgpt_index import build_index, search_turns
from onenote_exporter.logging_utils import configure_logging


def build_parser() -> argparse.ArgumentParser:
    """Construct the index build and search subcommands."""

    parser = argparse.ArgumentParser(
        description="Build and query a local SQLite FTS5 index of ChatGPT conversations."
    )
    parser.add_argument("--log-level", default="INFO", help="Python logging level.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    build = subparsers.add_parser("build", help="Build a new index from an account export.")
    build.add_argument("source", type=Path, help="Extracted ChatGPT account export directory.")
    build.add_argument("--output", required=True, type=Path, help="SQLite database path.")
    build.add_argument(
        "--silver-dir",
        type=Path,
        help="Optional silver archive directory, used to link search results to Markdown notes.",
    )
    build.add_argument("--report", type=Path, help="Databricks candidate CSV path.")
    build.add_argument("--overwrite", action="store_true", help="Replace an existing index.")

    search = subparsers.add_parser("search", help="Search indexed prompt/answer turns.")
    search.add_argument("database", type=Path, help="SQLite database path.")
    search.add_argument("query", help="FTS5 query, for example 'unity catalog' or 'delta AND merge'.")
    search.add_argument("--limit", type=int, default=20, help="Maximum number of results.")
    return parser


def main() -> int:
    """Execute a build or search and return a process exit status."""

    args = build_parser().parse_args()
    configure_logging(args.log_level)
    try:
        if args.command == "build":
            summary = build_index(
                args.source,
                args.output,
                silver_dir=args.silver_dir,
                report_path=args.report,
                overwrite=args.overwrite,
            )
            print(json.dumps(summary_to_dict(summary), indent=2))
        else:
            if args.limit < 1:
                raise ValueError("--limit must be at least 1.")
            print(json.dumps(search_turns(args.database, args.query, args.limit), indent=2))
    except (FileNotFoundError, FileExistsError, ValueError, sqlite3.Error):
        logging.getLogger(__name__).exception("ChatGPT index operation failed.")
        return 1
    return 0


def summary_to_dict(summary: object) -> dict[str, object]:
    """Serialize an IndexSummary without depending on private dataclass details."""

    return {
        "conversations": getattr(summary, "conversations"),
        "messages": getattr(summary, "messages"),
        "turns": getattr(summary, "turns"),
        "databricks_candidates": getattr(summary, "databricks_candidates"),
        "opening_image_databricks_candidates": getattr(
            summary, "opening_image_databricks_candidates"
        ),
        "database_path": str(getattr(summary, "database_path")),
        "report_path": str(getattr(summary, "report_path")),
    }


if __name__ == "__main__":
    raise SystemExit(main())
