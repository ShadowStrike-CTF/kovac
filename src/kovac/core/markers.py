# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The internal-only text check.

The strings to refuse live in one local file, ``{KOVAC_HOME}/internal_markers.txt``,
which the person running kovac writes. kovac never creates, copies or prints it,
and no message ever shows a matched string. A missing or empty file stops the
writing commands before any step (exit 14).

Matching: the text and every list string are normalised the same way (Unicode
NFC, then ``str.casefold()``, then every run of whitespace collapsed to one
space), then each string is looked for as a substring.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from kovac.core.errors import error

FILE_NAME = "internal_markers.txt"

_SPACE_RE = re.compile(r"\s+")


def normalise(text: str) -> str:
    """NFC, casefold, then collapse each run of whitespace to one space."""
    return _SPACE_RE.sub(" ", unicodedata.normalize("NFC", text).casefold())


def markers_path(home: Path) -> Path:
    return home / FILE_NAME


class MarkerList:
    """The loaded list. Its strings are never shown, logged or written."""

    def __init__(self, strings: tuple[str, ...]) -> None:
        self._strings = tuple(s for s in (normalise(raw) for raw in strings) if s.strip())

    def __repr__(self) -> str:  # never show the strings
        return f"MarkerList({len(self._strings)} strings)"

    def __len__(self) -> int:
        return len(self._strings)

    def hit(self, text: str) -> bool:
        """True when ``text`` holds any list string, after normalising both."""
        folded = normalise(text)
        return any(s in folded for s in self._strings)

    def first_hit_line(self, text: str) -> int | None:
        """Line number (from 1) where the first hit starts, or None if there is no hit.

        A string may run over a line break, so lines are joined back before matching.
        """
        lines = text.split("\n")
        end = next(
            (n for n in range(1, len(lines) + 1) if self.hit("\n".join(lines[:n]))),
            None,
        )
        if end is None:
            return None
        return max(start for start in range(1, end + 1) if self.hit("\n".join(lines[start - 1:end])))


def load_markers(home: Path) -> MarkerList:
    """Read the list; a missing, unreadable or empty file is exit 14 (``markers_missing``)."""
    path = markers_path(home)
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise error("markers_missing", path=path) from exc
    strings = tuple(
        line.strip()
        for line in raw.split("\n")
        if line.strip() and not line.strip().startswith("#")
    )
    markers = MarkerList(strings)
    if not len(markers):
        raise error("markers_missing", path=path)
    return markers
