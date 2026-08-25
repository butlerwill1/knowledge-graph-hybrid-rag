from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit


IGNORED_SCHEMES = {
    "data",
    "file",
    "http",
    "https",
    "mailto",
    "obsidian",
    "onenote",
    "tel",
}
FENCED_CODE_PATTERN = re.compile(r"(?ms)^\s*(```|~~~).*?^\s*\1\s*$")
WIKILINK_PATTERN = re.compile(r"!?\[\[([^\]]+)\]\]")


@dataclass(frozen=True, slots=True)
class LocalLink:
    raw_target: str
    path: str
    is_wikilink: bool = False


def iter_local_links(markdown: str) -> list[LocalLink]:
    """Return local Markdown and Obsidian links, excluding code and URL schemes."""
    scrubbed = FENCED_CODE_PATTERN.sub("", markdown)
    links: list[LocalLink] = []

    for target in _markdown_link_targets(scrubbed):
        local = _to_local_link(target)
        if local:
            links.append(local)

    for match in WIKILINK_PATTERN.finditer(scrubbed):
        target = match.group(1).split("|", 1)[0].strip()
        target = target.split("#", 1)[0].strip()
        if target:
            links.append(LocalLink(raw_target=match.group(1), path=unquote(target), is_wikilink=True))

    return links


def resolve_markdown_link(note_path: Path, link: LocalLink) -> Path:
    return (note_path.parent / Path(link.path.replace("/", "\\"))).resolve()


def _to_local_link(target: str) -> LocalLink | None:
    target = target.strip()
    if not target or target.startswith(("#", "/")):
        return None

    split = urlsplit(target)
    if split.scheme.lower() in IGNORED_SCHEMES:
        return None
    if split.scheme or split.netloc:
        return None

    path = unquote(split.path).strip()
    if not path:
        return None
    return LocalLink(raw_target=target, path=path)


def _markdown_link_targets(markdown: str) -> list[str]:
    """Scan balanced Markdown destinations, including paths containing parentheses."""
    targets: list[str] = []
    cursor = 0
    while True:
        marker = markdown.find("](", cursor)
        if marker < 0:
            break
        start = marker + 2
        if start < len(markdown) and markdown[start] == "<":
            end = markdown.find(">", start + 1)
            if end >= 0 and end + 1 < len(markdown) and markdown[end + 1] == ")":
                targets.append(markdown[start + 1 : end])
                cursor = end + 2
                continue

        depth = 1
        escaped = False
        index = start
        while index < len(markdown):
            char = markdown[index]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    targets.append(markdown[start:index])
                    index += 1
                    break
            index += 1
        cursor = max(index, start + 1)
    return targets
