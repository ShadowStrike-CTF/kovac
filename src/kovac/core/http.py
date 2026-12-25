# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""A small HTTP layer: a protocol the core depends on, and a stdlib client.

Tests inject a fake that follows the same protocol, so no test needs the
network. The client honours the usual proxy environment variables.
"""

from __future__ import annotations

import http.client
import json
import socket
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

DEFAULT_TIMEOUT = 10.0


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: Mapping[str, str] = field(default_factory=dict)
    """Header names are lower case."""
    body: bytes = b""

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


class TransportError(Exception):
    """No HTTP status at all: DNS, connection, TLS or timeout failure."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class HttpClient(Protocol):
    """``max_bytes``: read no more of the answer than this (None: read all of it)."""

    def request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None = None,
        *,
        follow_redirects: bool = True,
        timeout: float = DEFAULT_TIMEOUT,
        max_bytes: int | None = None,
    ) -> HttpResponse: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


class UrllibClient:
    """``HttpClient`` on ``urllib.request``.

    ``observer`` is told the method and URL of each request (for ``--verbose``);
    it never sees headers, so a token cannot leak through it.
    """

    def __init__(self, observer: Callable[[str, str], None] | None = None) -> None:
        self.observer = observer
        self._follow = urllib.request.build_opener()
        self._no_follow = urllib.request.build_opener(_NoRedirect)

    def request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None = None,
        *,
        follow_redirects: bool = True,
        timeout: float = DEFAULT_TIMEOUT,
        max_bytes: int | None = None,
    ) -> HttpResponse:
        if self.observer is not None:
            self.observer(method, url)
        req = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
        opener = self._follow if follow_redirects else self._no_follow
        try:
            with opener.open(req, timeout=timeout) as response:
                return HttpResponse(response.status, _lower(response.headers), response.read(max_bytes))
        except urllib.error.HTTPError as exc:
            data = exc.read(max_bytes) if exc.fp is not None else b""
            return HttpResponse(exc.code, _lower(exc.headers), data)
        except urllib.error.URLError as exc:
            raise TransportError(_reason(exc.reason)) from exc
        except (TimeoutError, socket.timeout) as exc:
            raise TransportError("timed out") from exc
        # An answer cut short, or one that is not HTTP, is an HTTPException and no OSError.
        except (ssl.SSLError, ConnectionError, OSError, http.client.HTTPException) as exc:
            raise TransportError(_reason(exc)) from exc


def _lower(headers: Any) -> dict[str, str]:
    if headers is None:
        return {}
    return {str(k).lower(): str(v) for k, v in headers.items()}


def _reason(reason: Any) -> str:
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return "timed out"
    if isinstance(reason, OSError) and reason.strerror:
        return reason.strerror
    return str(reason) or reason.__class__.__name__
