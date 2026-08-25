from __future__ import annotations

import argparse
import logging
from pathlib import Path

from app.ingest.onenote.auth import GraphAuthenticator
from app.ingest.onenote.config import ExportConfig
from app.ingest.onenote.exporter import OneNoteKnowledgeExporter
from app.ingest.onenote.graph_client import GraphClient
from app.ingest.common.logging import configure_logging


def positive_int(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export Microsoft OneNote notebooks into a portable markdown archive."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Directory where the knowledge archive will be written.",
    )
    parser.add_argument(
        "--log-level",
        help="Logging level override such as INFO or DEBUG.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing exported files.",
    )
    parser.add_argument(
        "--notebook",
        help="Export only the notebook with this exact name.",
    )
    parser.add_argument(
        "--max-pages",
        type=positive_int,
        help="Export at most this many pages.",
    )
    parser.add_argument(
        "--workers",
        type=positive_int,
        default=1,
        help="Number of pages to export concurrently (default: 1).",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Skip pages whose Markdown and metadata files already exist.",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    config = ExportConfig.from_env().with_overrides(
        output_dir=args.output_dir,
        log_level=args.log_level,
        overwrite=args.overwrite if args.overwrite else None,
    )
    configure_logging(config.log_level)

    authenticator = GraphAuthenticator(config)
    graph_client = GraphClient(config, token_provider=authenticator.acquire_access_token)
    exporter = OneNoteKnowledgeExporter(
        graph_client,
        output_root=config.output_dir,
        overwrite=config.overwrite,
    )

    try:
        summary = exporter.export(
            notebook_name=args.notebook,
            max_pages=args.max_pages,
            workers=args.workers,
            resume=args.resume,
        )
    except Exception:
        logging.getLogger(__name__).exception("Export failed.")
        return 1

    logging.getLogger(__name__).info("Finished export: %s", summary)
    return 0
