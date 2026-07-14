from __future__ import annotations

import argparse
import logging
from pathlib import Path

from onenote_exporter.auth import GraphAuthenticator
from onenote_exporter.config import ExportConfig
from onenote_exporter.exporter import OneNoteKnowledgeExporter
from onenote_exporter.graph_client import GraphClient
from onenote_exporter.logging_utils import configure_logging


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
        summary = exporter.export()
    except Exception:
        logging.getLogger(__name__).exception("Export failed.")
        return 1

    logging.getLogger(__name__).info("Finished export: %s", summary)
    return 0
