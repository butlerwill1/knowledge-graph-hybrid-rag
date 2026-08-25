from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import urlparse

from bs4 import BeautifulSoup, Tag


@dataclass(slots=True)
class AssetReference:
    tag: Tag
    url: str
    filename_hint: str | None
    kind: str


class OneNoteHtmlParser:
    def parse(self, html: str) -> BeautifulSoup:
        return BeautifulSoup(html, "html.parser")

    def find_asset_references(self, soup: BeautifulSoup) -> list[AssetReference]:
        assets: list[AssetReference] = []

        for image in soup.find_all("img"):
            url = image.get("data-fullres-src") or image.get("src")
            if not url:
                continue
            assets.append(
                AssetReference(
                    tag=image,
                    url=url,
                    filename_hint=self._filename_hint_from_url(url, "image"),
                    kind="image",
                )
            )

        for obj in soup.find_all("object"):
            url = (
                obj.get("data")
                or obj.get("data-attachment")
                or obj.get("data-render-src")
                or obj.get("data-fullres-src")
            )
            if not url:
                continue
            filename_hint = obj.get("data-attachment") or self._filename_hint_from_url(url, "attachment")
            assets.append(
                AssetReference(
                    tag=obj,
                    url=url,
                    filename_hint=filename_hint,
                    kind="attachment",
                )
            )

        return assets

    @staticmethod
    def _filename_hint_from_url(url: str, default_stem: str) -> str:
        parsed = urlparse(url)
        name = PurePosixPath(parsed.path).name
        return name or default_stem
