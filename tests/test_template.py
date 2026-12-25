# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Template bundling and stub rendering."""

from __future__ import annotations

import hashlib
import io
import os
import tomllib
import zipfile
from pathlib import Path

import pytest

from kovac.core import template as tpl
from kovac.core.errors import InvalidInputError, LocalConflictError, TemplateError
from kovac.core.models import PublicText, StubSpec
from kovac.core.rules import load_rules
from kovac.core.template import BUNDLED_ZIP_SHA256, TemplateSource
from fakes import MADE_UP_MARKER, made_up_markers

MARKERS = made_up_markers()

ZIP_PATH = Path(__file__).resolve().parent.parent / "src" / "kovac" / "templates" / "stub_template_v1_0_16.zip"

# SHA-256 of each file inside the canonical template zip.
MEMBER_SHA256 = {
    ".github/workflows/publish.yml": "12346186cc88fab906745df5554a1c9bfdb1a5cc49ab905619550f9fe7efa523",
    ".gitignore": "142e329320ff30a6ca178d3c4719ae4263d76d69496caa34e75398db71bacb09",
    "LICENSE": "b7b21850f9d94743f38ac3fa50d3c5410741c61f7ebc2c31596874f99ab14db6",
    "README.md": "7944ebc3dff90454a7d0f867191515c093c4025200c59001c5c699f34a3b2e2c",
    "pyproject.toml": "11f6152d6d0bd8397a926aa48057ed4c706f6a42d2ba50fd0581af7a43faa1d6",
    "src/PACKAGENAME/__init__.py": "69f097f39d617eb47e043a33a119f0ad354d4f6384335d4fc449fac5b845471d",
}

# The two real published stubs (ShadowStrike, Tier 4), as committed in their repos.
# Both were made from template 1.0.15.
EARLIER = "1.0.15"
EARLIER_PUBLISH_SHA256 = "7017002ca9adbe79239f57963f2208e9394ad78061df7874c58f1ba1e64c53a5"
REAL_STUBS = {
    ("jobboard", "Jobboard", PublicText.RESERVED): {
        "README.md": "025cb3963409d4b06811bda5cbaf6c21e7a96a75210cbdfd5fe80dbc8e4cfe4f",
        "pyproject.toml": "6976c298844d7829bb0d7b19f38fb6f93a8921895e83d02fb30e89ad9e343fb3",
        "LICENSE": "554bcd2b05bf2d2a1841d3b82f4c106d34589443b0b46fc28e8cef91dc0dddae",
        "src/jobboard/__init__.py": "e353f97fd4ccd176d060487d8d99ca8d06abd39359602ec0e39b87ae7ad86e7c",
    },
    ("serenus", "Serenus", PublicText.WALLED): {
        "README.md": "57cd5e5f332809f864590fc56f49c3c55a51f017c0036aebea1bbd942a9c8c1e",
        "pyproject.toml": "951c5db66817af94aa2db6e6b2782b8638d9bd7879b02db02015fec74909f14d",
        "LICENSE": "554bcd2b05bf2d2a1841d3b82f4c106d34589443b0b46fc28e8cef91dc0dddae",
        "src/serenus/__init__.py": "7daa26807ac90d6f664e93ba48a8a57964ff23e2115706820079741d78be19c0",
    },
}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _spec(**changes) -> StubSpec:
    values = dict(
        slug="demo-tool", display_name="Demo Tool", tier=2, origin="c",
        public_text=PublicText.WALLED, repo="demo-tool", org="ShadowStrike-CTF", year=2026,
    )
    values.update(changes)
    return StubSpec(**values)


def _render(tmp_path: Path, spec: StubSpec, source: TemplateSource | None = None):
    source = source or TemplateSource.bundled()
    dest = tmp_path / "out"
    return dest, source.render(spec, load_rules(), dest, MARKERS)


def _read(dest: Path, name: str) -> str:
    return (dest / name).read_text(encoding="utf-8")


def _template_dir(tmp_path: Path) -> Path:
    """The canonical template unpacked into a folder, for edits."""
    root = tmp_path / "stub_template_v1_0_16"
    with zipfile.ZipFile(ZIP_PATH) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            target = root / info.filename.split("/", 1)[1]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(info))
    return root


# --- TP-01 -----------------------------------------------------------------------

def test_tp01_bundled_zip_matches_the_pinned_hash():
    data = ZIP_PATH.read_bytes()
    assert len(data) == 2740
    assert _sha(data) == BUNDLED_ZIP_SHA256 == "3ea6d20a2d7cb0a15dbd21a376223aa13bb90759165fd5ae5115653995c908e2"


def test_tp01_each_member_matches_its_hash():
    source = TemplateSource.bundled()
    assert {name: _sha(data) for name, data in source.members.items()} == MEMBER_SHA256
    assert source.version == "1.0.16"
    assert source.warnings == []


def test_bundled_zip_holds_exactly_the_six_files_kovac_renders():
    with zipfile.ZipFile(ZIP_PATH) as archive:
        names = [name for name in archive.namelist() if not name.endswith("/")]
    assert sorted(names) == sorted(f"{ZIP_PATH.stem}/{name}" for name in tpl.REQUIRED_FILES)
    assert sorted(TemplateSource.bundled().members) == sorted(tpl.REQUIRED_FILES)


def test_each_line_that_changed_is_in_the_bundled_template_once():
    members = TemplateSource.bundled().members
    changed = tpl.EARLIER_LINES[EARLIER]
    assert len(changed) == 5
    for name, now, then in changed:
        lines = members[name].decode("utf-8").split("\n")
        assert (lines.count(now), lines.count(then)) == (1, 0), now


def test_the_bundled_gitignore_is_plain_ascii():
    """A stray character there breaks some tools on Windows."""
    with zipfile.ZipFile(ZIP_PATH) as archive:
        [name] = [name for name in archive.namelist() if name.split("/")[-1] == ".gitignore"]
        content = archive.read(name)
    assert content.isascii()
    assert set(content) - {0x0A} <= set(range(0x20, 0x7F)), "a control character, a tab or a carriage return"


def test_tp01_one_byte_changed_stops_with_exit_10(monkeypatch):
    data = bytearray(ZIP_PATH.read_bytes())
    data[100] ^= 0x01
    monkeypatch.setattr(tpl, "_bundled_bytes", lambda: bytes(data))
    with pytest.raises(TemplateError) as info:
        TemplateSource.bundled()
    assert info.value.exit_code == 10
    assert info.value.message == "Bundled template stub_template_v1_0_16.zip failed its SHA-256 check."


# --- BR-01 -----------------------------------------------------------------------

@pytest.mark.parametrize(("key", "expected"), list(REAL_STUBS.items()), ids=["jobboard", "serenus"])
def test_br01_real_stubs_reproduce_byte_for_byte(tmp_path, key, expected):
    slug, display, mode = key
    spec = _spec(slug=slug, display_name=display, tier=4, origin="c", public_text=mode, repo=slug)
    dest, result = _render(tmp_path, spec)
    names = (*expected, ".gitignore", ".github/workflows/publish.yml")
    earlier = tpl.as_earlier({name: (dest / name).read_bytes() for name in names}, EARLIER)
    assert {name: _sha(earlier[name]) for name in expected} == expected
    assert result.warnings == []
    assert _sha(earlier[".gitignore"]) == MEMBER_SHA256[".gitignore"]
    assert _sha(earlier[".github/workflows/publish.yml"]) == EARLIER_PUBLISH_SHA256


def test_br01_readable_lines(tmp_path):
    dest, _ = _render(tmp_path, _spec(slug="jobboard", display_name="Jobboard", tier=4, public_text=PublicText.RESERVED, repo="jobboard"))
    assert _read(dest, "README.md").split("\n")[2] == "Reserved name — Jobboard. by ShadowStrike."
    assert _read(dest, "src/jobboard/__init__.py").split("\n")[0] == "# Jobboard — Reserved name."


def test_br01_tier2_strategos_walled(tmp_path):
    dest, _ = _render(tmp_path, _spec())
    readme = _read(dest, "README.md").split("\n")
    assert readme[0] == "# Demo Tool"
    assert readme[2] == "Strategos tool. Coming soon."
    assert readme[4] == "GitHub: https://github.com/ShadowStrike-CTF/demo-tool"
    assert readme[8] == "© 2026 Strategos Pty Ltd. All rights reserved."
    project = tomllib.loads(_read(dest, "pyproject.toml"))["project"]
    assert project["name"] == "demo-tool"
    assert project["description"] == "Strategos tool. Coming soon."
    assert project["authors"] == [{"name": "Strategos", "email": "r@strategos.au"}]
    assert "Copyright (c) 2026 Strategos Pty Ltd. All rights reserved." in _read(dest, "LICENSE")


def test_br01_tier1_reserved_uses_suite_suffix(tmp_path):
    dest, _ = _render(tmp_path, _spec(tier=1, public_text=PublicText.RESERVED))
    assert _read(dest, "README.md").split("\n")[2] == "Reserved name — Demo Tool. Part of the Strategos Suite."
    assert tomllib.loads(_read(dest, "pyproject.toml"))["project"]["description"] == "Reserved name — Demo Tool. Part of the Strategos Suite."


def test_shadowstrike_stub_keeps_no_strategos_holder(tmp_path):
    dest, _ = _render(tmp_path, _spec(tier=3))
    for path in dest.rglob("*"):
        if path.is_file():
            assert "Strategos Pty Ltd" not in path.read_text(encoding="utf-8")


# --- BR-10 -----------------------------------------------------------------------

@pytest.mark.parametrize(
    ("display", "mode", "line"),
    [
        ("Jobboard", PublicText.RESERVED, "# Jobboard — Reserved name."),
        ("Serenus", PublicText.WALLED, "# Serenus — ShadowStrike tool. Coming soon."),
    ],
)
def test_br10_init_header_keeps_the_display_name(tmp_path, display, mode, line):
    slug = display.lower()
    dest, _ = _render(tmp_path, _spec(slug=slug, display_name=display, tier=4, public_text=mode, repo=slug))
    assert _read(dest, f"src/{slug}/__init__.py").split("\n")[0] == line


# --- BR-05 (render part) and BR-06 (render part) ---------------------------------

def test_br05_exactly_the_six_files_and_no_guide(tmp_path):
    dest, result = _render(tmp_path, _spec())
    names = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file())
    assert names == sorted([
        ".github/workflows/publish.yml", ".gitignore", "LICENSE", "README.md",
        "pyproject.toml", "src/demo_tool/__init__.py",
    ])
    assert sorted(p.relative_to(dest).as_posix() for p in result.files) == names
    for forbidden in ("TEMPLATE_GUIDE.md", "CLAUDE.md", "CLAUDE.local.md"):
        assert not list(dest.rglob(forbidden))


def test_br06_version_is_the_rules_initial_version(tmp_path):
    dest, _ = _render(tmp_path, _spec())
    assert tomllib.loads(_read(dest, "pyproject.toml"))["project"]["version"] == "0.0.1"


def test_hyphenated_slug_uses_import_name_for_the_package(tmp_path):
    dest, _ = _render(tmp_path, _spec())
    pyproject = _read(dest, "pyproject.toml")
    assert 'name = "demo-tool"' in pyproject
    assert 'packages = ["src/demo_tool"]' in pyproject
    assert (dest / "src" / "demo_tool" / "__init__.py").is_file()


def test_written_files_are_utf8_with_lf(tmp_path):
    dest, _ = _render(tmp_path, _spec(display_name="Kovač Tool"))
    for path in dest.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert b"\r\n" not in data
            data.decode("utf-8")
    assert _read(dest, "README.md").startswith("# Kovač Tool\n")


def test_origin_rule_is_enforced_by_render(tmp_path):
    with pytest.raises(InvalidInputError):
        _render(tmp_path, _spec(origin="d", tier=3))
    assert not (tmp_path / "out").exists()


# --- internal-only text (made-up marker) -------------------------------------------

@pytest.mark.parametrize("name", ["README.md", "TEMPLATE_GUIDE.md", ".github/workflows/publish.yml"])
def test_mk_template_file_with_internal_text_exit_10(tmp_path, name):
    root = _template_dir(tmp_path)
    path = root / name
    if name == tpl.GUIDE:  # an optional file
        path.write_text("# Example\n\nMade-up text.\n", encoding="utf-8", newline="\n")
    lines = path.read_text(encoding="utf-8").split("\n")
    # Capitals, with a line break inside the string, starting on line 2.
    first, rest = MADE_UP_MARKER.upper().split(" ", 1)
    lines[1:1] = [f"x {first}", f"{rest} y"]
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    with pytest.raises(TemplateError) as info:
        TemplateSource.from_dir(root).render(_spec(), load_rules(), tmp_path / "out", MARKERS)
    assert info.value.exit_code == 10
    assert info.value.key == "template_internal_marker"
    assert info.value.message == f"{name} line 2 contains internal-only text that must not be published."
    assert MADE_UP_MARKER.casefold() not in info.value.message.casefold()
    assert not (tmp_path / "out").exists()


def test_mk_rendered_file_with_internal_text_exit_10(tmp_path):
    # The display name is a valid F2 value, so only the rendered-file check can stop it.
    with pytest.raises(TemplateError) as info:
        _render(tmp_path, _spec(display_name=MADE_UP_MARKER.lower()))
    assert info.value.key == "template_internal_marker"
    assert info.value.message == "README.md line 1 contains internal-only text that must not be published."
    assert not (tmp_path / "out").exists()


# --- BR-03: anchored edits must match exactly once --------------------------------

def _expect_drift(tmp_path: Path, file: str, old: str, new: str, edit: str, found: int, expected: int):
    root = _template_dir(tmp_path)
    path = root / file
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
    with pytest.raises(TemplateError) as info:
        TemplateSource.from_dir(root).render(_spec(), load_rules(), tmp_path / "out", MARKERS)
    assert info.value.exit_code == 10
    assert info.value.key == "template_drift"
    assert f"{edit} matched {found} times (expected {expected})" in info.value.message
    assert not (tmp_path / "out").exists()


def test_br03_extra_holder_literal_exit_10(tmp_path):
    _expect_drift(tmp_path, "LICENSE", "by this document.", "by this document. Strategos Pty Ltd.", "A5", 7, 6)


def test_br03_missing_holder_literal_exit_10(tmp_path):
    _expect_drift(tmp_path, "LICENSE", "permission of Strategos Pty Ltd.", "permission of the owner.", "A5", 5, 6)


@pytest.mark.parametrize(
    ("file", "old", "edit"),
    [
        ("pyproject.toml", 'description = "ONELINER. by Strategos."', "A1"),
        ("pyproject.toml", '    {name = "Strategos", email = "r@strategos.au"}', "A2"),
        ("README.md", "\nONELINER. by Strategos.\n", "A3"),
        ("src/PACKAGENAME/__init__.py", "# DISPLAYNAME — ONELINER", "A4"),
        ("pyproject.toml", 'version = "0.0.1"', "A6"),
    ],
)
def test_br03_missing_anchor_exit_10(tmp_path, file, old, edit):
    new = "\nchanged\n" if old.startswith("\n") else "changed = 1"
    _expect_drift(tmp_path, file, old, new, edit, 0, 1)


def test_br03_doubled_anchor_exit_10(tmp_path):
    _expect_drift(tmp_path, "README.md", "\n---\n", "\n---\nONELINER. by Strategos.\n", "A3", 2, 1)


def test_display_with_holder_words_is_not_counted_as_template_drift(tmp_path):
    # Strategos tier: the display is kept as typed.
    dest, _ = _render(tmp_path, _spec(display_name="Strategos Pty Ltd", tier=2))
    assert _read(dest, "README.md").startswith("# Strategos Pty Ltd\n")
    # ShadowStrike tier: the post-check refuses the Strategos holder text anywhere.
    with pytest.raises(TemplateError) as info:
        TemplateSource.bundled().render(
            _spec(display_name="Strategos Pty Ltd", tier=3), load_rules(), tmp_path / "other", MARKERS
        )
    assert info.value.key == "template_output"
    assert not (tmp_path / "other").exists()


# --- template sources ---------------------------------------------------------------

def test_dir_and_zip_sources_render_the_same(tmp_path):
    root = _template_dir(tmp_path)
    a = tmp_path / "a"
    b = tmp_path / "b"
    TemplateSource.from_dir(root).render(_spec(), load_rules(), a, MARKERS)
    TemplateSource.from_zip(ZIP_PATH).render(_spec(), load_rules(), b, MARKERS)
    files_a = {p.relative_to(a).as_posix(): p.read_bytes() for p in a.rglob("*") if p.is_file()}
    files_b = {p.relative_to(b).as_posix(): p.read_bytes() for p in b.rglob("*") if p.is_file()}
    assert files_a == files_b


def test_resolve(tmp_path):
    assert TemplateSource.resolve(None).version == "1.0.16"
    assert TemplateSource.resolve(ZIP_PATH).version == "1.0.16"
    root = _template_dir(tmp_path)
    assert TemplateSource.resolve(root).version == "1.0.16"
    for bad in (tmp_path / "missing", tmp_path / "file.txt"):
        if bad.name == "file.txt":
            bad.write_text("x", encoding="utf-8")
        with pytest.raises(TemplateError) as info:
            TemplateSource.resolve(bad)
        assert info.value.message == f"Template not found at {bad}."


def test_zip_without_top_folder_and_unknown_version(tmp_path):
    flat = tmp_path / "my_template.zip"
    with zipfile.ZipFile(ZIP_PATH) as src, zipfile.ZipFile(flat, "w") as dst:
        for info in src.infolist():
            if not info.is_dir():
                dst.writestr(info.filename.split("/", 1)[1], src.read(info))
    source = TemplateSource.from_zip(flat)
    assert set(source.members) == set(MEMBER_SHA256)
    assert source.version is None
    assert source.warnings == ['Template version could not be determined from "my_template".']


def _zip_with(names: list[str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.writestr(zipfile.ZipInfo(name), b"x")
    return buffer.getvalue()


@pytest.mark.parametrize("name", ["../evil.txt", "top/../../evil.txt", "/etc/evil", "C:/evil.txt", "top\\..\\evil.txt"])
def test_zip_slip_members_are_refused(tmp_path, name):
    path = tmp_path / "stub_template_v9_9_9.zip"
    path.write_bytes(_zip_with(["top/README.md", name]))
    with pytest.raises(TemplateError) as info:
        TemplateSource.from_zip(path)
    assert info.value.key == "template_unsafe_member"
    # zipfile itself turns the platform's separator into "/" (on Windows, "\" too).
    shown = name.replace(os.sep, "/")
    assert info.value.message == f"Template archive {path} has an unsafe member {shown}."


def test_not_a_zip_file(tmp_path):
    path = tmp_path / "broken.zip"
    path.write_bytes(b"not a zip")
    with pytest.raises(TemplateError):
        TemplateSource.from_zip(path)


def test_missing_required_file_exit_10(tmp_path):
    root = _template_dir(tmp_path)
    (root / "LICENSE").unlink()
    with pytest.raises(TemplateError) as info:
        TemplateSource.from_dir(root).render(_spec(), load_rules(), tmp_path / "out", MARKERS)
    assert info.value.message == f"Template at {root} is missing LICENSE."


def test_unknown_extra_template_file_exit_10(tmp_path):
    root = _template_dir(tmp_path)
    (root / "CLAUDE.md").write_text("x", encoding="utf-8")
    with pytest.raises(TemplateError) as info:
        TemplateSource.from_dir(root).render(_spec(), load_rules(), tmp_path / "out", MARKERS)
    assert "files kovac does not render: CLAUDE.md" in info.value.message


def test_template_folder_with_the_optional_file_renders_and_never_writes_it(tmp_path):
    root = _template_dir(tmp_path)
    (root / tpl.GUIDE).write_text("Made-up text.\n", encoding="utf-8", newline="\n")
    result = TemplateSource.from_dir(root).render(_spec(), load_rules(), tmp_path / "out", MARKERS)
    assert len(result.files) == 6
    assert not list((tmp_path / "out").rglob(tpl.GUIDE))


def test_unknown_placeholder_is_caught_after_render(tmp_path):
    root = _template_dir(tmp_path)
    path = root / "README.md"
    path.write_text(path.read_text(encoding="utf-8").replace("GitHub:", "ONELINER GitHub:"), encoding="utf-8", newline="\n")
    with pytest.raises(TemplateError) as info:
        TemplateSource.from_dir(root).render(_spec(), load_rules(), tmp_path / "out", MARKERS)
    assert info.value.message == "Placeholder ONELINER remains in README.md after substitution."


def test_other_org_rewrites_links_with_a_warning(tmp_path):
    dest, result = _render(tmp_path, _spec(org="Example-Org"))
    assert "github.com/Example-Org/demo-tool" in _read(dest, "README.md")
    assert "github.com/Example-Org/demo-tool" in _read(dest, "pyproject.toml")
    assert "ShadowStrike-CTF" not in _read(dest, "README.md")
    assert result.warnings == ["Template links assume ShadowStrike-CTF; rewritten to Example-Org."]


def test_destination_must_be_new_or_empty(tmp_path):
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "keep.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(LocalConflictError) as info:
        TemplateSource.bundled().render(_spec(), load_rules(), dest, MARKERS)
    assert info.value.exit_code == 13
    assert (dest / "keep.txt").read_text(encoding="utf-8") == "mine"


def test_empty_destination_is_accepted(tmp_path):
    dest = tmp_path / "out"
    dest.mkdir()
    TemplateSource.bundled().render(_spec(), load_rules(), dest, MARKERS)
    assert (dest / "README.md").is_file()
