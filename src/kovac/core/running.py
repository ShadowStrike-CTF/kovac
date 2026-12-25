# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Which copy of kovac is running: a working copy with its commit, or an installed copy.

The published name and the working code share a version number, so the version
alone cannot tell them apart. Finding out never stops with an error: when git
cannot answer, the version stands alone.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

from kovac.core.errors import KovacError
from kovac.core.git import short_id
from kovac.core.inventory import read_only_git

#: Variables that would make git answer for a repository other than this one.
OTHER_REPOSITORY = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR")


def running_lines(
    package: Path, version: str, env: Mapping[str, str], observer: Callable[[str], None] | None = None
) -> list[str]:
    """The two lines of ``kovac version``. ``package`` is the folder kovac runs from."""
    return [f"kovac {version}{_copy(package, env, observer)}", f"Running from {package}"]


def _copy(package: Path, env: Mapping[str, str], observer: Callable[[str], None] | None) -> str:
    repo = package.parent.parent
    if (package.parent.name, package.name) != ("src", "kovac") or not (repo / ".git").exists():
        return " (installed copy, commit not known)"
    own = {name: value for name, value in env.items() if name not in OTHER_REPOSITORY}
    # git must not look for a repository in the folders above this one.
    own["GIT_CEILING_DIRECTORIES"] = str(repo.parent)
    try:
        git = read_only_git(own, observer)
        commit = git.head(repo)
        changed = bool(commit) and bool(git.changed_files(repo))
    except (KovacError, OSError):  # git is missing, does not start, or fails
        return ""
    if not commit:
        return ""
    return f" (working copy, commit {short_id(commit)}{', with local changes' if changed else ''})"
