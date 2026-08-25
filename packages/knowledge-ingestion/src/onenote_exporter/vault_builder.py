from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from onenote_exporter.vault_audit import AuditReport, audit_vault
from onenote_exporter.vault_links import iter_local_links, resolve_markdown_link


MANAGED_ROOTS = ("Home.md", "OneNote", "ChatGPT", "Topics")
MANIFEST_VERSION = 1
GDPVAL_PDF = (
    "file_00000000299071f4bf5b0dcdc40db551--"
    "file_00000000299071f4bf5b0dcdc40db551.pdf"
)


@dataclass(slots=True)
class BuildResult:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    preserved_edits: int = 0
    conflicts: list[str] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)
    pruned: int = 0
    preserved_orphans: list[str] = field(default_factory=list)
    recovered_attachments: int = 0
    onenote_pages: int = 0
    chatgpt_pages: int = 0
    topic_pages: int = 0
    audit: AuditReport | None = None

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["audit"] = self.audit.to_dict() if self.audit else None
        return result


class VaultBuildError(RuntimeError):
    pass


class KnowledgeVaultBuilder:
    def __init__(
        self,
        *,
        repository_root: Path,
        vault_dir: Path,
        onenote_cleaned: Path | None = None,
        onenote_raw: Path | None = None,
        chatgpt_source: Path | None = None,
        topics_source: Path | None = None,
        index_source: Path | None = None,
        include_onenote: bool = False,
        include_topics: bool = False,
        prune_managed: bool = False,
    ) -> None:
        self.repository_root = repository_root.resolve()
        self.vault_dir = vault_dir.resolve()
        self.onenote_cleaned = (
            onenote_cleaned or self.repository_root / "cleaned-with-images" / "Personal (Web)"
        ).resolve()
        self.onenote_raw = (
            onenote_raw or self.repository_root / "knowledge" / "Personal (Web)"
        ).resolve()
        self.chatgpt_source = (
            chatgpt_source or self.repository_root / "knowledge" / "ChatGPT"
        ).resolve()
        self.topics_source = (
            topics_source or self.repository_root / "knowledge" / "topics"
        ).resolve()
        self.index_source = (
            index_source or self.repository_root / "knowledge" / "index"
        ).resolve()
        self.docs_source = (self.repository_root / "docs").resolve()
        self.include_onenote = include_onenote
        self.include_topics = include_topics
        self.prune_managed = prune_managed

    def build(self) -> BuildResult:
        self._validate_sources()
        self.vault_dir.parent.mkdir(parents=True, exist_ok=True)
        self._migrate_legacy_layout()
        result = BuildResult()

        with tempfile.TemporaryDirectory(
            prefix="knowledge-vault-stage-", dir=self.vault_dir.parent
        ) as temporary:
            stage = Path(temporary)
            self._prepare_stage(stage, result)
            stage_audit = audit_vault(stage)
            if not stage_audit.ok:
                raise VaultBuildError(
                    "Staged vault failed audit:\n" + json.dumps(stage_audit.to_dict(), indent=2)
                )
            self._apply_stage(stage, result)

        result.audit = audit_vault(self.vault_dir)
        self._write_report(result)
        return result

    def _migrate_legacy_layout(self) -> None:
        """Flatten the pre-2026 vault layout without overwriting user files."""
        if not self.vault_dir.is_dir():
            return

        legacy_chatgpt = self.vault_dir / "Sources" / "ChatGPT"
        chatgpt = self.vault_dir / "ChatGPT"
        if legacy_chatgpt.exists():
            if chatgpt.exists():
                raise VaultBuildError(
                    "Cannot migrate Sources/ChatGPT because ChatGPT already exists. "
                    "Resolve the duplicate folder before rebuilding the vault."
                )
            chatgpt.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(legacy_chatgpt), str(chatgpt))

        personal_home = self.vault_dir / "Sources" / "Notion" / "Personal Home"
        if personal_home.is_dir():
            for section in personal_home.iterdir():
                destination = self.vault_dir / section.name
                if destination.exists():
                    raise VaultBuildError(
                        f"Cannot migrate {section.relative_to(self.vault_dir)} because "
                        f"{section.name} already exists at the vault root."
                    )
                shutil.move(str(section), str(destination))

        for directory in (
            self.vault_dir / "Sources" / "Notion" / "Personal Home",
            self.vault_dir / "Sources" / "Notion",
            self.vault_dir / "Sources",
        ):
            if directory.is_dir():
                try:
                    directory.rmdir()
                except OSError:
                    pass

    def _validate_sources(self) -> None:
        required = {"ChatGPT source": self.chatgpt_source}
        if self.include_onenote:
            required.update(
                {
                    "cleaned OneNote source": self.onenote_cleaned,
                    "raw OneNote source": self.onenote_raw,
                }
            )
        if self.include_topics:
            required["topics source"] = self.topics_source
        missing = [f"{label}: {path}" for label, path in required.items() if not path.is_dir()]
        if missing:
            raise FileNotFoundError("Missing required source directories:\n" + "\n".join(missing))

    def _prepare_stage(self, stage: Path, result: BuildResult) -> None:
        if self.include_onenote:
            one_note_target = stage / "OneNote"
            shutil.copytree(self.onenote_cleaned, one_note_target)
            result.recovered_attachments = self._recover_onenote_attachments(one_note_target)
            result.onenote_pages = self._add_onenote_properties(one_note_target)

        chatgpt_target = stage / "ChatGPT"
        shutil.copytree(self.chatgpt_source, chatgpt_target, ignore=self._chatgpt_ignore)
        self._rewrite_excluded_chatgpt_links(chatgpt_target)
        if self.index_source.is_dir():
            index_target = chatgpt_target / "index"
            index_target.mkdir(parents=True, exist_ok=True)
            for source in self.index_source.iterdir():
                if source.is_file() and source.suffix.lower() not in {".sqlite", ".db"}:
                    shutil.copy2(source, index_target / source.name)
        index_guide = self.docs_source / "chatgpt-index-guide.md"
        if index_guide.is_file():
            docs_target = chatgpt_target / "docs"
            docs_target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(index_guide, docs_target / index_guide.name)

        if self.include_topics:
            topics_target = stage / "Topics"
            shutil.copytree(self.topics_source, topics_target)
            self._rewrite_topic_links(topics_target)

        result.chatgpt_pages = sum(1 for _ in self.chatgpt_source.rglob("*.md"))
        result.topic_pages = (
            sum(1 for _ in self.topics_source.rglob("*.md")) if self.include_topics else 0
        )
        (stage / "Home.md").write_text(
            self._home_markdown(
                result,
                include_onenote=self.include_onenote,
                include_topics=self.include_topics,
            ),
            encoding="utf-8",
        )

    @staticmethod
    def _chatgpt_ignore(directory: str, names: list[str]) -> set[str]:
        del directory
        return {
            name
            for name in names
            if name.lower().endswith((".sqlite", ".db"))
            or name in {".cache", "__pycache__", GDPVAL_PDF}
        }

    @staticmethod
    def _rewrite_excluded_chatgpt_links(chatgpt_target: Path) -> None:
        link_pattern = re.compile(
            rf"!?\[[^\]]*\]\([^\n)]*{re.escape(GDPVAL_PDF)}\)"
        )
        replacement = "**Attachment omitted: GDPval PDF (14.16 MB; excluded for Sync Standard).**"
        for note in chatgpt_target.rglob("*.md"):
            text = note.read_text(encoding="utf-8-sig")
            rewritten = link_pattern.sub(replacement, text)
            if rewritten != text:
                note.write_text(rewritten, encoding="utf-8")

    def _recover_onenote_attachments(self, one_note_target: Path) -> int:
        recovered = 0
        for note in one_note_target.rglob("*.md"):
            relative_note = note.relative_to(one_note_target)
            raw_note = self.onenote_raw / relative_note
            text = note.read_text(encoding="utf-8-sig")
            for link in iter_local_links(text):
                if link.is_wikilink:
                    continue
                destination = resolve_markdown_link(note, link)
                if destination.exists():
                    continue
                raw_target = resolve_markdown_link(raw_note, link)
                if not raw_target.is_file():
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(raw_target, destination)
                recovered += 1
        return recovered

    def _add_onenote_properties(self, one_note_target: Path) -> int:
        count = 0
        for note in one_note_target.rglob("*.md"):
            count += 1
            relative = note.relative_to(one_note_target)
            metadata_path = (self.onenote_raw / relative).with_name(
                f"{relative.stem}.metadata.json"
            )
            metadata: dict[str, Any] = {}
            if metadata_path.is_file():
                metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
            properties = {
                "source": "onenote",
                "source_id": metadata.get("page_id"),
                "notebook": metadata.get("notebook_name") or "Personal (Web)",
                "section": metadata.get("section_name") or (relative.parts[0] if relative.parts else None),
                "section_group": metadata.get("section_group_path") or [],
                "created": metadata.get("created_date"),
                "updated": metadata.get("last_modified_date"),
            }
            properties = {key: value for key, value in properties.items() if value not in (None, "")}
            body = _strip_frontmatter(note.read_text(encoding="utf-8-sig"))
            frontmatter = yaml.safe_dump(
                properties,
                allow_unicode=True,
                default_flow_style=False,
                sort_keys=False,
            ).rstrip()
            note.write_text(f"---\n{frontmatter}\n---\n\n{body.lstrip()}", encoding="utf-8")
        return count

    @staticmethod
    def _rewrite_topic_links(topics_target: Path) -> None:
        for note in topics_target.rglob("*.md"):
            text = note.read_text(encoding="utf-8-sig")
            text = text.replace("../../index/", "../../ChatGPT/index/")
            text = text.replace("../../../docs/", "../../ChatGPT/docs/")
            note.write_text(text, encoding="utf-8")

    @staticmethod
    def _home_markdown(
        result: BuildResult,
        *,
        include_onenote: bool,
        include_topics: bool,
    ) -> str:
        optional_archives = ""
        if include_onenote:
            optional_archives += f"- [OneNote archive](OneNote/) — {result.onenote_pages} migrated pages\n"
        optional_topics = ""
        if include_topics:
            optional_topics += "- [Topics](Topics/) — distilled reference notes\n"
        return f"""---
type: vault-home
---

# Personal Knowledge

This vault keeps each knowledge area at the top level, without a separate source hierarchy.

## Archives

{optional_archives}- [ChatGPT archive](ChatGPT/) — {result.chatgpt_pages} Markdown records
{optional_topics}
Your imported Notion sections and new Obsidian notes live in their own top-level folders.

## Refresh safety

`ChatGPT` and this home page are generated by the knowledge-vault builder.
All other top-level folders are user-owned and are never refreshed.
If both a generated source and its vault copy change, the vault edit is preserved and the
incoming version is written to `.migration/conflicts` for review.
"""

    def _apply_stage(self, stage: Path, result: BuildResult) -> None:
        previous = self._read_manifest()
        previous_managed: dict[str, str] = previous.get("managed", {})
        desired = self._managed_files(stage)
        next_managed: dict[str, str] = {}
        conflict_stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")

        self.vault_dir.mkdir(parents=True, exist_ok=True)
        for relative, source in sorted(desired.items()):
            destination = self.vault_dir / relative
            incoming_hash = _sha256(source)
            prior_hash = previous_managed.get(relative)

            if not destination.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
                next_managed[relative] = incoming_hash
                result.created += 1
                continue

            current_hash = _sha256(destination)
            if current_hash == incoming_hash:
                next_managed[relative] = incoming_hash
                result.unchanged += 1
            elif prior_hash and current_hash != prior_hash:
                next_managed[relative] = prior_hash
                if incoming_hash == prior_hash:
                    result.preserved_edits += 1
                else:
                    conflict = Path(".migration") / "conflicts" / conflict_stamp / relative
                    conflict_path = self.vault_dir / conflict
                    conflict_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, conflict_path)
                    result.conflicts.append(relative)
            elif prior_hash is None:
                conflict = Path(".migration") / "conflicts" / conflict_stamp / relative
                conflict_path = self.vault_dir / conflict
                conflict_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, conflict_path)
                result.conflicts.append(relative)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
                next_managed[relative] = incoming_hash
                result.updated += 1

        result.orphans = sorted(set(previous_managed) - set(desired))
        for orphan in result.orphans:
            destination = self.vault_dir / orphan
            prior_hash = previous_managed[orphan]
            if self.prune_managed and destination.is_file():
                if _sha256(destination) == prior_hash:
                    destination.unlink()
                    result.pruned += 1
                    continue
                result.preserved_orphans.append(orphan)
            next_managed[orphan] = prior_hash
        if self.prune_managed:
            self._remove_empty_legacy_directories()

        manifest = {
            "version": MANIFEST_VERSION,
            "managed": next_managed,
            "sources": {
                "onenote_cleaned": str(self.onenote_cleaned),
                "onenote_raw": str(self.onenote_raw),
                "chatgpt": str(self.chatgpt_source),
                "topics": str(self.topics_source),
            },
            "last_build": {
                "created": result.created,
                "updated": result.updated,
                "unchanged": result.unchanged,
                "preserved_edits": result.preserved_edits,
                "conflicts": result.conflicts,
                "orphans": result.orphans,
                "pruned": result.pruned,
                "preserved_orphans": result.preserved_orphans,
            },
        }
        manifest_path = self.vault_dir / ".migration" / "manifest.json"
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    @staticmethod
    def _managed_files(stage: Path) -> dict[str, Path]:
        managed: dict[str, Path] = {}
        for root in MANAGED_ROOTS:
            candidate = stage / root
            if candidate.is_file():
                managed[candidate.relative_to(stage).as_posix()] = candidate
            elif candidate.is_dir():
                for path in candidate.rglob("*"):
                    if path.is_file():
                        managed[path.relative_to(stage).as_posix()] = path
        return managed

    def _remove_empty_legacy_directories(self) -> None:
        for relative_root in (Path("OneNote"), Path("Topics")):
            root = self.vault_dir / relative_root
            if not root.is_dir():
                continue
            directories = sorted(
                (path for path in root.rglob("*") if path.is_dir()),
                key=lambda path: len(path.parts),
                reverse=True,
            )
            for directory in directories:
                try:
                    directory.rmdir()
                except OSError:
                    pass
            try:
                root.rmdir()
            except OSError:
                pass

    def _read_manifest(self) -> dict[str, Any]:
        path = self.vault_dir / ".migration" / "manifest.json"
        if not path.is_file():
            return {}
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise VaultBuildError(f"Cannot read existing vault manifest: {exc}") from exc
        if manifest.get("version") != MANIFEST_VERSION:
            raise VaultBuildError("Unsupported existing vault manifest version.")
        managed = manifest.get("managed")
        if isinstance(managed, dict):
            migrations = {
                "Sources/ChatGPT/": "ChatGPT/",
                "Sources/OneNote/": "OneNote/",
            }
            manifest["managed"] = {
                next(
                    (replacement + path.removeprefix(prefix) for prefix, replacement in migrations.items() if path.startswith(prefix)),
                    path,
                ): digest
                for path, digest in managed.items()
            }
        return manifest

    def _write_report(self, result: BuildResult) -> None:
        report_path = self.vault_dir / ".migration" / "last-build-report.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(result.to_dict(), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _strip_frontmatter(text: str) -> str:
    if not text.startswith("---\n"):
        return text
    end = text.find("\n---\n", 4)
    return text[end + 5 :] if end >= 0 else text
