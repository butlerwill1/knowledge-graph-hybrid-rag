from __future__ import annotations

import argparse
import json
from pathlib import Path

from onenote_exporter.vault_audit import audit_vault
from onenote_exporter.vault_builder import KnowledgeVaultBuilder, VaultBuildError


DEFAULT_VAULT = Path.home() / "Documents" / "Obsidian" / "Personal Knowledge"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build and audit a combined Obsidian knowledge vault.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    build = subparsers.add_parser("build", help="Build or safely refresh managed vault content.")
    _add_vault_argument(build)
    build.add_argument(
        "--repository-root",
        type=Path,
        default=Path.cwd(),
        help="Repository containing knowledge and cleaned-with-images (default: current directory).",
    )
    build.add_argument(
        "--include-onenote",
        action="store_true",
        help="Include the optional managed OneNote archive.",
    )
    build.add_argument(
        "--include-topics",
        action="store_true",
        help="Include optional managed topic synthesis notes.",
    )
    build.add_argument(
        "--prune-managed",
        action="store_true",
        help="Remove unchanged previously managed files no longer in the selected scope.",
    )

    audit = subparsers.add_parser("audit", help="Audit a vault without changing it.")
    _add_vault_argument(audit)
    return parser


def _add_vault_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--vault-dir",
        type=Path,
        default=DEFAULT_VAULT,
        help=f"Obsidian vault directory (default: {DEFAULT_VAULT}).",
    )


def main() -> int:
    args = build_parser().parse_args()
    try:
        if args.command == "build":
            result = KnowledgeVaultBuilder(
                repository_root=args.repository_root,
                vault_dir=args.vault_dir,
                include_onenote=args.include_onenote,
                include_topics=args.include_topics,
                prune_managed=args.prune_managed,
            ).build()
            payload = result.to_dict()
            print(json.dumps(payload, indent=2))
            return 0 if result.audit and result.audit.ok and not result.conflicts else 2

        report = audit_vault(args.vault_dir)
        print(json.dumps(report.to_dict(), indent=2))
        return 0 if report.ok else 2
    except (FileNotFoundError, VaultBuildError, ValueError) as exc:
        print(f"knowledge-vault: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
