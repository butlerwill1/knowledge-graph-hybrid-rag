from pathlib import Path
from unittest.mock import Mock

import requests

from app.integrations.notion.client import NotionClient


def response(status: int, payload: dict) -> Mock:
    result = Mock(spec=requests.Response)
    result.status_code = status
    result.headers = {}
    result.url = "https://api.notion.test/request"
    result.json.return_value = payload
    return result


def test_upload_file_creates_sends_and_returns_upload_id(tmp_path: Path):
    image = tmp_path / "diagram.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontents")
    session = Mock(spec=requests.Session)
    session.request.side_effect = [
        response(200, {"id": "upload-id", "status": "pending"}),
        response(200, {"id": "upload-id", "status": "uploaded"}),
    ]
    client = NotionClient(
        "token", base_url="https://api.notion.test/v1/", session=session
    )

    assert client.upload_file(image) == "upload-id"
    create_call, send_call = session.request.call_args_list
    assert create_call.args[:2] == ("POST", "https://api.notion.test/v1/file_uploads")
    assert create_call.kwargs["json"]["mode"] == "single_part"
    assert send_call.args[:2] == (
        "POST",
        "https://api.notion.test/v1/file_uploads/upload-id/send",
    )
    assert "Content-Type" not in send_call.kwargs["headers"]
    assert send_call.kwargs["files"]["file"][0] == "diagram.png"


def test_append_blocks_batches_at_one_hundred():
    session = Mock(spec=requests.Session)
    session.request.side_effect = [
        response(200, {"results": []}),
        response(200, {"results": []}),
    ]
    client = NotionClient(
        "token", base_url="https://api.notion.test/v1/", session=session
    )

    client.append_blocks("page-id", [{"type": "paragraph"}] * 101)

    assert session.request.call_count == 2
    assert len(session.request.call_args_list[0].kwargs["json"]["children"]) == 100
    assert len(session.request.call_args_list[1].kwargs["json"]["children"]) == 1
