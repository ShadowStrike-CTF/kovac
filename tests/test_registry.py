# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The stub registry."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from kovac.core import registry as reg
from kovac.core.errors import RegistryError
from kovac.core.models import HistoryEntry, StubRecord
from kovac.core.registry import Registry


def _record(slug: str = "demo-tool", **changes) -> StubRecord:
    values = dict(
        slug=slug, import_name=slug.replace("-", "_"), display_name="Démo Tool", tier=2, origin="c",
        owner="strategos", family=None, public_text="walled", released_text=None, rules_version="6",
        version="0.0.1", github_org="Example-Org", repo=slug, github_url=f"https://github.com/Example-Org/{slug}",
        local_path=None, template_version="1.0.15", created_at="2026-12-01T10:00:00+11:00",
        updated_at="2026-12-01T10:00:00+11:00", last_tag=None, pending=["tag"],
        history=[HistoryEntry("new", "2026-12-01T10:00:00+11:00", "0.0.1", [], "a" * 40, None, "1.0.0")],
    )
    values.update(changes)
    return StubRecord(**values)


@pytest.fixture
def registry(tmp_path: Path) -> Registry:
    return Registry.at_home(tmp_path / "home")


def test_location_is_kovac_home(tmp_path):
    assert Registry.at_home(tmp_path).path == tmp_path / "registry.json"


def test_missing_file_is_an_empty_registry_and_is_not_created(registry):
    assert registry.read() == (3, [])
    assert registry.all() == []
    assert registry.get("demo-tool") is None
    assert not registry.path.parent.exists()


def test_write_format(registry):
    registry.upsert(_record())
    text = registry.path.read_text(encoding="utf-8")
    assert text.endswith("}\n")
    assert "Démo Tool" in text  # stored readably, not as \u escapes
    assert "\r" not in text
    data = json.loads(text)
    assert data["schema_version"] == 3
    assert "inventory" not in data
    assert list(data["tools"][0]) == [
        "slug", "import_name", "display_name", "tier", "origin", "owner", "family", "public_text",
        "released_text", "rules_version", "version", "github_org", "repo", "github_url", "local_path",
        "template_version", "created_at", "updated_at", "last_tag", "pending", "history",
    ]
    assert data["tools"][0]["history"][0] == {
        "action": "new", "at": "2026-12-01T10:00:00+11:00", "version": "0.0.1", "changed": [],
        "commit": "a" * 40, "tag": None, "kovac_version": "1.0.0",
    }
    assert text == json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def test_round_trip_and_sorted_by_slug(registry):
    for slug in ("zeta-stub", "alpha-stub", "mid-stub"):
        registry.upsert(_record(slug))
    assert [r.slug for r in registry.all()] == ["alpha-stub", "mid-stub", "zeta-stub"]
    assert [t["slug"] for t in json.loads(registry.path.read_text(encoding="utf-8"))["tools"]] == [
        "alpha-stub", "mid-stub", "zeta-stub",
    ]
    assert registry.get("mid-stub") == _record("mid-stub")


def test_upsert_replaces_by_slug(registry):
    registry.upsert(_record())
    registry.upsert(_record(display_name="Renamed"))
    records = registry.all()
    assert len(records) == 1
    assert records[0].display_name == "Renamed"


def test_write_is_atomic_and_leaves_no_temp_file(registry, monkeypatch):
    registry.upsert(_record())
    calls = []
    real_replace = os.replace
    monkeypatch.setattr(reg.os, "replace", lambda a, b: calls.append((Path(a).name, Path(b).name)) or real_replace(a, b))
    registry.upsert(_record("other-stub"))
    assert calls == [("registry.json.tmp", "registry.json")]
    assert sorted(p.name for p in registry.path.parent.iterdir()) == ["registry.json"]


def test_failed_replace_keeps_the_old_file_and_prints_the_entry(registry, monkeypatch):
    registry.upsert(_record())
    before = registry.path.read_bytes()

    def boom(a, b):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(reg.os, "replace", boom)
    with pytest.raises(RegistryError) as info:
        registry.upsert(_record("other-stub"))
    assert info.value.exit_code == 11
    assert info.value.message == f"Could not write registry {registry.path}: Permission denied."
    assert info.value.hint.startswith("Add this entry manually:\n{")
    assert json.loads(info.value.hint.split("\n", 1)[1])["slug"] == "other-stub"
    assert registry.path.read_bytes() == before
    assert not registry.path.with_name("registry.json.tmp").exists()


@pytest.mark.parametrize(
    ("content", "reason_part"),
    [
        ("{not json", "Expecting property name"),
        ("[]", "the top level is not an object"),
        ('{"tools": []}', "schema_version is missing"),
        ('{"schema_version": "2", "tools": []}', "schema_version is missing"),
        ('{"schema_version": 2, "tools": {}}', "tools is not a list"),
        ('{"schema_version": 2, "tools": [{"name": "x"}]}', "a tools entry has no slug"),
        ('{"schema_version": 2, "tools": [{"slug": "x"}]}', 'entry "x" lacks import_name'),
    ],
)
def test_corrupt_registry_is_exit_11_and_never_overwritten(registry, content, reason_part):
    registry.path.parent.mkdir(parents=True)
    registry.path.write_text(content, encoding="utf-8")
    with pytest.raises(RegistryError) as info:
        registry.all()
    assert info.value.exit_code == 11
    assert info.value.message.startswith(f"Registry {registry.path} is not valid JSON (")
    assert info.value.message.endswith("); it was not modified.")
    assert reason_part in info.value.message
    with pytest.raises(RegistryError):
        registry.upsert(_record())
    assert registry.path.read_text(encoding="utf-8") == content


def test_newer_schema_is_exit_11(registry):
    registry.path.parent.mkdir(parents=True)
    registry.path.write_text('{"schema_version": 4, "tools": []}', encoding="utf-8")
    with pytest.raises(RegistryError) as info:
        registry.all()
    assert info.value.message == f"Registry {registry.path} was written by a newer kovac (schema 4)."
    assert info.value.hint == "Upgrade kovac."
    with pytest.raises(RegistryError):
        registry.upsert(_record())
    assert "4" in registry.path.read_text(encoding="utf-8")


SCHEMA_1 = {
    "schema_version": 1,
    "tools": [
        {
            "slug": "old-stub", "import_name": "old_stub", "display_name": "Old Stub",
            "family": "sample-family", "stub_type": "concept", "version": "0.0.1",
            "github_org": "Example-Org", "repo": "old-stub",
            "github_url": "https://github.com/Example-Org/old-stub", "local_path": None,
            "template_version": "1.0.12", "created_at": "2026-11-01T10:00:00+11:00",
            "updated_at": "2026-11-01T10:00:00+11:00", "last_tag": "v0.0.1", "pending": [], "history": [],
        }
    ],
}


def test_schema_1_is_read_with_unknown_fields_left_empty(registry):
    registry.path.parent.mkdir(parents=True)
    registry.path.write_text(json.dumps(SCHEMA_1), encoding="utf-8")
    schema, records = registry.read()
    assert schema == 1
    record = records[0]
    assert record.family == "sample-family"
    assert (record.tier, record.origin, record.owner, record.public_text) == (None, None, None, None)
    assert not hasattr(record, "stub_type")


def test_schema_1_is_not_written_until_migrated(registry):
    registry.path.parent.mkdir(parents=True)
    original = json.dumps(SCHEMA_1)
    registry.path.write_text(original, encoding="utf-8")
    with pytest.raises(RegistryError) as info:
        registry.upsert(_record())
    assert 'entry "old-stub" has no tier, origin, owner, public_text, rules_version and must be migrated first' in info.value.message
    assert registry.path.read_text(encoding="utf-8") == original


# --- schema 3: optional adoption keys and the inventory section -------------------------

def _schema_2_file(registry: Registry) -> dict:
    data = {"schema_version": 2, "tools": [reg.record_to_dict(_record())]}
    registry.path.parent.mkdir(parents=True)
    registry.path.write_text(json.dumps(data), encoding="utf-8")
    return data


def test_rg01_schema_2_is_read_and_written_back_as_3(registry):
    _schema_2_file(registry)
    schema, records = registry.read()
    assert schema == 2
    assert records[0].adopted is None and records[0].development is None and records[0].dev_repos is None
    registry.upsert(_record("other-tool"))
    data = json.loads(registry.path.read_text(encoding="utf-8"))
    assert data["schema_version"] == 3
    assert [t["slug"] for t in data["tools"]] == ["demo-tool", "other-tool"]
    assert all("adopted" not in t and "dev_repos" not in t for t in data["tools"])


def test_rg02_optional_adoption_keys_round_trip(registry):
    registry.upsert(_record(adopted=True, development="local", dev_repos=["/made/up/exampletool"],
                            template_version=None))
    data = json.loads(registry.path.read_text(encoding="utf-8"))
    entry = data["tools"][0]
    assert list(entry)[-3:] == ["adopted", "development", "dev_repos"]
    assert (entry["adopted"], entry["development"], entry["dev_repos"]) == (True, "local", ["/made/up/exampletool"])
    record = registry.get("demo-tool")
    assert (record.adopted, record.development, record.dev_repos) == (True, "local", ["/made/up/exampletool"])


def test_rg03_inventory_section_is_kept_by_every_entry_write(registry):
    rows = [{"slug": "exampletool", "git": True, "development": "stub only"}]
    registry.replace_inventory(rows)
    assert registry.inventory() == rows
    assert registry.all() == []
    registry.upsert(_record())
    assert registry.inventory() == rows
    registry.replace_inventory([])
    data = json.loads(registry.path.read_text(encoding="utf-8"))
    assert data["inventory"] == []
    assert [t["slug"] for t in data["tools"]] == ["demo-tool"]


@pytest.mark.parametrize("inventory", ['{}', '[1]', '"x"'])
def test_rg04_a_bad_inventory_section_is_corrupt_and_kept(registry, inventory):
    registry.path.parent.mkdir(parents=True)
    content = '{"schema_version": 3, "tools": [], "inventory": ' + inventory + '}'
    registry.path.write_text(content, encoding="utf-8")
    with pytest.raises(RegistryError) as info:
        registry.upsert(_record())
    assert "inventory is not a list of objects" in info.value.message
    with pytest.raises(RegistryError):
        registry.replace_inventory([])
    assert registry.path.read_text(encoding="utf-8") == content


def test_rg05_bad_dev_repos_is_corrupt(registry):
    entry = reg.record_to_dict(_record())
    entry["dev_repos"] = "not a list"
    registry.path.parent.mkdir(parents=True)
    registry.path.write_text(json.dumps({"schema_version": 3, "tools": [entry]}), encoding="utf-8")
    with pytest.raises(RegistryError) as info:
        registry.all()
    assert 'dev_repos of "demo-tool" is not a list of paths' in info.value.message


def test_confirmed_by_hand_round_trips_and_is_left_out_when_unset(registry):
    registry.upsert(_record("other-tool"))
    confirmed = [{"step": "push", "on": "2026-12-03T01:07:03Z"}]
    registry.upsert(_record(confirmed_by_hand=confirmed))
    data = json.loads(registry.path.read_text(encoding="utf-8"))
    assert data["schema_version"] == 3
    assert data["tools"][0]["confirmed_by_hand"] == confirmed
    assert "confirmed_by_hand" not in data["tools"][1]
    assert registry.get("demo-tool").confirmed_by_hand == confirmed
    assert registry.get("other-tool").confirmed_by_hand is None


@pytest.mark.parametrize("value", ["not a list", {"step": "push"}, ["push"], [{"step": "push"}], [{"step": 1, "on": "x"}]])
def test_bad_confirmed_by_hand_is_corrupt(registry, value):
    entry = reg.record_to_dict(_record())
    entry["confirmed_by_hand"] = value
    registry.path.parent.mkdir(parents=True)
    registry.path.write_text(json.dumps({"schema_version": 3, "tools": [entry]}), encoding="utf-8")
    with pytest.raises(RegistryError) as info:
        registry.all()
    assert 'confirmed_by_hand of "demo-tool" is not a list' in info.value.message


def test_checked_by_kovac_round_trips_and_an_older_file_loads_unchanged(registry):
    registry.upsert(_record("other-tool"))
    checked = [{"step": "push", "on": "2026-12-03T01:07:03Z"}]
    registry.upsert(_record(checked_by_kovac=checked))
    data = json.loads(registry.path.read_text(encoding="utf-8"))
    assert data["schema_version"] == 3
    assert data["tools"][0]["checked_by_kovac"] == checked
    assert "checked_by_kovac" not in data["tools"][1]  # as a file written before the field existed
    assert registry.get("demo-tool").checked_by_kovac == checked
    assert registry.get("other-tool").checked_by_kovac is None


@pytest.mark.parametrize("value", ["not a list", {"step": "push"}, ["push"], [{"step": "push"}], [{"step": 1, "on": "x"}]])
def test_bad_checked_by_kovac_is_corrupt(registry, value):
    entry = reg.record_to_dict(_record())
    entry["checked_by_kovac"] = value
    registry.path.parent.mkdir(parents=True)
    registry.path.write_text(json.dumps({"schema_version": 3, "tools": [entry]}), encoding="utf-8")
    with pytest.raises(RegistryError) as info:
        registry.all()
    assert 'checked_by_kovac of "demo-tool" is not a list' in info.value.message
