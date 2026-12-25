# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""``kovac version``: which copy is running, and from where. It never stops with an error."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from fakes import FakeHttp
from stubhelp import git_commit_all

from kovac import __version__
from kovac.cli import main as cli
from kovac.core.git import GitRunner

PLAIN = f"kovac {__version__}"


@pytest.fixture
def working_copy(git_env, tmp_path) -> Path:
    """A made-up repository holding ``src/kovac``, with one commit."""
    repo = tmp_path / "copy"
    package = repo / "src" / "kovac"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("# made up\n", encoding="utf-8", newline="\n")
    git_commit_all(git_env, repo, "test: made-up copy")
    return repo


def version(env, monkeypatch, package: Path) -> str:
    """The first line of ``kovac version`` run from ``package``. The second line, exit 0 and
    an empty stderr are checked every time."""
    monkeypatch.setattr(cli, "PACKAGE_FOLDER", package)
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(["version"], env=env, http=FakeHttp(), out=out, err=err)
    assert (code, err.getvalue()) == (0, "")
    first, second, end = out.getvalue().split("\n")
    assert (second, end) == (f"Running from {package}", "")
    return first


def test_a_working_copy_shows_seven_characters_of_its_commit(git_env, monkeypatch, working_copy):
    head = GitRunner(git_env).head(working_copy)
    first = version(git_env, monkeypatch, working_copy / "src" / "kovac")
    assert first == f"{PLAIN} (working copy, commit {head[:7]})"


def test_a_changed_tracked_file_is_a_local_change_and_a_new_file_is_not(git_env, monkeypatch, working_copy):
    package, short = working_copy / "src" / "kovac", GitRunner(git_env).head(working_copy)[:7]
    (package / "new_file.py").write_text("# made up\n", encoding="utf-8")
    assert version(git_env, monkeypatch, package) == f"{PLAIN} (working copy, commit {short})"
    (package / "__init__.py").write_text("# made up, then changed\n", encoding="utf-8")
    assert version(git_env, monkeypatch, package) == f"{PLAIN} (working copy, commit {short}, with local changes)"


@pytest.mark.parametrize("folder", ["site-packages/kovac", "src/kovac", "src/othertool"])
def test_a_copy_outside_a_repository_is_an_installed_copy(git_env, monkeypatch, tmp_path, folder):
    package = tmp_path / "installed" / folder
    package.mkdir(parents=True)
    if folder == "src/othertool":
        (tmp_path / "installed" / ".git").mkdir()
    assert version(git_env, monkeypatch, package) == f"{PLAIN} (installed copy, commit not known)"


def test_git_is_only_read(git_env, monkeypatch, working_copy):
    """Not even git's index is refreshed, although a file's time has changed."""
    package = working_copy / "src" / "kovac"
    (package / "__init__.py").touch()
    index = working_copy / ".git" / "index"
    before = (index.read_bytes(), index.stat().st_mtime_ns)
    assert "local changes" not in version(git_env, monkeypatch, package)
    assert (index.read_bytes(), index.stat().st_mtime_ns) == before


def test_another_repository_never_answers(git_env, monkeypatch, tmp_path, working_copy):
    """Neither one named in the environment nor one in a folder above."""
    package = working_copy / "src" / "kovac"
    short = GitRunner(git_env).head(working_copy)[:7]
    other = tmp_path / "other"
    other.mkdir()
    (other / "notes.txt").write_text("made up\n", encoding="utf-8")
    git_commit_all(git_env, other, "test: made-up other work")
    env = {**git_env, "GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}
    assert version(env, monkeypatch, package) == f"{PLAIN} (working copy, commit {short})"

    inner = working_copy / "inner"
    (inner / "src" / "kovac").mkdir(parents=True)
    (inner / ".git").mkdir()  # not a usable repository, so git would look in the folders above
    assert version(git_env, monkeypatch, inner / "src" / "kovac") == PLAIN


# --- git cannot answer: the plain line, never an error ------------------------------

def test_git_missing_gives_the_plain_line(git_env, monkeypatch, tmp_path, working_copy):
    empty = tmp_path / "empty"
    empty.mkdir()
    env = {**git_env, "PATH": str(empty)}
    assert version(env, monkeypatch, working_copy / "src" / "kovac") == PLAIN


def test_no_commit_to_find_gives_the_plain_line(git_env, monkeypatch, tmp_path):
    package = tmp_path / "copy" / "src" / "kovac"
    package.mkdir(parents=True)
    GitRunner(git_env).init(tmp_path / "copy")
    assert version(git_env, monkeypatch, package) == PLAIN


def test_a_failed_check_for_changes_gives_the_plain_line(git_env, monkeypatch, working_copy):
    """git still finds the commit here, but cannot read its index."""
    (working_copy / ".git" / "index").write_bytes(b"not an index")
    assert GitRunner(git_env).head(working_copy) is not None
    assert version(git_env, monkeypatch, working_copy / "src" / "kovac") == PLAIN


def test_git_that_does_not_start_gives_the_plain_line(git_env, monkeypatch, working_copy):
    def broken(*_args, **_kwargs):
        raise OSError("made-up failure to start git")

    monkeypatch.setattr("kovac.core.git.subprocess.run", broken)
    assert version(git_env, monkeypatch, working_copy / "src" / "kovac") == PLAIN
