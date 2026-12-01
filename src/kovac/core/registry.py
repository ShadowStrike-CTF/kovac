# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The per-machine record of stubs: ``{KOVAC_HOME}/registry.json``.

Reads never create the file. Writes are atomic (a temp file, then
``os.replace``). A file that cannot be read is never overwritten.
"""

from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path
from typing import Any

from kovac.core.errors import error
from kovac.core.models import HistoryEntry, StubRecord

SCHEMA_VERSION = 2
FILE_NAME = "registry.json"

RECORD_FIELDS = tuple(f.name for f in dataclasses.fields(StubRecord))
HISTORY_FIELDS = tuple(f.name for f in dataclasses.fields(HistoryEntry))
NULLABLE = frozenset({"family", "released_text", "local_path", "template_version", "last_tag"})


def registry_path(home: Path) -> Path:
    return home / FILE_NAME


def _history_from(raw: Any, path: Path, slug: str) -> list[HistoryEntry]:
    if not isinstance(raw, list):
        raise error("registry_corrupt", path=path, reason=f'history of "{slug}" is not a list')
    entries = []
    for item in raw:
        if not isinstance(item, dict):
            raise error("registry_corrupt", path=path, reason=f'a history entry of "{slug}" is not an object')
        entries.append(
            HistoryEntry(
                action=item.get("action", ""),
                at=item.get("at", ""),
                version=item.get("version", ""),
                changed=list(item.get("changed") or []),
                commit=item.get("commit"),
                tag=item.get("tag"),
                kovac_version=item.get("kovac_version", ""),
            )
        )
    return entries


def _record_from(raw: Any, path: Path, schema: int) -> StubRecord:
    if not isinstance(raw, dict) or not isinstance(raw.get("slug"), str):
        raise error("registry_corrupt", path=path, reason="a tools entry has no slug")
    slug = raw["slug"]
    if schema == SCHEMA_VERSION:
        missing = [name for name in RECORD_FIELDS if name not in raw]
        if missing:
            raise error("registry_corrupt", path=path, reason=f'entry "{slug}" lacks {", ".join(missing)}')
    values = {name: raw.get(name) for name in RECORD_FIELDS if name not in ("pending", "history")}
    pending = raw.get("pending") or []
    if not isinstance(pending, list):
        raise error("registry_corrupt", path=path, reason=f'pending of "{slug}" is not a list')
    # A schema 1 entry keeps its family label; its stub_type is dropped. Fields
    # it never had stay None until the entry is migrated. Not built yet.
    return StubRecord(**values, pending=list(pending), history=_history_from(raw.get("history") or [], path, slug))


def record_to_dict(record: StubRecord) -> dict[str, Any]:
    data = dataclasses.asdict(record)
    return {name: data[name] for name in RECORD_FIELDS}


class Registry:
    def __init__(self, path: Path) -> None:
        self.path = path

    @classmethod
    def at_home(cls, home: Path) -> Registry:
        return cls(registry_path(home))

    def read(self) -> tuple[int, list[StubRecord]]:
        """Return ``(schema_version, records)``. A missing file is an empty registry."""
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return SCHEMA_VERSION, []
        except (OSError, UnicodeDecodeError) as exc:
            raise error("registry_corrupt", path=self.path, reason=exc) from exc
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise error("registry_corrupt", path=self.path, reason=exc) from exc
        if not isinstance(data, dict):
            raise error("registry_corrupt", path=self.path, reason="the top level is not an object")
        schema = data.get("schema_version")
        if type(schema) is not int or schema < 1:
            raise error("registry_corrupt", path=self.path, reason="schema_version is missing or not a whole number")
        if schema > SCHEMA_VERSION:
            raise error("registry_newer", path=self.path, n=schema)
        tools = data.get("tools")
        if not isinstance(tools, list):
            raise error("registry_corrupt", path=self.path, reason="tools is not a list")
        records = [_record_from(item, self.path, schema) for item in tools]
        return schema, sorted(records, key=lambda r: r.slug)

    def all(self) -> list[StubRecord]:
        return self.read()[1]

    def get(self, slug: str) -> StubRecord | None:
        return next((r for r in self.all() if r.slug == slug), None)

    def upsert(self, record: StubRecord) -> None:
        """Insert or replace the entry for ``record.slug`` and write the file."""
        _, records = self.read()  # a corrupt or newer file stops here, untouched
        records = [r for r in records if r.slug != record.slug] + [record]
        self._write(records, record)

    def _write(self, records: list[StubRecord], changed: StubRecord) -> None:
        entry_json = json.dumps(record_to_dict(changed), indent=2, ensure_ascii=False)
        for record in records:
            missing = [
                name for name in RECORD_FIELDS
                if name not in NULLABLE and getattr(record, name) is None
            ]
            if missing:
                # Not built yet. Schema 1 entries are to be migrated (asked once)
                # before any write.
                raise error(
                    "registry_write",
                    path=self.path,
                    reason=f'entry "{record.slug}" has no {", ".join(missing)} and must be migrated first',
                    entry=entry_json,
                )
        payload = {
            "schema_version": SCHEMA_VERSION,
            "tools": [record_to_dict(r) for r in sorted(records, key=lambda r: r.slug)],
        }
        text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tmp.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
            os.replace(tmp, self.path)
        except OSError as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise error("registry_write", path=self.path, reason=exc.strerror or exc, entry=entry_json) from exc
