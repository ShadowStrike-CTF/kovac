# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Field-level edits to a stub made by kovac, for ``update``.

After ``new`` the placeholders are gone, so ``update`` cannot substitute again.
Instead it renders what each known line *should* say from the registry entry,
requires every such line to appear exactly once in its file, and replaces only
the lines whose value changes. Anything else in the files is left byte for
byte, including each line's LF or CRLF ending. A file that does not match the
expected layout is refused (exit 15) before anything is written.
"""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from kovac.core.errors import error

README = "README.md"
PYPROJECT = "pyproject.toml"


@dataclass(frozen=True)
class StubValues:
    """The values kovac renders into a stub's known lines."""

    display: str
    public_line: str
    header: str
    version: str


@dataclass(frozen=True)
class LineChange:
    file: str
    line: int
    """1-based line number."""
    old_raw: bytes
    """The old line's bytes exactly as read, without its line ending."""
    old: str
    new: str

    @property
    def old_sha256(self) -> str:
        return hashlib.sha256(self.old_raw).hexdigest()


@dataclass(frozen=True)
class _Field:
    name: str
    file: str
    template: str


def init_file(import_name: str) -> str:
    return f"src/{import_name}/__init__.py"


def _fields(import_name: str) -> tuple[_Field, ...]:
    return (
        _Field("the display name", README, "# {display}"),
        _Field("the public line", README, "{public_line}"),
        _Field("the description", PYPROJECT, 'description = "{public_line}"'),
        _Field("the version", PYPROJECT, 'version = "{version}"'),
        _Field("the header", init_file(import_name), "# {display} — {header}"),
    )


def _render(template: str, values: StubValues) -> str:
    return template.format(
        display=values.display, public_line=values.public_line, header=values.header, version=values.version
    )


def _split(data: bytes) -> list[bytes]:
    """Lines without their ``\\n``; a trailing ``\\r`` stays on the line's bytes."""
    return data.split(b"\n")


def _strip_cr(raw: bytes) -> bytes:
    return raw[:-1] if raw.endswith(b"\r") else raw


def line_sha256(raw_line: bytes) -> str:
    """The masked-line hash: the raw bytes, one trailing CR removed, no decoding."""
    return hashlib.sha256(_strip_cr(raw_line)).hexdigest()


class StubFiles:
    """The three files ``update`` may change, held in memory."""

    def __init__(self, root: Path, import_name: str) -> None:
        self.root = root
        self.import_name = import_name
        self.names = (README, PYPROJECT, init_file(import_name))
        self.original: dict[str, bytes] = {}
        for name in self.names:
            path = self.path(name)
            try:
                self.original[name] = path.read_bytes()
            except OSError as exc:
                raise error(
                    "layout_unrecognised", field="the file", file=name,
                    pattern_example=f"{name} in {root}",
                ) from exc

    def path(self, name: str) -> Path:
        return self.root.joinpath(*PurePosixPath(name).parts)

    def pyproject_version(self) -> str | None:
        try:
            project = tomllib.loads(self.original[PYPROJECT].decode("utf-8")).get("project", {})
        except (tomllib.TOMLDecodeError, UnicodeDecodeError):
            return None
        version = project.get("version") if isinstance(project, dict) else None
        return version if isinstance(version, str) else None

    def plan(self, old: StubValues, new: StubValues) -> list[LineChange]:
        """Find every known line from ``old`` (exactly once each) and list the changes."""
        changes: list[LineChange] = []
        for field in _fields(self.import_name):
            expected = _render(field.template, old)
            lines = _split(self.original[field.file])
            found = [n for n, raw in enumerate(lines) if _strip_cr(raw) == expected.encode("utf-8")]
            if len(found) != 1:
                raise error(
                    "layout_unrecognised", field=field.name, file=field.file, pattern_example=expected
                )
            wanted = _render(field.template, new)
            if wanted != expected:
                index = found[0]
                changes.append(
                    LineChange(field.file, index + 1, _strip_cr(lines[index]), expected, wanted)
                )
        changes.sort(key=lambda change: (self.names.index(change.file), change.line))
        return changes

    def apply(self, changes: list[LineChange]) -> dict[str, bytes]:
        """The new file contents; each changed line keeps its own line ending."""
        result = dict(self.original)
        for name in self.names:
            mine = [change for change in changes if change.file == name]
            if not mine:
                continue
            lines = _split(result[name])
            for change in mine:
                raw = lines[change.line - 1]
                ending = b"\r" if raw.endswith(b"\r") else b""
                lines[change.line - 1] = change.new.encode("utf-8") + ending
            result[name] = b"\n".join(lines)
        return result

    def check(self, contents: dict[str, bytes], new: StubValues) -> None:
        """Re-parse ``pyproject.toml`` and check the values kovac wrote."""
        try:
            project = tomllib.loads(contents[PYPROJECT].decode("utf-8"))["project"]
        except (tomllib.TOMLDecodeError, UnicodeDecodeError, KeyError) as exc:
            raise error(
                "layout_unrecognised", field="a readable [project] table", file=PYPROJECT,
                pattern_example="[project]",
            ) from exc
        for key, wanted in (("version", new.version), ("description", new.public_line)):
            if project.get(key) != wanted:
                raise error(
                    "layout_unrecognised", field=f"the {key}", file=PYPROJECT,
                    pattern_example=f'{key} = "{wanted}"',
                )

    def changed_files(self, contents: dict[str, bytes]) -> list[str]:
        return [name for name in self.names if contents[name] != self.original[name]]

    def write(self, contents: dict[str, bytes]) -> list[str]:
        """Write the changed files. On any failure every file is put back (exit 15)."""
        changed = self.changed_files(contents)
        try:
            for name in changed:
                self.path(name).write_bytes(contents[name])
        except OSError as exc:
            self.restore()
            raise error(
                "layout_unrecognised", field="a writable file", file=name, pattern_example=str(exc.strerror or exc)
            ) from exc
        return changed

    def restore(self) -> None:
        for name, data in self.original.items():
            try:
                self.path(name).write_bytes(data)
            except OSError:
                pass
