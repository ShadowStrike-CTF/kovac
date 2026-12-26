# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""``kovac setup``: what kovac needs on this computer, and the one line it may write."""

from __future__ import annotations

import io
import os
import stat
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import sealed_git_env
from fakes import MADE_UP_MARKER, FakeHttp

from kovac.cli.main import main
from kovac.core import setup as set_up
from kovac.core.config import load_config
from kovac.core.git import GitRunner

HEADING = "What kovac needs on this computer:\n"
ASK = "Which folder holds your stubs, one folder each? (Enter to skip): "
NO_FOLDER = "That folder does not exist. Make it first, or type another one.\n"
WRITE = "Write it? [y/N]: "
READY = "Ready.\n"
NOT_READY = "Not ready yet. Run kovac setup again when it is done.\n"
YOURS = (
    "The internal-marker list is yours to write: one string per line, from whoever keeps your brand rules. "
    "kovac never writes or shows it.\n"
)
NO_IDENTITY = (
    "  ✘ Git                   git user.name / user.email are not set.\n"
    '      Run: git config --global user.name "…" and git config --global user.email "…"\n'
)


class Typed(io.StringIO):
    """Typed input from a person: a stream that says it is a terminal."""

    def isatty(self) -> bool:
        return True


@pytest.fixture(autouse=True)
def not_windows(monkeypatch):
    """The same words on every system the tests run on; ``on_windows`` asks for the Windows ones."""
    monkeypatch.setattr(set_up, "sys", SimpleNamespace(platform="linux"))


@pytest.fixture
def machine(tmp_path: Path) -> dict[str, str]:
    """A computer with git ready and nothing of kovac's: its folder does not exist yet."""
    return {**sealed_git_env(tmp_path / "git_home"), "KOVAC_HOME": str(tmp_path / "kovac_home")}


def home(env) -> Path:
    return Path(env["KOVAC_HOME"])


def config_file(env) -> Path:
    return home(env) / "config.toml"


def write_config(env, content: bytes) -> Path:
    home(env).mkdir(exist_ok=True)
    config_file(env).write_bytes(content)
    return config_file(env)


def write_list(env, text: str = f"# made up\n{MADE_UP_MARKER}\n") -> Path:
    home(env).mkdir(exist_ok=True)
    path = home(env) / "internal_markers.txt"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def stubs(tmp_path: Path, name: str = "stubs") -> Path:
    folder = tmp_path / name
    folder.mkdir()
    return folder


def setup(env, typed: str | None = None) -> tuple[int, str, str]:
    """Run it. ``typed`` is what a person types at a terminal; None means no terminal."""
    out, err, http = io.StringIO(), io.StringIO(), FakeHttp()
    stdin = io.StringIO("y\n" * 5) if typed is None else Typed(typed)
    code = main(["setup"], env=env, http=http, out=out, err=err, stdin=stdin)
    assert http.calls == []
    for text in (out.getvalue(), err.getvalue()):
        assert MADE_UP_MARKER.casefold() not in text.casefold()
    return code, out.getvalue(), err.getvalue()


def git_row(env) -> str:
    version = ".".join(str(n) for n in GitRunner(env).version())
    return f"  ✔ Git                   {version}, name and email set\n"


def folder_row(folder: Path) -> str:
    return f"  ✔ Stubs folder          {folder}\n"


NO_FOLDER_ROW = "  ✘ Stubs folder          not set\n"
LIST_ROW = "  ✔ Internal-marker list  1 string loaded\n"


def no_list_row(env) -> str:
    return f"  ✘ Internal-marker list  {home(env) / 'internal_markers.txt'} is missing or empty\n"


def list_file(env) -> str:
    return f"Its file: {home(env) / 'internal_markers.txt'}\n"


def files(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


# --- what is there and what is missing --------------------------------------------------

def test_everything_there_is_ready_and_asks_nothing(machine, tmp_path):
    folder = stubs(tmp_path)
    before = write_config(machine, f"stubs_dir = '{folder}'\n".encode()).read_bytes()
    write_list(machine)
    code, out, err = setup(machine, typed="")
    assert (code, err) == (0, "")
    assert out == HEADING + git_row(machine) + folder_row(folder) + LIST_ROW + READY
    assert config_file(machine).read_bytes() == before


def test_nothing_there_lists_all_three_and_says_what_to_do(machine, tmp_path):
    env = {**machine, **sealed_git_env(tmp_path / "no_name", identity=False)}
    code, out, err = setup(env, typed="\n")
    assert (code, err) == (14, "")
    assert out == (
        HEADING + NO_IDENTITY + NO_FOLDER_ROW + no_list_row(env) + ASK + YOURS + list_file(env) + NOT_READY
    )
    assert not home(env).exists()


def test_only_the_git_name_missing(machine, tmp_path):
    env = {**machine, **sealed_git_env(tmp_path / "no_name", identity=False)}
    folder = stubs(tmp_path)
    write_config(env, f"stubs_dir = '{folder}'\n".encode())
    write_list(env)
    code, out, _ = setup(env, typed="")
    assert code == 14
    assert out == HEADING + NO_IDENTITY + folder_row(folder) + LIST_ROW + NOT_READY


def test_git_itself_missing_shows_how_to_get_it(machine, tmp_path):
    folder = stubs(tmp_path)
    write_config(machine, f"stubs_dir = '{folder}'\n".encode())
    write_list(machine)
    code, out, err = setup({**machine, "PATH": str(folder)}, typed="")
    assert (code, err) == (14, "")
    assert out == (
        HEADING + "  ✘ Git                   git was not found on PATH.\n"
        "      Install Git (Windows: Git for Windows) and reopen the terminal.\n"
        + folder_row(folder) + LIST_ROW + NOT_READY
    )


def test_only_the_stubs_folder_missing(machine):
    write_list(machine)
    code, out, _ = setup(machine, typed="\n")
    assert code == 14
    assert out == HEADING + git_row(machine) + NO_FOLDER_ROW + LIST_ROW + ASK + NOT_READY


@pytest.mark.parametrize("content", [None, "", "# only a comment\n\n"], ids=["no file", "empty", "only a comment"])
def test_only_the_marker_list_missing(machine, tmp_path, content):
    folder = stubs(tmp_path)
    write_config(machine, f"stubs_dir = '{folder}'\n".encode())
    if content is not None:
        write_list(machine, content)
    before = files(home(machine))
    code, out, _ = setup(machine, typed="")
    assert code == 14
    assert out == (
        HEADING + git_row(machine) + folder_row(folder) + no_list_row(machine) + YOURS + list_file(machine) + NOT_READY
    )
    assert files(home(machine)) == before  # the list is never created


def test_the_list_is_counted_and_never_changed(machine, tmp_path):
    folder = stubs(tmp_path)
    write_config(machine, f"stubs_dir = '{folder}'\n".encode())
    path = write_list(machine, f"{MADE_UP_MARKER}\nAnother made-up line\n")
    before = path.read_bytes()
    code, out, _ = setup(machine, typed="")
    assert code == 0
    assert "  ✔ Internal-marker list  2 strings loaded\n" in out
    assert "Another made-up line" not in out
    assert path.read_bytes() == before


def test_a_set_folder_that_does_not_exist_is_shown_and_never_changed(machine, tmp_path):
    gone = tmp_path / "gone"
    path = write_config(machine, f"stubs_dir = '{gone}'\n".encode())
    before = path.read_bytes()
    write_list(machine)
    code, out, _ = setup(machine, typed="")  # a question would end the run with 130
    assert code == 14
    assert out == HEADING + git_row(machine) + f"  ✘ Stubs folder          {gone} does not exist\n" + LIST_ROW + NOT_READY
    assert path.read_bytes() == before


def test_a_folder_set_by_the_workspace_variable_counts(machine, tmp_path):
    folder = stubs(tmp_path)
    write_list(machine)
    code, out, _ = setup({**machine, "KOVAC_WORKSPACE": str(folder)}, typed="")
    assert code == 0
    assert folder_row(folder) in out
    assert not config_file(machine).exists()


# --- the question -----------------------------------------------------------------------

def test_yes_writes_the_line_and_shows_the_list_again(machine, tmp_path):
    folder = stubs(tmp_path)
    write_list(machine)
    code, out, err = setup(machine, typed=f"{folder}\ny\n")
    assert (code, err) == (0, "")
    assert out == (
        HEADING + git_row(machine) + NO_FOLDER_ROW + LIST_ROW + ASK
        + f"One line to add at the top of {config_file(machine)}:\n  stubs_dir = '{folder}'\n" + WRITE
        + "Written. Now:\n" + git_row(machine) + folder_row(folder) + LIST_ROW + READY
    )
    assert config_file(machine).read_bytes() == f"stubs_dir = '{folder}'\n".encode()
    assert files(home(machine)) == ["config.toml", "internal_markers.txt"]


def test_yes_from_nothing_makes_kovacs_folder(machine, tmp_path):
    folder = stubs(tmp_path)
    code, out, _ = setup(machine, typed=f"{folder}\ny\n")
    assert code == 14  # the list is still to be written by the person
    assert out.endswith(folder_row(folder) + no_list_row(machine) + YOURS + list_file(machine) + NOT_READY)
    assert files(home(machine)) == ["config.toml"]


@pytest.mark.parametrize("answer", ["n", "", "yep"])
def test_no_writes_nothing(machine, tmp_path, answer):
    folder = stubs(tmp_path)
    write_list(machine)
    code, out, _ = setup(machine, typed=f"{folder}\n{answer}\n")
    assert code == 14
    assert out.endswith(WRITE + "Nothing was written.\n" + NOT_READY)
    assert files(home(machine)) == ["internal_markers.txt"]


def test_a_folder_that_does_not_exist_is_asked_again(machine, tmp_path):
    folder = stubs(tmp_path)
    write_list(machine)
    typed = f"{tmp_path / 'nowhere'}\n~nobody-of-this-name/stubs\n{folder}\ny\n"
    code, out, _ = setup(machine, typed=typed)
    assert code == 0
    assert out.count(ASK) == 3
    assert out.count(NO_FOLDER) == 2


def test_a_file_is_not_a_folder(machine, tmp_path):
    (tmp_path / "a_file").write_text("", encoding="utf-8")
    code, out, _ = setup(machine, typed=f"{tmp_path / 'a_file'}\n\n")
    assert code == 14
    assert out.count(NO_FOLDER) == 1
    assert not home(machine).exists()


def test_no_terminal_only_reports(machine):
    code, out, err = setup(machine)  # five piped answers, none of them read
    assert (code, err) == (14, "")
    assert out == HEADING + git_row(machine) + NO_FOLDER_ROW + no_list_row(machine) + YOURS + list_file(machine) + NOT_READY
    assert not home(machine).exists()


def test_closing_the_input_at_the_question_changes_nothing(machine):
    code, _, err = setup(machine, typed="")
    assert code == 130
    assert err == "kovac: error: Aborted — nothing further was changed.\n"
    assert not home(machine).exists()


# --- the line itself --------------------------------------------------------------------

@pytest.mark.parametrize("quotes", ['"{}"', "'{}'"], ids=["double", "single"])
def test_a_typed_path_may_be_in_quotes(machine, tmp_path, quotes):
    folder = stubs(tmp_path, "my stubs")
    write_list(machine)
    code, _, _ = setup(machine, typed=quotes.format(folder) + "\ny\n")
    assert code == 0
    assert load_config(machine).stubs_folder() == folder


@pytest.mark.parametrize("name", ["R's stubs", "ends with'"])
def test_a_path_with_a_quote_reads_back_as_typed(machine, tmp_path, name):
    folder = stubs(tmp_path, name)
    write_list(machine)
    code, out, _ = setup(machine, typed=f"{folder}\ny\n")
    assert code == 0
    assert folder_row(folder) in out
    assert load_config(machine).stubs_folder() == folder


@pytest.mark.parametrize(
    "text",
    [r"D:\stubs\new", r"D:\R's stubs\new", "/home/a/it's", '/home/a/say "hi"', "/home/a/it's \"x\"\\y", "/home/a/ž"],
)
def test_the_line_reads_back_as_the_same_path(text):
    assert tomllib.loads(set_up.toml_line(text)) == {"stubs_dir": text}


def test_a_windows_path_is_shown_as_it_is():
    assert set_up.toml_line(r"D:\stubs\new") == r"stubs_dir = 'D:\stubs\new'"


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["LF", "CRLF"])
def test_the_line_goes_above_every_old_byte(machine, tmp_path, newline):
    folder = stubs(tmp_path)
    write_list(machine)
    # A table comes last, with no line break at the end: a line added below would land inside it.
    old = newline.join([
        "# my own note", "scan_roots = []", "", "[folder_notes]", "exampletool = 'mine  '", "othertool = 'ž'",
    ]).encode("utf-8")
    write_config(machine, old)
    code, out, err = setup(machine, typed=f"{folder}\ny\n")
    assert (code, err) == (0, "")
    assert folder_row(folder) in out
    assert config_file(machine).read_bytes() == f"stubs_dir = '{folder}'{newline}".encode() + old
    config = load_config(machine)
    assert config.stubs_folder() == folder
    assert dict(config.folder_notes) == {"exampletool": "mine  ", "othertool": "ž"}


def test_a_file_that_starts_with_a_byte_order_mark_stops_setup(machine):
    """kovac cannot read such a file at all, so nothing is asked and nothing is written."""
    old = b"\xef\xbb\xbfgithub_org = 'ExampleOrg'\r\n"
    write_config(machine, old)
    code, out, err = setup(machine, typed="")
    assert (code, out) == (14, "")
    assert err.startswith(f"kovac: error: Config file {config_file(machine)} is not valid TOML: ")
    assert config_file(machine).read_bytes() == old


def test_an_empty_setting_already_there_is_never_changed(machine, tmp_path):
    """A second line of the same name would make the file unreadable, so none is written."""
    folder = stubs(tmp_path)
    old = b"stubs_dir = ''\n"
    write_config(machine, old)
    code, _, err = setup(machine, typed=f"{folder}\ny\n")
    assert code == 14
    assert err.startswith(f"kovac: error: Could not write {config_file(machine)}: ")
    assert config_file(machine).read_bytes() == old
    assert files(home(machine)) == ["config.toml"]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows does not allow a line break in a folder name")
def test_a_folder_name_with_a_line_break_is_never_written(machine, tmp_path, monkeypatch):
    folder = stubs(tmp_path, "two\nlines")
    monkeypatch.chdir(folder)
    code, _, err = setup(machine, typed=".\ny\n")
    assert code == 14
    assert err.startswith(f"kovac: error: Could not write {config_file(machine)}: ")
    assert not config_file(machine).exists()


# --- a write that fails -----------------------------------------------------------------

def test_a_write_that_fails_leaves_the_file_and_no_spare(machine, tmp_path, monkeypatch):
    folder = stubs(tmp_path)
    old = b"github_org = 'ExampleOrg'\n"
    write_config(machine, old)

    def refuse(*_args):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(os, "replace", refuse)
    code, out, err = setup(machine, typed=f"{folder}\ny\n")
    assert code == 14
    assert "Written." not in out
    assert err == f"kovac: error: Could not write {config_file(machine)}: Permission denied.\n"
    assert config_file(machine).read_bytes() == old
    assert files(home(machine)) == ["config.toml"]


def test_kovacs_folder_that_cannot_be_made_is_refused(machine, tmp_path):
    folder = stubs(tmp_path)
    (tmp_path / "a_file").write_text("", encoding="utf-8")
    env = {**machine, "KOVAC_HOME": str(tmp_path / "a_file" / "kovac_home")}
    code, _, err = setup(env, typed=f"{folder}\ny\n")
    assert code == 14
    assert err.startswith(f"kovac: error: Could not write {config_file(env)}: ")


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such permission bits")
def test_the_file_keeps_its_permissions_and_a_link_stays_a_link(machine, tmp_path):
    folder = stubs(tmp_path)
    real = tmp_path / "settings.toml"
    real.write_bytes(b"github_org = 'ExampleOrg'\n")
    real.chmod(0o640)
    home(machine).mkdir()
    config_file(machine).symlink_to(real)
    code, _, _ = setup(machine, typed=f"{folder}\ny\n")
    assert code == 14
    assert config_file(machine).is_symlink()
    assert real.read_bytes() == f"stubs_dir = '{folder}'\ngithub_org = 'ExampleOrg'\n".encode()
    assert stat.S_IMODE(real.stat().st_mode) == 0o640


# --- Windows ----------------------------------------------------------------------------

@pytest.fixture
def on_windows(monkeypatch, not_windows):
    # Only this module's view of the platform: changing sys.platform itself would break finding git.
    monkeypatch.setattr(set_up, "sys", SimpleNamespace(platform="win32"))


def test_windows_gets_the_notepad_command(machine, on_windows):
    write_config(machine, b"handover_shell = 'powershell'\n")
    _, out, _ = setup(machine)
    path = home(machine) / "internal_markers.txt"
    assert out.endswith(YOURS + f"To open it in Notepad:\n  notepad '{path}'\n" + NOT_READY)
    assert "Its file:" not in out


def test_windows_makes_the_folder_first_when_it_is_missing(machine, tmp_path, on_windows):
    env = {**machine, "KOVAC_HOME": str(tmp_path / "R's kovac")}
    _, out, _ = setup(env)
    quoted = str(home(env)).replace("'", "'\\''") if sys.platform != "win32" else str(home(env)).replace("'", "''")
    assert f"To open it in Notepad:\n  mkdir '{quoted}'\n  notepad '{quoted}{os.sep}internal_markers.txt'\n" in out
    assert not home(env).exists()


# --- the command line -------------------------------------------------------------------

def test_verbose_shows_each_git_command(machine):
    out, err = io.StringIO(), io.StringIO()
    main(["setup", "-v"], env=machine, http=FakeHttp(), out=out, err=err, stdin=io.StringIO())
    assert err.getvalue() == "  git --version\n  git config --get user.name\n  git config --get user.email\n"


# --- help -------------------------------------------------------------------------------

def test_help_says_what_it_does(machine):
    out, err = io.StringIO(), io.StringIO()
    assert main(["setup", "--help"], env=machine, http=FakeHttp(), out=out, err=err) == 0
    assert "Show what kovac needs on this computer, and add what is missing after asking." in " ".join(out.getvalue().split())
