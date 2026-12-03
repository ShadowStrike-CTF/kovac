# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The git runner, against real local repositories (git is never faked)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from conftest import TEST_GIT_EMAIL, TEST_GIT_NAME, sealed_git_env

from kovac.core import git as git_module
from kovac.core.errors import KovacError
from kovac.core.git import GitRunner, read_stub_marker, write_stub_marker

GIT_SOURCE = Path(git_module.__file__)


def _repo(git: GitRunner, path: Path, files: dict[str, str] | None = None) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git.init(path)
    for name, text in (files or {}).items():
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    return path


def _committed(git: GitRunner, path: Path, files: dict[str, str], message: str = "chore: first") -> str:
    _repo(git, path, files)
    git.add_paths(path, sorted(files))
    return git.commit(path, message)


def _bare(git: GitRunner, path: Path) -> Path:
    git.run(["init", "-q", "--bare", "-b", "main", str(path)])
    return path


# --- preflight -----------------------------------------------------------------------

def test_gt_git_missing_exit_9(tmp_path):
    with pytest.raises(KovacError) as info:
        GitRunner({"PATH": str(tmp_path / "nothing-here")})
    assert info.value.exit_code == 9 and info.value.key == "git_missing"
    assert info.value.message == "git was not found on PATH."


def test_gt_version_is_new_enough(git_env):
    assert GitRunner(git_env).check_version()[:2] >= (2, 28)


def test_gt_too_old_exit_9(git_env, monkeypatch):
    git = GitRunner(git_env)
    monkeypatch.setattr(git, "version", lambda: (2, 27, 9))
    with pytest.raises(KovacError) as info:
        git.check_version()
    assert info.value.exit_code == 9
    assert info.value.message == "git 2.27.9 is too old; kovac needs 2.28 or newer."


def test_gt_identity(git_env):
    assert GitRunner(git_env).check_identity() == (TEST_GIT_NAME, TEST_GIT_EMAIL)


def test_gt_no_identity_exit_9(tmp_path):
    git = GitRunner(sealed_git_env(tmp_path / "bare_home", identity=False))
    with pytest.raises(KovacError) as info:
        git.check_identity()
    assert info.value.exit_code == 9 and info.value.key == "git_identity"


def test_gt_never_prompts(git_env):
    assert GitRunner(git_env).env["GIT_TERMINAL_PROMPT"] == "0"


# --- init, staging, commit -----------------------------------------------------------

def test_gt_init_makes_main(git_env, tmp_path):
    git = GitRunner(git_env)
    repo = _repo(git, tmp_path / "stub")
    assert git.run(["symbolic-ref", "HEAD"], repo).stdout.strip() == "refs/heads/main"
    assert git.head(repo) is None and git.head_subject(repo) is None


def test_gt_stage_by_path_only(git_env, tmp_path):
    git = GitRunner(git_env)
    repo = _repo(git, tmp_path / "stub", {"a.txt": "a\n", "b.txt": "b\n", "stray.txt": "x\n"})
    git.add_paths(repo, ["a.txt", "b.txt"])
    git.commit(repo, "chore: two files")
    assert git.ls_files(repo) == ["a.txt", "b.txt"]


@pytest.mark.parametrize("bad", [".", "*", "-A", "--all", ""])
def test_gt_whole_tree_staging_is_refused(git_env, tmp_path, bad):
    git = GitRunner(git_env)
    repo = _repo(git, tmp_path / "stub", {"a.txt": "a\n"})
    with pytest.raises(ValueError):
        git.add_paths(repo, [bad])
    assert git.ls_files(repo) == []


def test_gt_no_whole_tree_staging_in_source():
    """No git call in the runner stages a whole tree."""
    tree = ast.parse(GIT_SOURCE.read_text(encoding="utf-8"))
    strings = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    assert not strings & {"-A", "--all", "--update"}


def test_gt_commit_message_utf8_and_lf(git_env, tmp_path):
    git = GitRunner(git_env)
    message = "chore: initial stub — Démo namespace secured\r\n\r\nCo-Authored-By: Example (Model) <noreply@example.invalid>"
    sha = _committed(git, tmp_path / "stub", {"a.txt": "a\n"}, message)
    raw = git.run(["cat-file", "commit", sha], tmp_path / "stub").stdout
    body = raw.split("\n\n", 1)[1]
    assert body == "chore: initial stub — Démo namespace secured\n\nCo-Authored-By: Example (Model) <noreply@example.invalid>\n"
    assert git.head_subject(tmp_path / "stub") == "chore: initial stub — Démo namespace secured"


def test_gt_commit_message_file_is_removed(git_env, tmp_path, monkeypatch):
    made = []
    real = git_module.tempfile.mkstemp

    def spy(*args, **kwargs):
        handle, name = real(*args, **kwargs)
        made.append(Path(name))
        return handle, name

    monkeypatch.setattr(git_module.tempfile, "mkstemp", spy)
    git = GitRunner(git_env)
    _committed(git, tmp_path / "stub", {"a.txt": "a\n"})
    assert made and not any(path.exists() for path in made)
    assert not any(path.is_relative_to(tmp_path / "stub") for path in made)


def test_gt_commit_with_nothing_staged_exit_9(git_env, tmp_path):
    git = GitRunner(git_env)
    repo = _repo(git, tmp_path / "stub")
    with pytest.raises(KovacError) as info:
        git.commit(repo, "chore: empty")
    assert info.value.exit_code == 9 and info.value.key == "git_failed"
    assert info.value.message.startswith("git commit failed: ")
    assert info.value.hint == "Fix the cause shown above, then re-run."


def test_gt_unicode_file_names(git_env, tmp_path):
    git = GitRunner(git_env)
    repo = _repo(git, tmp_path / "stub", {"dé mo.txt": "x\n"})
    git.add_paths(repo, ["dé mo.txt"])
    git.commit(repo, "chore: one")
    assert git.ls_files(repo) == ["dé mo.txt"]


# --- clean tree ----------------------------------------------------------------------

def test_gt_dirty_tree_exit_13(git_env, tmp_path):
    git = GitRunner(git_env)
    repo = tmp_path / "stub"
    _committed(git, repo, {"a.txt": "a\n"})
    git.require_clean(repo)
    (repo / "a.txt").write_text("changed\n", encoding="utf-8")
    with pytest.raises(KovacError) as info:
        git.require_clean(repo)
    assert info.value.exit_code == 13 and info.value.key == "dirty_tree"
    assert info.value.message == f"{repo} has uncommitted changes."


def test_gt_staged_change_is_dirty(git_env, tmp_path):
    git = GitRunner(git_env)
    repo = tmp_path / "stub"
    _committed(git, repo, {"a.txt": "a\n"})
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    git.add_paths(repo, ["b.txt"])
    assert git.changed_files(repo) == ["b.txt"]


def test_gt_untracked_file_is_not_dirty(git_env, tmp_path):
    git = GitRunner(git_env)
    repo = tmp_path / "stub"
    _committed(git, repo, {"a.txt": "a\n"})
    (repo / "notes.txt").write_text("x\n", encoding="utf-8")
    git.require_clean(repo)


# --- remotes and sync ----------------------------------------------------------------

def _pushed_pair(git: GitRunner, tmp_path: Path) -> tuple[Path, Path]:
    origin = _bare(git, tmp_path / "origin.git")
    repo = tmp_path / "stub"
    _committed(git, repo, {"a.txt": "a\n"})
    git.add_remote(repo, str(origin))
    git.push(repo, "main", set_upstream=True)
    return origin, repo


def test_gt_remote_url_and_push(git_env, tmp_path):
    git = GitRunner(git_env)
    origin, repo = _pushed_pair(git, tmp_path)
    assert git.remote_url(repo) == str(origin)
    assert git.remote_url(repo, "upstream") is None
    assert git.ls_remote("origin", "refs/heads/main", repo) == git.head(repo)
    assert git.ls_remote(str(origin), "refs/heads/other") is None


def test_gt_sync_up_to_date_and_ahead(git_env, tmp_path):
    git = GitRunner(git_env)
    _, repo = _pushed_pair(git, tmp_path)
    assert git.sync_main(repo) == "up to date"
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    git.add_paths(repo, ["b.txt"])
    git.commit(repo, "chore: local only")
    assert git.sync_main(repo) == "ahead"


def test_gt_sync_fast_forwards(git_env, tmp_path):
    git = GitRunner(git_env)
    origin, repo = _pushed_pair(git, tmp_path)
    other = tmp_path / "other"
    git.clone(str(origin), other)
    (other / "c.txt").write_text("c\n", encoding="utf-8")
    git.add_paths(other, ["c.txt"])
    new_head = git.commit(other, "chore: elsewhere")
    git.push(other, "main")
    assert git.sync_main(repo) == "fast-forwarded"
    assert git.head(repo) == new_head


def test_gt_diverged_exit_13(git_env, tmp_path):
    git = GitRunner(git_env)
    origin, repo = _pushed_pair(git, tmp_path)
    other = tmp_path / "other"
    git.clone(str(origin), other)
    (other / "c.txt").write_text("c\n", encoding="utf-8")
    git.add_paths(other, ["c.txt"])
    git.commit(other, "chore: elsewhere")
    git.push(other, "main")
    (repo / "d.txt").write_text("d\n", encoding="utf-8")
    git.add_paths(repo, ["d.txt"])
    local = git.commit(repo, "chore: here")
    with pytest.raises(KovacError) as info:
        git.sync_main(repo)
    assert info.value.exit_code == 13 and info.value.key == "diverged"
    assert git.head(repo) == local


def test_gt_sync_with_empty_remote(git_env, tmp_path):
    git = GitRunner(git_env)
    origin = _bare(git, tmp_path / "origin.git")
    repo = tmp_path / "stub"
    _committed(git, repo, {"a.txt": "a\n"})
    git.add_remote(repo, str(origin))
    assert git.sync_main(repo) == "no remote branch"


def test_gt_clone_failure_exit_9(git_env, tmp_path):
    git = GitRunner(git_env)
    with pytest.raises(KovacError) as info:
        git.clone(str(tmp_path / "no-such.git"), tmp_path / "dest")
    assert info.value.exit_code == 9
    assert info.value.message.startswith("git clone failed: ")
    assert info.value.hint == "Check the repository name and your access to it, or pass --path to a local clone."


# --- tags ----------------------------------------------------------------------------

def test_gt_tag_create_reuse_and_conflict(git_env, tmp_path):
    git = GitRunner(git_env)
    repo = tmp_path / "stub"
    first = _committed(git, repo, {"a.txt": "a\n"})
    assert git.create_tag(repo, "v0.0.1") is True
    assert git.tag_target(repo, "v0.0.1") == first
    assert git.create_tag(repo, "v0.0.1") is False
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    git.add_paths(repo, ["b.txt"])
    git.commit(repo, "chore: second")
    with pytest.raises(KovacError) as info:
        git.create_tag(repo, "v0.0.1")
    assert info.value.exit_code == 13 and info.value.key == "tag_conflict"
    assert info.value.message == "Tag v0.0.1 already exists and points to a different commit."


def test_gt_tag_is_lightweight_even_with_tag_signing_on(git_env, tmp_path):
    config = Path(git_env["GIT_CONFIG_GLOBAL"])
    config.write_text(
        config.read_text(encoding="utf-8").replace("[tag]\n\tgpgsign = false", "[tag]\n\tgpgsign = true"),
        encoding="utf-8",
    )
    assert "gpgsign = true" in config.read_text(encoding="utf-8")
    git = GitRunner(git_env)
    repo = tmp_path / "stub"
    head = _committed(git, repo, {"a.txt": "a\n"})
    assert git.create_tag(repo, "v0.0.1") is True
    assert git.run(["cat-file", "-t", "refs/tags/v0.0.1"], repo).stdout.strip() == "commit"
    assert git.tag_target(repo, "v0.0.1") == head


def test_gt_tag_push_seen_by_ls_remote(git_env, tmp_path):
    git = GitRunner(git_env)
    origin, repo = _pushed_pair(git, tmp_path)
    git.create_tag(repo, "v0.0.1")
    assert git.ls_remote(str(origin), "refs/tags/v0.0.1") is None
    git.push(repo, "refs/tags/v0.0.1")
    assert git.ls_remote(str(origin), "refs/tags/v0.0.1") == git.head(repo)


# --- the stub marker -----------------------------------------------------------------

def test_gt_stub_marker(git_env, tmp_path):
    git = GitRunner(git_env)
    repo = _repo(git, tmp_path / "stub")
    assert read_stub_marker(repo) is None
    write_stub_marker(repo, "exampletool")
    assert read_stub_marker(repo) == "exampletool"
    assert git.ls_files(repo) == []
    assert read_stub_marker(tmp_path / "missing") is None


def test_gt_runner_uses_list_args_never_a_shell():
    tree = ast.parse(GIT_SOURCE.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "shell":
            pytest.fail("shell= is passed to subprocess")
    assert "subprocess.run(" in GIT_SOURCE.read_text(encoding="utf-8")
