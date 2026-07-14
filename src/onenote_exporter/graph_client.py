from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import urljoin

import requests

from onenote_exporter.config import ExportConfig


LOGGER = logging.getLogger(__name__)


class GraphApiError(RuntimeError):
    """Raised when the Microsoft Graph API returns an unrecoverable error."""


class GraphClient:
    def __init__(
        self,
        config: ExportConfig,
        token_provider: Callable[[], str],
        session: requests.Session | None = None,
    ) -> None:
        self._config = config
        self._token_provider = token_provider
        self._session = session or requests.Session()
        self._session.headers.update(
            {
                "User-Agent": config.user_agent,
                "Accept": "application/json",
            }
        )

    def list_notebooks(self) -> list[dict[str, Any]]:
        return list(self.iter_collection("/me/onenote/notebooks"))

    def list_sections_for_notebook(self, notebook_id: str) -> list[dict[str, Any]]:
        return list(self.iter_collection(f"/me/onenote/notebooks/{notebook_id}/sections"))

    def list_section_groups_for_notebook(self, notebook_id: str) -> list[dict[str, Any]]:
        return list(self.iter_collection(f"/me/onenote/notebooks/{notebook_id}/sectionGroups"))

    def list_sections_for_section_group(self, section_group_id: str) -> list[dict[str, Any]]:
        return list(
            self.iter_collection(f"/me/onenote/sectionGroups/{section_group_id}/sections")
        )

    def list_child_section_groups(self, section_group_id: str) -> list[dict[str, Any]]:
        return list(
            self.iter_collection(f"/me/onenote/sectionGroups/{section_group_id}/sectionGroups")
        )

    def list_pages_for_section(self, section_id: str) -> list[dict[str, Any]]:
        return list(
            self.iter_collection(
                f"/me/onenote/sections/{section_id}/pages",
                params={
                    "$orderby": "createdDateTime",
                    "$select": ",".join(
                        [
                            "id",
                            "title",
                            "createdDateTime",
                            "lastModifiedDateTime",
                            "order",
                            "level",
                            "links",
                        ]
                    ),
                    "pagelevel": "true",
                },
            )
        )

    def get_page_content(self, page_id: str) -> str:
        response = self._request(
            "GET",
            f"/me/onenote/pages/{page_id}/content",
            params={"includeIDs": "true"},
            accept="text/html",
        )
        return response.text

    def download_resource(self, resource_url: str) -> tuple[bytes, str | None]:
        response = self._request("GET", resource_url, accept="*/*")
        return response.content, response.headers.get("Content-Type")

    def iter_collection(
        self,
        path_or_url: str,
        *,
        params: dict[str, str] | None = None,
    ) -> Iterator[dict[str, Any]]:
        next_url: str | None = path_or_url
        next_params = params

        while next_url:
            response = self._request("GET", next_url, params=next_params)
            payload = response.json()
            for item in payload.get("value", []):
                yield item
            next_url = payload.get("@odata.nextLink")
            next_params = None

    def _request(
        self,
        method: str,
        path_or_url: str,
        *,
        params: dict[str, str] | None = None,
        accept: str | None = None,
    ) -> requests.Response:
        url = self._resolve_url(path_or_url)
        headers = {"Authorization": f"Bearer {self._token_provider()}"}
        if accept:
            headers["Accept"] = accept

        for attempt in range(1, self._config.max_retries + 1):
            response = self._session.request(
                method=method,
                url=url,
                headers=headers,
                params=params,
                timeout=self._config.timeout_seconds,
            )

            if response.status_code < 400:
                return response

            if response.status_code in {429, 500, 502, 503, 504}:
                delay = self._retry_delay_seconds(response, attempt)
                LOGGER.warning(
                    "Graph request failed with %s for %s. Retrying in %.1fs (%s/%s).",
                    response.status_code,
                    url,
                    delay,
                    attempt,
                    self._config.max_retries,
                )
                time.sleep(delay)
                continue

            raise GraphApiError(self._format_error(response))

        raise GraphApiError(f"Graph request exhausted retries: {method} {url}")

    def _resolve_url(self, path_or_url: str) -> str:
        if path_or_url.startswith("http://") or path_or_url.startswith("https://"):
            return path_or_url
        return urljoin(f"{self._config.graph_base_url}/", path_or_url.lstrip("/"))

    @staticmethod
    def _retry_delay_seconds(response: requests.Response, attempt: int) -> float:
        retry_after = response.headers.get("Retry-After")
        if retry_after and retry_after.isdigit():
            return float(retry_after)
        return min(2**attempt, 30)

    @staticmethod
    def _format_error(response: requests.Response) -> str:
        try:
            payload = response.json()
        except ValueError:
            payload = response.text
        return f"Graph API error {response.status_code} for {response.url}: {payload}"
