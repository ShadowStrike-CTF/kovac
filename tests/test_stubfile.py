# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The field-level stub editor used by ``update``, on stubs rendered by kovac."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from fakes import made_up_markers

from kovac.core.errors import KovacError
from kovac.core.models import PublicText, StubSpec
from kovac.core.rules import load_rules
from kovac.core.stubfile import StubFiles, StubValues, line_sha256
from kovac.core.template import TemplateSource

RULES = load_rules()


def _stub(tmp_path: Path, mode: PublicText = PublicText.RESERVED, tier: int = 2, display: str = "Example Tool") -> Path:
    spec = StubSpec("exampletool", display, tier, "c", mode, "exampletool", "ShadowStrike-CTF", 2026)
    dest = tmp_path / "stub"
    TemplateSource.bundled().render(spec, RULES, dest, made_up_markers())
    return dest


def _values(mode: str, display: str = "Example Tool", tier: int = 2, version: str = "0.0.1") -> StubValues:
    return StubValues(display, RULES.public_line(tier, mode, display), RULES.header(tier, mode, display), version)


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").split("\n")


def test_reserved_to_walled_changes_three_lines(tmp_path):
    stub = _stub(tmp_path)
    files = StubFiles(stub, "exampletool")
    changes = files.plan(_values("reserved"), _values("walled"))
    assert [(c.file, c.line, c.old, c.new) for c in changes] == [
        ("README.md", 3, "Reserved name — Example Tool. by Strategos.", "Strategos tool. Coming soon."),
        ("pyproject.toml", 11, 'description = "Reserved name — Example Tool. by Strategos."', 'description = "Strategos tool. Coming soon."'),
        ("src/exampletool/__init__.py", 1, "# Example Tool — Reserved name.", "# Example Tool — Strategos tool. Coming soon."),
    ]


def test_reserved_display_change_rewrites_four_lines_together(tmp_path):
    stub = _stub(tmp_path)
    files = StubFiles(stub, "exampletool")
    changes = files.plan(_values("reserved"), _values("reserved", display="Example Tool Two"))
    assert [(c.file, c.line) for c in changes] == [
        ("README.md", 1), ("README.md", 3), ("pyproject.toml", 11), ("src/exampletool/__init__.py", 1),
    ]


def test_version_only(tmp_path):
    stub = _stub(tmp_path, PublicText.WALLED)
    files = StubFiles(stub, "exampletool")
    changes = files.plan(_values("walled"), _values("walled", version="0.0.2"))
    assert [(c.file, c.line, c.old, c.new) for c in changes] == [
        ("pyproject.toml", 10, 'version = "0.0.1"', 'version = "0.0.2"'),
    ]
    contents = files.apply(changes)
    files.check(contents, _values("walled", version="0.0.2"))
    assert files.changed_files(contents) == ["pyproject.toml"]


def test_apply_write_and_everything_else_unchanged(tmp_path):
    stub = _stub(tmp_path)
    before = {p.name: p.read_bytes() for p in stub.rglob("*") if p.is_file()}
    files = StubFiles(stub, "exampletool")
    new = _values("walled", version="0.0.2")
    changes = files.plan(_values("reserved"), new)
    contents = files.apply(changes)
    files.check(contents, new)
    assert files.write(contents) == ["README.md", "pyproject.toml", "src/exampletool/__init__.py"]
    readme_old, readme_new = before["README.md"].split(b"\n"), (stub / "README.md").read_bytes().split(b"\n")
    assert [n for n, (a, b) in enumerate(zip(readme_old, readme_new)) if a != b] == [2]
    assert len(readme_old) == len(readme_new)
    assert (stub / "LICENSE").read_bytes() == before["LICENSE"]


def test_crlf_files_keep_their_endings(tmp_path):
    stub = _stub(tmp_path)
    for name in ("README.md", "pyproject.toml", "src/exampletool/__init__.py"):
        path = stub / name
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    files = StubFiles(stub, "exampletool")
    new = _values("walled", version="0.0.2")
    contents = files.apply(files.plan(_values("reserved"), new))
    files.check(contents, new)
    for name in ("README.md", "pyproject.toml", "src/exampletool/__init__.py"):
        data = contents[name]
        assert data.count(b"\n") == data.count(b"\r\n") == files.original[name].count(b"\r\n")
    assert contents["README.md"].split(b"\r\n")[2] == b"Strategos tool. Coming soon."


def test_hand_edited_line_exit_15_nothing_written(tmp_path):
    stub = _stub(tmp_path)
    readme = stub / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8").replace("Reserved name — Example Tool. by Strategos.", "Something else."), encoding="utf-8")
    before = readme.read_bytes()
    files = StubFiles(stub, "exampletool")
    with pytest.raises(KovacError) as info:
        files.plan(_values("reserved"), _values("walled"))
    assert info.value.exit_code == 15 and info.value.key == "layout_unrecognised"
    assert info.value.message == (
        "Cannot find the public line in README.md (expected exactly one line like: "
        "Reserved name — Example Tool. by Strategos.)."
    )
    assert readme.read_bytes() == before


def test_line_found_twice_exit_15(tmp_path):
    stub = _stub(tmp_path)
    init = stub / "src" / "exampletool" / "__init__.py"
    init.write_text("# Example Tool — Reserved name.\n" + init.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(KovacError) as info:
        StubFiles(stub, "exampletool").plan(_values("reserved"), _values("walled"))
    assert info.value.exit_code == 15 and "the header in src/exampletool/__init__.py" in info.value.message


def test_missing_file_exit_15(tmp_path):
    stub = _stub(tmp_path)
    (stub / "README.md").unlink()
    with pytest.raises(KovacError) as info:
        StubFiles(stub, "exampletool")
    assert info.value.exit_code == 15


def test_wrong_registry_version_exit_15(tmp_path):
    stub = _stub(tmp_path)
    with pytest.raises(KovacError) as info:
        StubFiles(stub, "exampletool").plan(_values("reserved", version="0.0.4"), _values("reserved", version="0.0.5"))
    assert info.value.exit_code == 15 and "the version in pyproject.toml" in info.value.message


def test_pyproject_version_read(tmp_path):
    assert StubFiles(_stub(tmp_path), "exampletool").pyproject_version() == "0.0.1"


def test_failed_write_puts_every_file_back(tmp_path, monkeypatch):
    stub = _stub(tmp_path)
    files = StubFiles(stub, "exampletool")
    contents = files.apply(files.plan(_values("reserved"), _values("walled")))
    real = Path.write_bytes
    calls = []

    def flaky(self, data):
        calls.append(self.name)
        if len(calls) == 2:
            raise OSError(28, "No space left on device")
        return real(self, data)

    monkeypatch.setattr(Path, "write_bytes", flaky)
    with pytest.raises(KovacError) as info:
        files.write(contents)
    monkeypatch.setattr(Path, "write_bytes", real)
    assert info.value.exit_code == 15
    for name, data in files.original.items():
        assert files.path(name).read_bytes() == data


def test_line_sha256_strips_one_cr_only():
    assert line_sha256(b"abc\r") == hashlib.sha256(b"abc").hexdigest()
    assert line_sha256(b"abc") == hashlib.sha256(b"abc").hexdigest()
    assert line_sha256(b"abc\r\r") == hashlib.sha256(b"abc\r").hexdigest()


def test_tier_4_suffix_is_the_tiers_own(tmp_path):
    stub = _stub(tmp_path, tier=4)
    changes = StubFiles(stub, "exampletool").plan(_values("reserved", tier=4), _values("walled", tier=4))
    assert changes[0].old == "Reserved name — Example Tool. by ShadowStrike."
    assert changes[0].new == "ShadowStrike tool. Coming soon."
