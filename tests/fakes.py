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
    body: bytes | None = None
    max_bytes: int | None = None

    def json(self) -> Any:
        return None if self.body is None else json.loads(self.body.decode("utf-8"))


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

    def request(self, method, url, headers, body=None, *, follow_redirects=True, timeout=10.0, max_bytes=None):
        self.calls.append(Call(method, url, dict(headers), follow_redirects, body, max_bytes))
        answers = self.routes.get((method, url))
        if not answers:
            raise TransportError(f"no fake route for {method} {url}")
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, BaseException):
            raise answer
        if max_bytes is not None:  # as the real client: no more than this is read
            return HttpResponse(answer.status, answer.headers, answer.body[:max_bytes])
        return answer


@dataclass
class RecordingReporter:
    """Keeps every line the core would show, in order, tagged by kind."""

    lines: list[tuple[str, str]] = field(default_factory=list)

    def step(self, mark: str, text: str) -> None:
        self.lines.append(("step", text))

    def info(self, text: str) -> None:
        self.lines.append(("info", text))

    def warning(self, text: str) -> None:
        self.lines.append(("warning", text))

    def texts(self, kind: str | None = None) -> list[str]:
        return [text for k, text in self.lines if kind is None or k == kind]


@dataclass
class ScriptedPrompter:
    """Answers questions from a list, in order, and keeps each prompt shown.

    An answer may be a string, a bool (for confirmations) or an exception
    instance to raise (for example ``KeyboardInterrupt()``).
    """

    answers: list[Any] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)

    def at_terminal(self) -> bool:
        """A scripted answer stands for a person typing it."""
        return True

    def _next(self, prompt: str) -> Any:
        self.prompts.append(prompt)
        if not self.answers:
            raise AssertionError(f"no scripted answer for prompt: {prompt!r}")
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def ask(self, prompt: str) -> str:
        return str(self._next(prompt))

    def confirm(self, prompt: str) -> bool:
        answer = self._next(prompt)
        if isinstance(answer, bool):
            return answer
        return str(answer).strip().lower() in ("y", "yes")
