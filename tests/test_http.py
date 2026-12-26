# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The stdlib HTTP client, with its opener replaced (no network)."""

from __future__ import annotations

import http.client
import io
import socket
import ssl
import urllib.error
from email.message import Message

import pytest

from kovac.core.http import TransportError, UrllibClient


class _Resp(io.BytesIO):
    def __init__(self, status: int, body: bytes, headers: dict[str, str]):
        super().__init__(body)
        self.status = status
        self.headers = Message()
        for k, v in headers.items():
            self.headers[k] = v


class _Opener:
    def __init__(self, outcome):
        self.outcome = outcome
        self.requests = []

    def open(self, req, timeout):
        self.requests.append((req, timeout))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


def _client(outcome, *, follow=True, observer=None):
    client = UrllibClient(observer=observer)
    opener = _Opener(outcome)
    if follow:
        client._follow = opener
    else:
        client._no_follow = opener
    return client, opener


def test_success_returns_status_headers_and_body():
    client, opener = _client(_Resp(200, b'{"a": 1}', {"Content-Type": "application/json"}))
    result = client.request("GET", "https://example.invalid/x", {"User-Agent": "kovac/1.0.0"})
    assert result.status == 200
    assert result.headers["content-type"] == "application/json"
    assert result.json() == {"a": 1}
    req, timeout = opener.requests[0]
    assert timeout == 10.0
    assert req.get_method() == "GET"
    assert req.get_header("User-agent") == "kovac/1.0.0"


def test_http_error_status_is_a_response_not_an_exception():
    headers = Message()
    headers["X-Ratelimit-Remaining"] = "0"
    err = urllib.error.HTTPError("https://example.invalid/x", 404, "Not Found", headers, io.BytesIO(b'{"message": "Not Found"}'))
    client, _ = _client(err)
    result = client.request("GET", "https://example.invalid/x", {})
    assert result.status == 404
    assert result.headers["x-ratelimit-remaining"] == "0"
    assert result.json() == {"message": "Not Found"}


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (urllib.error.URLError(socket.gaierror(-2, "Name or service not known")), "Name or service not known"),
        (urllib.error.URLError(TimeoutError("timed out")), "timed out"),
        (TimeoutError(), "timed out"),
        (ssl.SSLError("certificate verify failed"), "certificate verify failed"),
        (ConnectionResetError(104, "Connection reset by peer"), "Connection reset by peer"),
        (http.client.IncompleteRead(b"abc", 5), "IncompleteRead"),
        (http.client.RemoteDisconnected("closed"), "closed"),
    ],
)
def test_transport_failures_raise_transport_error(exc, reason):
    client, _ = _client(exc)
    with pytest.raises(TransportError) as info:
        client.request("GET", "https://example.invalid/x", {})
    assert reason in info.value.reason


def test_no_more_than_max_bytes_is_read():
    client, _ = _client(_Resp(200, b"0123456789", {}))
    assert client.request("GET", "https://example.invalid/x", {}, max_bytes=4).body == b"0123"
    error = urllib.error.HTTPError("https://example.invalid/x", 500, "Error", Message(), io.BytesIO(b"0123456789"))
    client, _ = _client(error)
    assert client.request("GET", "https://example.invalid/x", {}, max_bytes=4).body == b"0123"


def test_no_follow_uses_the_non_redirecting_opener():
    client, opener = _client(_Resp(301, b"", {}), follow=False)
    assert client.request("GET", "https://example.invalid/x", {}, follow_redirects=False).status == 301
    assert len(opener.requests) == 1


def test_observer_sees_method_and_url_only():
    seen = []
    client, _ = _client(_Resp(200, b"", {}), observer=lambda m, u: seen.append((m, u)))
    client.request("GET", "https://example.invalid/x", {"Authorization": "Bearer secret-value"})
    assert seen == [("GET", "https://example.invalid/x")]
