# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Terminal output: error, warning and result lines, and the list table."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, TextIO

from kovac.core.errors import KovacError
from kovac.core.handover import date_shown
from kovac.core.models import GitHubState, GitHubStatus, PyPIState, PyPIStatus, StubRecord
from kovac.core.new import pending_word
from kovac.core.pypi import AVAILABLE_CAVEAT

RED = "\033[31m"
YELLOW = "\033[33m"
RESET = "\033[0m"

LIST_COLUMNS = ("SLUG", "DISPLAY", "TIER", "ORIGIN", "OWNER", "TEXT", "VERSION", "UPDATED", "GITHUB", "PENDING")
#: The same columns as labels, for a row shown as a block on a narrow screen.
LIST_LABELS = ("Slug", "Display", "Tier", "Origin", "Owner", "Text", "Version", "Updated", "GitHub", "Pending")
#: Shown in the GITHUB column while creating the repository is still a pending step.
NOT_CREATED = "(not created yet)"
#: Shown under the list, after a blank line: what the PENDING column counts and where to see the steps.
#: Two lines, each within an 80-column screen.
PENDING_NOTE = ("PENDING counts the steps still to do for each stub.", "To see one stub's steps, run: kovac list <slug>.")


def colour_enabled(stream: TextIO, no_color: bool, env: Mapping[str, str]) -> bool:
    if no_color or "NO_COLOR" in env:
        return False
    isatty = getattr(stream, "isatty", None)
    return bool(isatty and isatty())


class Terminal:
    def __init__(self, out: TextIO, err: TextIO, colour: bool, width: int | None = None) -> None:
        self.out = out
        self.err = err
        self.colour = colour
        #: The screen width when output goes to a terminal; None when it is piped or saved.
        self.width = width

    def _paint(self, text: str, code: str) -> str:
        return f"{code}{text}{RESET}" if self.colour else text

    def line(self, text: str = "") -> None:
        self.out.write(text + "\n")

    def note(self, text: str) -> None:
        self.err.write(text + "\n")

    def warning(self, message: str) -> None:
        self.err.write(f"{self._paint('kovac: warning:', YELLOW)} {message}\n")

    def error(self, exc: KovacError) -> None:
        self.err.write(f"{self._paint('kovac: error:', RED)} {exc.message}\n")
        if exc.hint:
            hint_lines = exc.hint.split("\n")
            self.err.write(f"  hint: {hint_lines[0]}\n")
            for extra in hint_lines[1:]:
                self.err.write(extra + "\n")
        for detail in exc.details:
            self.err.write(detail + "\n")


# --- check ------------------------------------------------------------------------

INDENT = " " * 8


def _owners_text(status: PyPIStatus) -> str:
    if not status.owners:
        return "unknown"
    text = ", ".join(f"{owner.name} ({owner.role})" for owner in status.owners)
    if status.owners_from_metadata:
        text += " (package metadata, not PyPI account)"
    return text


def pypi_lines(status: PyPIStatus) -> list[str]:
    if status.state == PyPIState.AVAILABLE_UNCONFIRMED:
        return ["PyPI:   available — not found on PyPI", INDENT + AVAILABLE_CAVEAT]
    if status.state == PyPIState.UNKNOWN:
        return [f"PyPI:   unknown — {status.reason or 'no answer'}"]
    upload = status.last_upload[:10] if status.last_upload else "unknown"
    lines = [
        f"PyPI:   taken — owners: {_owners_text(status)}; "
        f"latest {status.latest_version or 'unknown'}, last upload {upload}"
    ]
    if status.organization:
        lines.append(f"{INDENT}Organisation: {status.organization}")
    return lines


def github_line(status: GitHubStatus, org: str, repo: str) -> str:
    name = f"{org}/{repo}"
    if status.state == GitHubState.NOT_CHECKED:
        return "GitHub: not checked (GITHUB_TOKEN not set)"
    if status.state == GitHubState.ABSENT:
        return f"GitHub: {name} — name free"
    if status.state == GitHubState.EXISTS_EMPTY:
        return f"GitHub: {name} — exists but is empty"
    if status.state == GitHubState.EXISTS:
        detail = status.reason or status.url or "exists"
        return f"GitHub: {name} — exists ({detail})"
    return f"GitHub: unknown — {status.reason or 'no answer'}"


def check_json(slug: str, pypi: PyPIStatus, github: GitHubStatus) -> dict[str, Any]:
    return {
        "slug": slug,
        "pypi": {
            "state": str(pypi.state),
            "owners": [{"name": o.name, "role": o.role} for o in pypi.owners],
            "organization": pypi.organization,
            "latest_version": pypi.latest_version,
            "last_upload": pypi.last_upload,
        },
        "github": {"state": str(github.state), "url": github.url},
    }


# --- list ---------------------------------------------------------------------------

def _cell(value: Any) -> str:
    return "?" if value is None else str(value)


def list_rows(records: list[StubRecord]) -> list[tuple[str, ...]]:
    rows = []
    for r in records:
        github = f"{r.github_org}/{r.repo}" if r.github_org and r.repo else "?"
        if "github_repo" in (r.pending or []):
            github = f"{github} {NOT_CREATED}"
        rows.append(
            (
                r.slug, _cell(r.display_name), _cell(r.tier), _cell(r.origin), _cell(r.owner),
                _cell(r.public_text), _cell(r.version), date_shown(r.updated_at) or "?", github,
                str(len(r.pending or [])),
            )
        )
    return rows


def pending_lines(record: StubRecord, guide: Path | None) -> list[str]:
    """One stub's steps still to do, numbered, in the words ``new`` uses, each with the
    short name ``kovac done`` takes. The last line names the stub's newest handover
    guide, when there is one."""
    name = f"{record.display_name or record.slug} ({record.slug})"
    steps = record.pending or []
    if not steps:
        return [f"{name}: no steps still to do."]
    lines = [f"{name}: {len(steps)} {'step' if len(steps) == 1 else 'steps'} still to do."]
    lines += [f"  {number}. {pending_word(key)} ({key})" for number, key in enumerate(steps, 1)]
    if guide is not None:
        lines.append(f"The handover guide {guide.name} in {guide.parent} says how to do each one.")
    return lines


def table(rows: list[tuple[str, ...]], columns: tuple[str, ...] = LIST_COLUMNS) -> list[str]:
    widths = [max(len(c[i]) for c in [columns, *rows]) for i in range(len(columns))]
    return [
        "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip()
        for row in [columns, *rows]
    ]


def blocks(rows: list[tuple[str, ...]], labels: tuple[str, ...]) -> list[str]:
    """Each row as a block: its first cell alone, then one ``Label: value`` line per
    other cell, with a blank line between blocks."""
    pad = max(len(label) for label in labels[1:]) + 1
    out: list[str] = []
    for number, row in enumerate(rows):
        if number:
            out.append("")
        out.append(row[0])
        out += [f"  {(label + ':').ljust(pad)}  {cell}" for label, cell in zip(labels[1:], row[1:])]
    return out


def fit(
    rows: list[tuple[str, ...]], columns: tuple[str, ...], labels: tuple[str, ...],
    width: int | None, indent: int = 0,
) -> list[str]:
    """The table when it fits the screen (or the output is not a screen), otherwise
    one block per row, so nothing wraps across columns. ``indent`` is what the
    caller puts before each line."""
    lines = table(rows, columns)
    if width is None or not rows or max(len(line) for line in lines) + indent <= width:
        return lines
    return blocks(rows, labels)
