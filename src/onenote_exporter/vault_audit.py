from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from onenote_exporter.vault_links import iter_local_links, resolve_markdown_link


ALLOWED_TOP_LEVEL_FILES = {
    ".migration",
    ".obsidian",
    "Home.md",
}


@dataclass(slots=True)
class AuditReport:
    markdown_files: int = 0
    asset_files: int = 0
    local_links: int = 0
    broken_links: list[str] = field(default_factory=list)
    invalid_properties: list[str] = field(default_factory=list)
    duplicate_source_ids: list[str] = field(default_factory=list)
    duplicate_paths: list[str] = field(default_factory=list)
    unexpected_top_level: list[str] = field(default_factory=list)
    missing_structure: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(
            (
                self.broken_links,
                self.invalid_properties,
                self.duplicate_source_ids,
                self.duplicate_paths,
                self.unexpected_top_level,
                self.missing_structure,
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "ok": self.ok}


def audit_vault(vault_dir: Path) -> AuditReport:
    vault_dir = vault_dir.resolve()
    report = AuditReport()
    required = (
        "Home.md",
        "ChatGPT",
    )
    report.missing_structure = [item for item in required if not (vault_dir / item).exists()]

    if not vault_dir.is_dir():
        return report

    report.unexpected_top_level = sorted(
        path.name
        for path in vault_dir.iterdir()
        if path.is_file() and path.name not in ALLOWED_TOP_LEVEL_FILES
    )
    files = [
        path
        for path in vault_dir.rglob("*")
        if path.is_file() and not {".migration", ".obsidian"}.intersection(path.relative_to(vault_dir).parts)
    ]
    markdown_files = [path for path in files if path.suffix.lower() == ".md"]
    report.markdown_files = len(markdown_files)
    report.asset_files = len(files) - report.markdown_files

    casefolded: dict[str, list[str]] = defaultdict(list)
    for path in files:
        relative = path.relative_to(vault_dir).as_posix()
        casefolded[relative.casefold()].append(relative)
    report.duplicate_paths = sorted(
        " | ".join(paths) for paths in casefolded.values() if len(paths) > 1
    )

    source_ids: Counter[tuple[str, str]] = Counter()
    all_markdown = {path.resolve() for path in markdown_files}
    markdown_by_stem: dict[str, list[Path]] = defaultdict(list)
    for path in markdown_files:
        markdown_by_stem[path.stem.casefold()].append(path.resolve())

    for note in markdown_files:
        relative_note = note.relative_to(vault_dir).as_posix()
        text = note.read_text(encoding="utf-8-sig")
        properties, error = _read_frontmatter(text)
        if error:
            report.invalid_properties.append(f"{relative_note}: {error}")
        elif properties:
            source = properties.get("source")
            source_id = properties.get("source_id") or properties.get("conversation_id")
            if source and source_id:
                source_ids[(str(source), str(source_id))] += 1

        for link in iter_local_links(text):
            report.local_links += 1
            is_chatgpt_record = relative_note.startswith("ChatGPT/conversations/")
            if link.is_wikilink:
                # ChatGPT records preserve arbitrary source text and code. Constructs such
                # as pandas ``df[["column"]]`` are archive content, not generated links.
                if is_chatgpt_record:
                    report.local_links -= 1
                    continue
                if not _wikilink_exists(vault_dir, link.path, markdown_by_stem):
                    report.broken_links.append(f"{relative_note} -> [[{link.raw_target}]]")
                continue

            # The ChatGPT archive contains arbitrary Markdown and programming-language
            # examples. Renderer-owned local links are specifically rooted in its shared
            # assets directory; other relative-looking destinations are preserved prose.
            if is_chatgpt_record and "assets" not in Path(link.path).parts:
                report.local_links -= 1
                continue
            target = resolve_markdown_link(note, link)
            if target.exists():
                continue
            # Suffixless destinations in preserved ChatGPT prose are commonly citation
            # notation or code examples rather than generated archive links.
            if is_chatgpt_record and not Path(link.path).suffix:
                report.local_links -= 1
                continue
            if target.suffix == "" and target.with_suffix(".md") in all_markdown:
                continue
            report.broken_links.append(f"{relative_note} -> {link.raw_target}")

    report.duplicate_source_ids = sorted(
        f"{source}:{source_id}" for (source, source_id), count in source_ids.items() if count > 1
    )
    return report


def _read_frontmatter(text: str) -> tuple[dict[str, Any] | None, str | None]:
    if not text.startswith("---\n"):
        return None, None
    end = text.find("\n---\n", 4)
    if end < 0:
        return None, "frontmatter has no closing delimiter"
    try:
        parsed = yaml.safe_load(text[4:end])
    except yaml.YAMLError as exc:
        return None, str(exc).splitlines()[0]
    if parsed is None:
        return {}, None
    if not isinstance(parsed, dict):
        return None, "frontmatter must be a mapping"
    return parsed, None


def _wikilink_exists(
    vault_dir: Path,
    target: str,
    markdown_by_stem: dict[str, list[Path]],
) -> bool:
    candidate = (vault_dir / target.replace("/", "\\")).resolve()
    if candidate.suffix.lower() != ".md":
        candidate = candidate.with_suffix(".md")
    if candidate.is_file():
        return True
    return bool(markdown_by_stem.get(Path(target).stem.casefold()))
