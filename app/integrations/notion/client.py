from __future__ import annotations

import mimetypes
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import requests


class NotionApiError(RuntimeError):
    """Raised when the Notion API returns an unrecoverable response."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class NotionClient:
    def __init__(
        self,
        token: str,
        *,
        api_version: str = "2026-03-11",
        base_url: str = "https://api.notion.com/v1/",
        timeout_seconds: int = 60,
        max_retries: int = 5,
        session: requests.Session | None = None,
    ) -> None:
        if not token.strip():
            raise ValueError("A Notion API token is required.")
        self._token = token.strip()
        self._api_version = api_version
        self._base_url = base_url.rstrip("/") + "/"
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._session = session or requests.Session()

    def create_child_page(self, parent_page_id: str, title: str) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "pages",
            json={
                "parent": {"type": "page_id", "page_id": parent_page_id},
                "properties": {
                    "title": {
                        "type": "title",
                        "title": [{"type": "text", "text": {"content": title}}],
                    }
                },
            },
        )

    def replace_page_content(self, page_id: str, title: str) -> dict[str, Any]:
        return self._request_json(
            "PATCH",
            f"pages/{page_id}",
            json={
                "properties": {
                    "title": {
                        "type": "title",
                        "title": [{"type": "text", "text": {"content": title}}],
                    }
                },
                "erase_content": True,
            },
        )

    def move_page_to_trash(self, page_id: str) -> dict[str, Any]:
        return self._request_json(
            "PATCH",
            f"pages/{page_id}",
            json={"in_trash": True},
        )

    def append_blocks(self, page_id: str, blocks: list[dict[str, Any]]) -> None:
        for index in range(0, len(blocks), 100):
            self._request_json(
                "PATCH",
                f"blocks/{page_id}/children",
                json={
                    "children": blocks[index : index + 100],
                    "position": {"type": "end"},
                },
            )

    def upload_file(self, path: Path) -> str:
        path = path.resolve()
        if not path.is_file():
            raise FileNotFoundError(path)
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        size_bytes = path.stat().st_size
        if size_bytes <= 20 * 1024 * 1024:
            upload = self._create_file_upload(
                mode="single_part",
                filename=path.name,
                content_type=content_type,
            )
            with path.open("rb") as file_handle:
                completed = self._request_json(
                    "POST",
                    f"file_uploads/{upload['id']}/send",
                    files={"file": (path.name, file_handle, content_type)},
                )
            self._require_uploaded(completed, path)
            return str(upload["id"])

        part_size = 20 * 1024 * 1024
        part_count = (size_bytes + part_size - 1) // part_size
        upload = self._create_file_upload(
            mode="multi_part",
            filename=path.name,
            content_type=content_type,
            number_of_parts=part_count,
        )
        with path.open("rb") as file_handle:
            for part_number in range(1, part_count + 1):
                chunk = file_handle.read(part_size)
                self._request_json(
                    "POST",
                    f"file_uploads/{upload['id']}/send",
                    files={"file": (path.name, chunk, content_type)},
                    data={"part_number": str(part_number)},
                )
        completed = self._request_json(
            "POST",
            f"file_uploads/{upload['id']}/complete",
            json={},
        )
        self._require_uploaded(completed, path)
        return str(upload["id"])

    def _create_file_upload(
        self,
        *,
        mode: str,
        filename: str,
        content_type: str,
        number_of_parts: int | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "mode": mode,
            "filename": filename,
            "content_type": content_type,
        }
        if number_of_parts is not None:
            body["number_of_parts"] = number_of_parts
        return self._request_json("POST", "file_uploads", json=body)

    @staticmethod
    def _require_uploaded(payload: dict[str, Any], path: Path) -> None:
        if payload.get("status") != "uploaded":
            raise NotionApiError(
                f"Notion did not finish uploading {path.name}: {payload.get('status')}"
            )

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        data: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        url = urljoin(self._base_url, path.lstrip("/"))
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Notion-Version": self._api_version,
        }
        if files is None:
            headers["Content-Type"] = "application/json"

        response: requests.Response | None = None
        for attempt in range(self._max_retries + 1):
            response = self._session.request(
                method,
                url,
                headers=headers,
                json=json,
                files=files,
                data=data,
                timeout=self._timeout_seconds,
            )
            if response.status_code < 400:
                return response.json()
            if response.status_code not in {429, 500, 502, 503, 504}:
                raise NotionApiError(
                    self._format_error(response), status_code=response.status_code
                )
            if attempt >= self._max_retries:
                break
            retry_after = response.headers.get("Retry-After", "")
            delay = float(retry_after) if retry_after.isdigit() else min(2**attempt, 30)
            time.sleep(delay)

        assert response is not None
        raise NotionApiError(
            f"Notion request exhausted retries: {method} {url}",
            status_code=response.status_code,
        )

    @staticmethod
    def _format_error(response: requests.Response) -> str:
        try:
            detail = response.json()
        except ValueError:
            detail = response.text
        return f"Notion API error {response.status_code} for {response.url}: {detail}"
