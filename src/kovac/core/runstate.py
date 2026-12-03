# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The run journal: what a ``new`` or ``update`` run has done so far.

``{KOVAC_HOME}/runs/{slug}.{command}.json`` holds the run's inputs, each
completed step with the data later steps need, and the failed step if any.
It is written after every step (atomically), kept when a run fails or is
interrupted, and deleted when the run finishes. ``--resume`` reads it back.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kovac.core.errors import error

SCHEMA_VERSION = 1
COMMANDS = ("new", "update")


def journal_path(home: Path, slug: str, command: str) -> Path:
    if command not in COMMANDS:
        raise ValueError(f"no journal for command {command!r}")
    return home / "runs" / f"{slug}.{command}.json"


@dataclass
class RunJournal:
    path: Path
    command: str
    slug: str
    started_at: str
    inputs: dict[str, Any]
    completed: list[dict[str, Any]] = field(default_factory=list)
    failed: dict[str, Any] | None = None

    # --- opening ----------------------------------------------------------------------

    @classmethod
    def start(cls, home: Path, slug: str, command: str, inputs: dict[str, Any], at: str) -> RunJournal:
        """A new journal. An unfinished run for the same slug is refused (exit 13)."""
        path = journal_path(home, slug, command)
        if path.exists():
            raise error("journal_exists", command=command, slug=slug, journal_path=path)
        journal = cls(path, command, slug, at, dict(inputs))
        journal.save()
        return journal

    @classmethod
    def resume(cls, home: Path, slug: str, command: str) -> RunJournal:
        """The unfinished run for ``slug``. None to resume is refused (exit 13)."""
        path = journal_path(home, slug, command)
        if not path.exists():
            raise error("no_journal", slug=slug)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise error("journal_corrupt", path=path, reason=_reason(exc)) from exc
        if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
            raise error("journal_corrupt", path=path, reason="unknown schema version")
        if data.get("command") != command or not isinstance(data.get("inputs"), dict):
            raise error("journal_corrupt", path=path, reason="it is not a journal for this command")
        completed = data.get("completed")
        if not isinstance(completed, list) or not all(
            isinstance(entry, dict) and isinstance(entry.get("step"), str) for entry in completed
        ):
            raise error("journal_corrupt", path=path, reason="the completed steps cannot be read")
        return cls(
            path=path,
            command=command,
            slug=slug,
            started_at=str(data.get("started_at", "")),
            inputs=data["inputs"],
            completed=completed,
            failed=data.get("failed") if isinstance(data.get("failed"), dict) else None,
        )

    @staticmethod
    def exists(home: Path, slug: str, command: str) -> bool:
        return journal_path(home, slug, command).exists()

    # --- steps ------------------------------------------------------------------------

    def done(self, step: str) -> dict[str, Any] | None:
        """The data recorded for a completed ``step``, or None if it is not recorded."""
        for entry in self.completed:
            if entry["step"] == step:
                data = entry.get("data")
                return data if isinstance(data, dict) else {}
        return None

    def mark_done(self, step: str, at: str, data: dict[str, Any] | None = None) -> None:
        self.completed = [entry for entry in self.completed if entry["step"] != step]
        self.completed.append({"step": step, "at": at, "data": dict(data or {})})
        if self.failed is not None and self.failed.get("step") == step:
            self.failed = None
        self.save()

    def mark_failed(self, step: str, at: str, code: int, message: str) -> None:
        self.failed = {"step": step, "at": at, "error_code": int(code), "message": message}
        self.save()

    # --- the file ---------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "command": self.command,
            "slug": self.slug,
            "started_at": self.started_at,
            "inputs": self.inputs,
            "completed": self.completed,
            "failed": self.failed,
        }

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n"
        handle, tmp = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def delete(self) -> None:
        self.path.unlink(missing_ok=True)


def _reason(exc: BaseException) -> str:
    if isinstance(exc, OSError):
        return exc.strerror or str(exc)
    if isinstance(exc, json.JSONDecodeError):
        return f"not valid JSON at line {exc.lineno}"
    return "not UTF-8 text"
