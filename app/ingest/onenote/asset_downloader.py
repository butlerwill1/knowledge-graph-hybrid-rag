from __future__ import annotations

import mimetypes
from collections import defaultdict
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlparse

from bs4 import BeautifulSoup

from app.ingest.onenote.graph_client import GraphClient
from app.ingest.onenote.html_parser import AssetReference
from app.ingest.onenote.models import DownloadedAsset


class AssetDownloader:
    def __init__(self, graph_client: GraphClient) -> None:
        self._graph_client = graph_client

    def download_assets(
        self,
        soup: BeautifulSoup,
        asset_references: list[AssetReference],
        assets_dir: Path,
    ) -> list[DownloadedAsset]:
        downloaded_assets: list[DownloadedAsset] = []
        used_names: dict[str, int] = defaultdict(int)

        if not asset_references:
            return downloaded_assets

        assets_dir.mkdir(parents=True, exist_ok=True)

        for asset in asset_references:
            payload, content_type = self._graph_client.download_resource(asset.url)
            filename = self._build_filename(asset.filename_hint, content_type, used_names)
            asset_path = assets_dir / filename
            asset_path.write_bytes(payload)
            relative_posix_path = PurePosixPath(assets_dir.name, filename).as_posix()

            if asset.kind == "image":
                asset.tag["src"] = relative_posix_path
                for attribute_name in ("data-fullres-src", "data-render-src", "srcset"):
                    asset.tag.attrs.pop(attribute_name, None)
            else:
                replacement = soup.new_tag("a", href=relative_posix_path)
                replacement.string = filename
                asset.tag.replace_with(replacement)

            downloaded_assets.append(
                DownloadedAsset(
                    original_url=asset.url,
                    relative_path=relative_posix_path,
                    content_type=content_type,
                    size_bytes=len(payload),
                    filename=filename,
                )
            )

        return downloaded_assets

    @staticmethod
    def _build_filename(
        filename_hint: str | None,
        content_type: str | None,
        used_names: dict[str, int],
    ) -> str:
        parsed_hint = unquote(filename_hint or "asset")
        base_name = Path(parsed_hint).name or "asset"
        stem = Path(base_name).stem or "asset"
        suffix = Path(base_name).suffix

        if not suffix and content_type:
            guessed = mimetypes.guess_extension(content_type.split(";")[0].strip())
            suffix = guessed or ""

        candidate = f"{stem}{suffix}"
        used_names[candidate.lower()] += 1
        occurrence = used_names[candidate.lower()]
        if occurrence == 1:
            return candidate
        return f"{stem}-{occurrence}{suffix}"
