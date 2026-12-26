# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Git, run as a program with list arguments (never through a shell).

Every call runs ``git`` found with ``shutil.which`` in the environment the
runner was given, with no terminal prompts and no standard input. Files are
always staged one path at a time; nothing here can stage a whole tree.
Signing is left to the person's own git configuration.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from kovac.core.errors import error

MIN_VERSION = (2, 28)
STUB_MARKER = "kovac-stub"
DEFAULT_HINT = "Fix the cause shown above, then re-run."
_VERSION_RE = re.compile(r"git version (\d+)\.(\d+)(?:\.(\d+))?")


@dataclass(frozen=True)
class GitResult:
    returncode: int
    stdout: str
    stderr: str


def _value(result: GitResult) -> str | None:
    """The trimmed output of a call that succeeded, or None."""
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else "(no message)"


def short_id(commit: str) -> str:
    """The seven characters of a commit id that a screen shows. The guides keep the full id."""
    return commit[:7]


class GitRunner:
    """Runs git for kovac. Build one per run from the run's environment."""

    def __init__(
        self, env: Mapping[str, str] | None = None, observer: Callable[[str], None] | None = None
    ) -> None:
        self.observer = observer
        base = dict(os.environ if env is None else env)
        # Never wait for a password or an editor that nobody can see.
        base["GIT_TERMINAL_PROMPT"] = "0"
        self.env = base
        found = shutil.which("git", path=base.get("PATH"))
        if found is None:
            raise error("git_missing")
        self.executable = found

    # --- the one place git is started -------------------------------------------------

    def run(
        self,
        args: Sequence[str],
        cwd: Path | None = None,
        *,
        check: bool = True,
        hint: str = DEFAULT_HINT,
    ) -> GitResult:
        if self.observer is not None:
            self.observer("git " + " ".join(args))
        completed = subprocess.run(
            [self.executable, *args],
            cwd=None if cwd is None else str(cwd),
            env=self.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        result = GitResult(completed.returncode, completed.stdout, completed.stderr)
        if check and result.returncode != 0:
            raise error(
                "git_failed",
                subcommand=args[0] if args else "",
                stderr_last_line=_last_line(result.stderr or result.stdout),
                step_hint=hint,
            )
        return result

    def run_bytes(self, args: Sequence[str], cwd: Path, *, stdin: bytes = b"") -> bytes | None:
        """The raw output of a call, or None when it failed. Nothing is decoded or changed."""
        if self.observer is not None:
            self.observer("git " + " ".join(args))
        completed = subprocess.run(
            [self.executable, *args], cwd=str(cwd), env=self.env, input=stdin, capture_output=True, check=False
        )
        return completed.stdout if completed.returncode == 0 else None

    # --- preflight --------------------------------------------------------------------

    def version(self) -> tuple[int, int, int]:
        text = self.run(["--version"]).stdout
        match = _VERSION_RE.search(text)
        if match is None:
            raise error("git_too_old", found=text.strip() or "(unknown)")
        return (int(match.group(1)), int(match.group(2)), int(match.group(3) or 0))

    def check_version(self) -> tuple[int, int, int]:
        found = self.version()
        if found[:2] < MIN_VERSION:
            raise error("git_too_old", found=".".join(str(n) for n in found))
        return found

    def config_value(self, key: str, cwd: Path | None = None) -> str:
        return self.run(["config", "--get", key], cwd, check=False).stdout.strip()

    def check_identity(self, cwd: Path | None = None) -> tuple[str, str]:
        name = self.config_value("user.name", cwd)
        email = self.config_value("user.email", cwd)
        if not name or not email:
            raise error("git_identity")
        return name, email

    # --- a new repository -------------------------------------------------------------

    def init(self, path: Path) -> None:
        self.run(["init", "-q", "-b", "main"], path)

    def add_paths(self, repo: Path, paths: Iterable[str]) -> None:
        """Stage each file by its own path. There is no call that stages everything."""
        for rel in paths:
            if not rel or rel in (".", "*") or rel.startswith("-"):
                raise ValueError(f"refusing to stage {rel!r}; files are staged by path")
            self.run(["add", "--", rel], repo)

    def commit(self, repo: Path, message: str) -> str:
        """Commit the staged files with ``message`` (UTF-8, LF); return the new HEAD."""
        text = message.replace("\r\n", "\n")
        if not text.endswith("\n"):
            text += "\n"
        handle, name = tempfile.mkstemp(prefix="kovac-commit-", suffix=".txt")
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
            self.run(["commit", "-q", "-F", name], repo)
        finally:
            Path(name).unlink(missing_ok=True)
        head = self.head(repo)
        assert head is not None
        return head

    # --- reading state ----------------------------------------------------------------

    def ls_files(self, repo: Path) -> list[str]:
        out = self.run(["ls-files", "-z"], repo).stdout
        return sorted(name for name in out.split("\0") if name)

    def changed_files(self, repo: Path) -> list[str]:
        """Tracked files with changes, staged or not. Untracked files are not counted:
        kovac stages by path, so a stray untracked file is never committed."""
        out = self.run(["status", "--porcelain", "-z", "--untracked-files=no"], repo).stdout
        return [entry[3:] for entry in out.split("\0") if len(entry) > 3]

    def untracked_files(self, repo: Path) -> list[str]:
        """Files git does not track and does not ignore (a folder is shown once)."""
        out = self.run(["ls-files", "--others", "--exclude-standard", "--directory", "-z"], repo).stdout
        return sorted(name for name in out.split("\0") if name)

    def require_clean(self, repo: Path) -> None:
        if self.changed_files(repo):
            raise error("dirty_tree", path=repo)

    def head(self, repo: Path) -> str | None:
        result = self.run(["rev-parse", "-q", "--verify", "HEAD^{commit}"], repo, check=False)
        return _value(result)

    def head_subject(self, repo: Path) -> str | None:
        if self.head(repo) is None:
            return None
        return self.run(["log", "-1", "--format=%s"], repo).stdout.rstrip("\n")

    def rev(self, repo: Path, ref: str) -> str | None:
        result = self.run(["rev-parse", "-q", "--verify", f"{ref}^{{commit}}"], repo, check=False)
        return _value(result)

    def is_ancestor(self, repo: Path, older: str, newer: str) -> bool:
        result = self.run(["merge-base", "--is-ancestor", older, newer], repo, check=False)
        if result.returncode in (0, 1):
            return result.returncode == 0
        raise error(
            "git_failed",
            subcommand="merge-base",
            stderr_last_line=_last_line(result.stderr),
            step_hint=DEFAULT_HINT,
        )

    # --- remotes ----------------------------------------------------------------------

    def remote_url(self, repo: Path, name: str = "origin") -> str | None:
        result = self.run(["remote", "get-url", name], repo, check=False)
        return _value(result)

    def add_remote(self, repo: Path, url: str, name: str = "origin") -> None:
        self.run(["remote", "add", name, url], repo)

    def fetch(self, repo: Path, name: str = "origin") -> None:
        self.run(["fetch", "-q", "--tags", name], repo,
                 hint="Check your network and access to the repository, then re-run.")

    def sync_main(self, repo: Path, name: str = "origin", branch: str = "main") -> str:
        """Bring local ``branch`` up to ``name/branch`` without merging or rewriting.

        Returns ``"up to date"``, ``"fast-forwarded"``, ``"ahead"`` (local commits not
        yet pushed) or ``"no remote branch"``. Diverged history is refused (exit 13).
        """
        self.fetch(repo, name)
        local = self.rev(repo, "HEAD")
        remote = self.rev(repo, f"refs/remotes/{name}/{branch}")
        if remote is None:
            return "no remote branch"
        if local == remote:
            return "up to date"
        if local is not None and self.is_ancestor(repo, local, remote):
            self.run(["merge", "-q", "--ff-only", f"{name}/{branch}"], repo)
            return "fast-forwarded"
        if local is not None and self.is_ancestor(repo, remote, local):
            return "ahead"
        raise error("diverged", path=repo)

    def ls_remote(self, remote: str, ref: str, cwd: Path | None = None) -> str | None:
        """The commit the full ref ``ref`` points to on ``remote`` (a name or URL), or None."""
        out = self.run(["ls-remote", remote, ref], cwd,
                       hint="Check your network and access to the repository, then re-run.").stdout
        refs = {}
        for line in out.splitlines():
            sha, _, name = line.partition("\t")
            refs[name] = sha
        return refs.get(f"{ref}^{{}}") or refs.get(ref)

    def push(self, repo: Path, refspec: str, name: str = "origin", *, set_upstream: bool = False) -> None:
        args = ["push", "-q"]
        if set_upstream:
            args.append("-u")
        self.run([*args, name, refspec], repo,
                 hint="Check that your git credentials can push to this repository, then re-run with --resume.")

    def clone(self, url: str, dest: Path) -> None:
        self.run(["clone", "-q", url, str(dest)],
                 hint="Check the repository name and your access to it, or pass --path to a local clone.")

    # --- tags -------------------------------------------------------------------------

    def tag_target(self, repo: Path, tag: str) -> str | None:
        return self.rev(repo, f"refs/tags/{tag}")

    def create_tag(self, repo: Path, tag: str) -> bool:
        """Tag HEAD. Returns False when the tag already points at HEAD (reused).

        A tag that points at another commit is refused (exit 13).
        """
        head = self.head(repo)
        existing = self.tag_target(repo, tag)
        if existing is not None:
            if existing == head:
                return False
            raise error("tag_conflict", tag=tag)
        # A lightweight tag, never signed: a person's tag-signing setting would
        # otherwise turn it into an annotated tag and open an editor nobody sees.
        self.run(["-c", "tag.gpgSign=false", "tag", tag], repo)
        return True


# --- the marker that says kovac made this folder -------------------------------------

def stub_marker_path(repo: Path) -> Path:
    return repo / ".git" / STUB_MARKER


def write_stub_marker(repo: Path, slug: str) -> None:
    stub_marker_path(repo).write_text(slug + "\n", encoding="utf-8", newline="\n")


def read_stub_marker(repo: Path) -> str | None:
    try:
        return stub_marker_path(repo).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None
