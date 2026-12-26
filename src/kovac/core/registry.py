# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The per-machine record of stubs: ``{KOVAC_HOME}/registry.json``.

Reads never create the file. Writes are atomic (a temp file, then
``os.replace``). A file that cannot be read is never overwritten.

Schema 3 adds optional keys to an entry (``adopted``, ``development``,
``dev_repos``) and a top-level ``inventory`` section of facts written by
``kovac inventory --record``. Every write keeps that section as it was unless
the write replaces it. Schema 2 files are read as they are; no file needs
migrating, because the new keys are optional. ``confirmed_by_hand``, written by
``kovac done``, and ``checked_by_kovac``, written by ``kovac verify``, are optional
in the same way and keep schema 3.
"""

from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path
from typing import Any

from kovac.core.errors import error
from kovac.core.models import HistoryEntry, StubRecord

SCHEMA_VERSION = 3
FILE_NAME = "registry.json"
INVENTORY = "inventory"

RECORD_FIELDS = tuple(f.name for f in dataclasses.fields(StubRecord))
#: Keys an entry may leave out (schema 3); written only when set.
OPTIONAL_FIELDS = frozenset({"adopted", "development", "dev_repos", "confirmed_by_hand", "checked_by_kovac"})
REQUIRED_FIELDS = tuple(name for name in RECORD_FIELDS if name not in OPTIONAL_FIELDS)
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
    if schema >= 2:
        missing = [name for name in REQUIRED_FIELDS if name not in raw]
        if missing:
            raise error("registry_corrupt", path=path, reason=f'entry "{slug}" lacks {", ".join(missing)}')
    values = {name: raw.get(name) for name in RECORD_FIELDS if name not in ("pending", "history", "dev_repos")}
    dev_repos = raw.get("dev_repos")
    if dev_repos is not None and (not isinstance(dev_repos, list) or not all(isinstance(p, str) for p in dev_repos)):
        raise error("registry_corrupt", path=path, reason=f'dev_repos of "{slug}" is not a list of paths')
    for name in ("confirmed_by_hand", "checked_by_kovac"):
        steps = raw.get(name)
        if steps is not None and (not isinstance(steps, list) or not all(
            isinstance(item, dict) and isinstance(item.get("step"), str) and isinstance(item.get("on"), str)
            for item in steps
        )):
            raise error("registry_corrupt", path=path, reason=f'{name} of "{slug}" is not a list')
    pending = raw.get("pending") or []
    if not isinstance(pending, list):
        raise error("registry_corrupt", path=path, reason=f'pending of "{slug}" is not a list')
    # A schema 1 entry keeps its family label; its stub_type is dropped. Fields
    # it never had stay None until the entry is migrated. Not built yet.
    return StubRecord(
        **values, pending=list(pending), history=_history_from(raw.get("history") or [], path, slug),
        dev_repos=None if dev_repos is None else list(dev_repos),
    )


def record_to_dict(record: StubRecord) -> dict[str, Any]:
    data = dataclasses.asdict(record)
    return {
        name: data[name] for name in RECORD_FIELDS
        if not (name in OPTIONAL_FIELDS and data[name] is None)
    }


class Registry:
    def __init__(self, path: Path) -> None:
        self.path = path

    @classmethod
    def at_home(cls, home: Path) -> Registry:
        return cls(registry_path(home))

    def read(self) -> tuple[int, list[StubRecord]]:
        """Return ``(schema_version, records)``. A missing file is an empty registry."""
        schema, records, _ = self._read_all()
        return schema, records

    def inventory(self) -> list[dict[str, Any]]:
        """The facts last written by ``kovac inventory --record`` (empty if none)."""
        return self._read_all()[2] or []

    def _read_all(self) -> tuple[int, list[StubRecord], list[dict[str, Any]] | None]:
        """Schema, entries, and the inventory section (None when the file has none)."""
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return SCHEMA_VERSION, [], None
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
        inventory = data.get(INVENTORY)
        if inventory is not None and (
            not isinstance(inventory, list) or not all(isinstance(item, dict) for item in inventory)
        ):
            raise error("registry_corrupt", path=self.path, reason="inventory is not a list of objects")
        return schema, sorted(records, key=lambda r: r.slug), inventory

    def all(self) -> list[StubRecord]:
        return self.read()[1]

    def get(self, slug: str) -> StubRecord | None:
        return next((r for r in self.all() if r.slug == slug), None)

    def upsert(self, record: StubRecord) -> None:
        """Insert or replace the entry for ``record.slug`` and write the file."""
        _, records, inventory = self._read_all()  # a corrupt or newer file stops here, untouched
        records = [r for r in records if r.slug != record.slug] + [record]
        self._write(records, inventory, json.dumps(record_to_dict(record), indent=2, ensure_ascii=False))

    def replace_inventory(self, rows: list[dict[str, Any]]) -> None:
        """Replace the whole ``inventory`` section; the stub entries stay as they are."""
        _, records, _ = self._read_all()  # a corrupt or newer file stops here, untouched
        self._write(records, list(rows), json.dumps({INVENTORY: rows}, indent=2, ensure_ascii=False))

    def _write(self, records: list[StubRecord], inventory: list[dict[str, Any]] | None, entry_json: str) -> None:
        for record in records:
            missing = [
                name for name in REQUIRED_FIELDS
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
        payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "tools": [record_to_dict(r) for r in sorted(records, key=lambda r: r.slug)],
        }
        if inventory is not None:
            payload[INVENTORY] = inventory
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
