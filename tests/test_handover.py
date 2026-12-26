# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The handover guide writer: layout, hashes, paths, secrets and markers.

The end-to-end guide tests (a real run of each kind) are with the command tests.
"""

from __future__ import annotations

import datetime
import hashlib
import re

import pytest
from conftest import needs_sydney_zone
from fakes import MADE_UP_MARKER, made_up_markers

from kovac.core import handover
from kovac.core.errors import KovacError
from kovac.core.handover import Done, Handover, LeftStep, LocalTime
from kovac.core.models import RunStatus

MOMENT = datetime.datetime(2026, 12, 3, 1, 2, 3, tzinfo=datetime.UTC)


def _guide(**changes) -> Handover:
    base = dict(
        command="new", status=RunStatus.PREPARED, display="Example Tool", slug="exampletool",
        version="0.0.1", template_version="1.0.15", kovac_version="1.0.0",
        when=handover.sydney_time(MOMENT), shell="bash",
        done=[Done("Generate stub", "6 files written; SHA-256 in Files")],
        files=[("README.md", "a" * 64)],
        checks=["Placeholder check: `file walk` → none"],
        left=[
            LeftStep("Create the repository", "GitHub first.", ("cd '/x'", "git status"), "nothing to commit", "Clean tree."),
            LeftStep("Check the name", "A person looks.", ("echo open",), "404 Not Found", "404 seen."),
        ],
        stops=["A hash does not match → stop and report it."],
        report_back="The screenshot.",
    )
    base.update(changes)
    return Handover(**base)


@needs_sydney_zone
def test_hg_layout_exact():
    assert handover.render(_guide()) == "\n".join([
        "# Example Tool stub — handover (new, PREPARED)",
        "exampletool · version 0.0.1 · template 1.0.15 · kovac 1.0.0 · 2026-12-03 12:02 Sydney time",
        "Internal only. Never commit this file.",
        "",
        "## Done and verified",
        "| Step | Evidence |",
        "|---|---|",
        "| Generate stub | 6 files written; SHA-256 in Files |",
        "",
        "## Files",
        "| File | SHA-256 |",
        "|---|---|",
        f"| README.md | {'a' * 64} |",
        "",
        "## Checks run",
        "- Placeholder check: `file walk` → none",
        "",
        "## Left for you, in order",
        "### 1. Create the repository",
        "GitHub first.",
        "```bash",
        "cd '/x'",
        "git status",
        "```",
        "Must show: nothing to commit",
        "Gate: Clean tree.",
        "",
        "### 2. Check the name",
        "A person looks.",
        "```bash",
        "echo open",
        "```",
        "Must show: 404 Not Found",
        "Gate: 404 seen.",
        "",
        "## Stop conditions",
        "- A hash does not match → stop and report it.",
        "",
        "## Report back",
        "The screenshot.",
        "",
    ])


@pytest.mark.parametrize("public", [False, True])
def test_the_approval_box_shows_only_while_a_public_step_is_left(public):
    step = LeftStep("Push", "Publishes it.", ("git push",), "`main -> main`", "Pushed.", public=public)
    text = handover.render(_guide(left=[step]))
    box = (
        "Internal only. Never commit this file.\n"
        "\n"
        "## Before anything public\n"
        "Get the approval your brand rules need, from whoever keeps them, before the first public step. "
        "Creating the GitHub repository already counts as public.\n"
        "\n"
        "## Done and verified\n"
    )
    assert (box in text) is public
    assert text.count("## Before anything public") == int(public)


def test_hg_table_cells_are_escaped():
    text = handover.render(_guide(done=[Done("A | B", "x\ny")]))
    assert "| A \\| B | x y |" in text


def test_hg_nothing_left_and_nothing_done():
    text = handover.render(_guide(done=[], left=[], files=[]))
    assert "| (none) | Nothing was done in this run. |" in text
    assert "| (none) | No stub files are on disk. |" in text
    assert "## Left for you, in order\nNothing. Every step is done.\n\n## Stop conditions" in text


@needs_sydney_zone
def test_hg_sydney_time_and_stamp():
    when = handover.sydney_time(MOMENT)
    assert (when.stamp, when.shown) == ("20261203-120203", "2026-12-03 12:02 Sydney time")


def test_hg_without_tz_data_local_time_is_labelled_with_its_offset(monkeypatch):
    def missing(name):
        raise handover.ZoneInfoNotFoundError(name)

    monkeypatch.setattr(handover, "ZoneInfo", missing)
    when = handover.sydney_time(MOMENT)
    assert when.label.startswith("local time (UTC") and "Sydney" not in when.label


def test_date_without_tz_data_shows_the_local_offset_label(monkeypatch):
    def missing(name):
        raise handover.ZoneInfoNotFoundError(name)

    monkeypatch.setattr(handover, "ZoneInfo", missing)
    shown = handover.date_shown("2026-12-01T23:30:00+00:00")
    assert re.fullmatch(r"2026-12-0[12] local time \(UTC[+-]\d\d:\d\d\)", shown), shown


def test_hg_file_hashes_skip_git_and_sort(tmp_path):
    stub = tmp_path / "stub"
    (stub / ".git").mkdir(parents=True)
    (stub / ".git" / "HEAD").write_bytes(b"ref\n")
    (stub / "src" / "exampletool").mkdir(parents=True)
    (stub / "src" / "exampletool" / "__init__.py").write_bytes(b"x\r\n")
    (stub / "README.md").write_bytes(b"# Example Tool\n")
    assert handover.file_hashes(stub) == [
        ("README.md", hashlib.sha256(b"# Example Tool\n").hexdigest()),
        ("src/exampletool/__init__.py", hashlib.sha256(b"x\r\n").hexdigest()),
    ]


@pytest.mark.parametrize("inside", ["", "notes", "notes/deeper"])
def test_hg04_handover_folder_inside_the_stub_exit_13(tmp_path, inside):
    stub = tmp_path / "stub"
    stub.mkdir()
    folder = stub / inside if inside else stub
    with pytest.raises(KovacError) as info:
        handover.check_outside(folder, stub)
    assert info.value.exit_code == 13 and info.value.key == "handover_in_repo"
    assert info.value.message == f"The handover folder {folder} is inside the stub folder. Choose a folder outside it."


def test_hg_handover_folder_beside_the_stub_is_fine(tmp_path):
    (tmp_path / "stub").mkdir()
    handover.check_outside(tmp_path / "stub-notes", tmp_path / "stub")
    handover.check_outside(tmp_path, tmp_path / "stub")


def test_hg_path_and_no_overwrite(tmp_path):
    when = LocalTime(datetime.datetime(2026, 12, 3, 12, 2, 3), "Sydney time")
    first = handover.guide_path(tmp_path, "exampletool", "new", when)
    assert first == tmp_path / "exampletool.new.20261203-120203.md"
    assert handover.write(first, "one\n") is None
    second = handover.guide_path(tmp_path, "exampletool", "new", when)
    assert second == tmp_path / "exampletool.new.20261203-120203-2.md"
    assert first.read_bytes() == b"one\n"


def test_hg_write_is_utf8_lf(tmp_path):
    path = tmp_path / "deep" / "g.md"
    assert handover.write(path, "é\nline\n") is None
    assert path.read_bytes() == "é\nline\n".encode("utf-8")


def test_hg05_write_failure_returns_a_reason(tmp_path):
    blocker = tmp_path / "handovers"
    blocker.write_text("a file, not a folder", encoding="utf-8")
    reason = handover.write(blocker / "g.md", "text\n")
    assert reason


def test_hg06_secret_values_are_redacted():
    token = "made-up-token-0123456789abcdef"
    text = handover.scrub(f"line with {token}\nok\n", [token, ""], made_up_markers())
    assert token not in text and text == "line with [redacted]\nok\n"


@pytest.mark.parametrize("variant", [MADE_UP_MARKER, MADE_UP_MARKER.upper()])
def test_hg_internal_text_lines_are_withheld(variant):
    text = handover.scrub(f"one\nsee {variant} here\nthree\n", [], made_up_markers())
    assert text == f"one\n{handover.WITHHELD}\nthree\n"
    assert MADE_UP_MARKER.casefold() not in text.casefold()


@pytest.mark.parametrize(
    ("shell", "text", "expected"),
    [("bash", "/a b/it's", "'/a b/it'\\''s'"), ("powershell", "C:\\a b\\it's", "'C:\\a b\\it''s'")],
)
def test_hg_quote(shell, text, expected):
    assert handover.quote(shell, text) == expected


def test_hg_temp_dir_command():
    assert handover.temp_dir_command("powershell") == "cd $env:TEMP"
    assert handover.temp_dir_command("bash") == 'cd "${TMPDIR:-/tmp}"'


def test_mk12_scrub_withholds_every_line_of_a_split_string():
    words = MADE_UP_MARKER.split(" ")
    text = f"one\nsee {words[0]} {words[1]}\n{words[2].upper()}\n{words[3]} here\nfive\n"
    scrubbed = handover.scrub(text, [], made_up_markers())
    assert scrubbed == f"one\n{handover.WITHHELD}\n{handover.WITHHELD}\n{handover.WITHHELD}\nfive\n"
