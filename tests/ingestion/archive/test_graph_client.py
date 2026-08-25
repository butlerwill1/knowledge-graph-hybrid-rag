from unittest.mock import Mock

from app.ingest.onenote.config import ExportConfig
import pytest

from app.ingest.onenote.graph_client import GraphApiError, GraphClient


def test_requests_are_spaced_by_the_configured_interval(monkeypatch):
    response = Mock(status_code=200)
    session = Mock()
    session.headers = {}
    session.request.return_value = response
    monotonic = iter([100.0, 100.0, 105.0, 110.0])
    sleep = Mock()

    monkeypatch.setattr(
        "app.ingest.onenote.graph_client.time.monotonic", lambda: next(monotonic)
    )
    monkeypatch.setattr("app.ingest.onenote.graph_client.time.sleep", sleep)

    client = GraphClient(
        ExportConfig(client_id="client-id", min_request_interval_seconds=10.0),
        token_provider=lambda: "token",
        session=session,
    )

    client._request("GET", "/first")
    client._request("GET", "/second")

    sleep.assert_called_once_with(5.0)
    assert session.request.call_count == 2


def test_graph_error_exposes_status_code():
    response = Mock(status_code=404, url="https://graph.microsoft.test/missing")
    response.json.return_value = {"error": {"message": "missing"}}
    session = Mock()
    session.headers = {}
    session.request.return_value = response
    client = GraphClient(
        ExportConfig(client_id="client-id", min_request_interval_seconds=0),
        token_provider=lambda: "token",
        session=session,
    )

    with pytest.raises(GraphApiError) as error:
        client._request("GET", "/missing")

    assert error.value.status_code == 404
