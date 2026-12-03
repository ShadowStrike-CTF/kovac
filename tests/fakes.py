# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Test doubles. No test reaches the network."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from kovac.core.http import HttpResponse, TransportError
from kovac.core.markers import MarkerList

# A made-up internal-only string for tests. It is not, and does not paraphrase,
# any real one; the real list lives only on the machine that runs kovac.
MADE_UP_MARKER = "Zebra Quill Example Notice"


def made_up_markers() -> MarkerList:
    return MarkerList((MADE_UP_MARKER,))


def response(status: int, data: Any = None, headers: Mapping[str, str] | None = None) -> HttpResponse:
    body = b"" if data is None else json.dumps(data).encode("utf-8")
    return HttpResponse(status, dict(headers or {}), body)


@dataclass
class Call:
    method: str
    url: str
    headers: dict[str, str]
    follow_redirects: bool


@dataclass
class FakeHttp:
    """Answers by (method, url). A list of answers is used in order; the last one repeats.

    An answer may be an ``HttpResponse`` or an exception instance to raise.
    """

    routes: dict[tuple[str, str], Any] = field(default_factory=dict)
    calls: list[Call] = field(default_factory=list)

    def add(self, method: str, url: str, *answers: Any) -> FakeHttp:
        self.routes[(method, url)] = list(answers)
        return self

    def request(self, method, url, headers, body=None, *, follow_redirects=True, timeout=10.0):
        self.calls.append(Call(method, url, dict(headers), follow_redirects))
        answers = self.routes.get((method, url))
        if not answers:
            raise TransportError(f"no fake route for {method} {url}")
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer
