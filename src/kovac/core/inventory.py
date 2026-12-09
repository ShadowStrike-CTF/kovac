# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""A read-only stock-take of the stub folders and the local development repos.

For each folder under the stubs folder it reads: is it a git repo, which GitHub
repo its ``origin`` points to, its version, its HEAD, whether kovac made it,
and where its development happens. It makes no network call and writes
nothing: every git command is a read, run with ``GIT_OPTIONAL_LOCKS=0`` so
git does not even refresh an index, and nothing is ever fetched.

The folder list and the notes come from the person's own config file; this
module holds no folder name of its own.
"""

from __future__ import annotations

import tomllib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kovac.core import validate
from kovac.core.handover import date_shown
from kovac.core.git import GitRunner
from kovac.core.models import PublicText, StubRecord

GROUP_BEFORE = "Made before kovac"
GROUP_KOVAC = "Made by kovac"
GROUP_DEV = "Development repos with no stub"
GROUPS = (GROUP_BEFORE, GROUP_KOVAC, GROUP_DEV)

LOCAL = "local"
CLOUD = "cloud"
BOTH = "local and cloud"
STUB_ONLY = "stub only"
#: A git stub whose matching development repos all point to another GitHub repo.
OTHER_REPO = "found, other GitHub repo"
#: A folder with no git for which no development repo was found.
NONE_FOUND = "none found"
#: A folder with no git whose matching development repos all have a remote: with
#: no origin of its own there is nothing to compare them with.
NOT_COMPARED = "found, not compared (no git)"
NOT_CHECKED = "not checked"
NOT_CHECKED_SHOWN = "not checked (no scan roots)"

CAN_UPDATE = "kovac can update it"
NO_GIT = "no git"
NOT_ADOPTED = "not adopted"
RELEASED = "released: kovac will not update it"

#: History actions that mean kovac made, or took in, the stub.
KOVAC_ACTIONS = ("new", "adopt")


def stub_files(import_name: str) -> frozenset[str]:
    """The six files a stub is made of (the template's list, package folder renamed)."""
    return frozenset({
        "pyproject.toml", "README.md", "LICENSE", ".gitignore", ".github/workflows/publish.yml",
        f"src/{import_name}/__init__.py",
    })


def repo_name_from_url(url: str | None) -> str | None:
    """The repository name an ``origin`` URL points to: host and owner dropped,
    a trailing ``.git`` dropped. Compare the result ignoring case."""
    if not url:
        return None
    text = url.strip().rstrip("/\\")
    for separator in ("/", "\\", ":"):
        text = text.rsplit(separator, 1)[-1]
    if text.lower().endswith(".git"):
        text = text[:-4]
    return text or None


def read_only_git(env: Mapping[str, str], observer: Callable[[str], None] | None = None) -> GitRunner:
    """A git runner that never takes git's optional locks (no index refresh)."""
    return GitRunner({**env, "GIT_OPTIONAL_LOCKS": "0"}, observer=observer)


def _same(a: str | None, b: str | None) -> bool:
    return bool(a) and bool(b) and a.casefold() == b.casefold()


@dataclass
class GitFacts:
    """What a read-only look at one repo found. ``None`` means not read."""

    remote: str | None = None
    github_repo: str | None = None
    head: str | None = None
    head_date: str | None = None
    commit_count: int | None = None
    clean: bool | None = None
    tracked: list[str] = field(default_factory=list)
    problem: str | None = None


def read_git(git: GitRunner, repo: Path, *, full: bool = True) -> GitFacts:
    """Read a repo's facts. Any git command that fails is recorded, never raised."""
    facts = GitFacts()
    remote = git.run(["remote", "get-url", "origin"], repo, check=False)
    if remote.returncode == 0 and remote.stdout.strip():
        facts.remote = remote.stdout.strip()
        facts.github_repo = repo_name_from_url(facts.remote)
    if not full:
        return facts
    head = git.run(["log", "-1", "--format=%h%x09%cI"], repo, check=False)
    if head.returncode == 0 and head.stdout.strip():
        facts.head, _, facts.head_date = head.stdout.strip().partition("\t")
        count = git.run(["rev-list", "--count", "HEAD"], repo, check=False)
        if count.returncode == 0 and count.stdout.strip().isdigit():
            facts.commit_count = int(count.stdout.strip())
    else:
        facts.commit_count = 0
    status = git.run(["status", "--porcelain", "-z", "--untracked-files=no"], repo, check=False)
    if status.returncode == 0:
        facts.clean = not status.stdout.strip("\0")
    else:
        lines = (status.stderr or status.stdout).strip().splitlines()
        facts.problem = lines[-1].strip() if lines else "no message"
    files = git.run(["ls-files", "-z"], repo, check=False)
    if files.returncode == 0:
        facts.tracked = sorted(name for name in files.stdout.split("\0") if name)
    return facts


def read_project(folder: Path) -> tuple[str | None, str | None]:
    """``[project] name`` and ``version`` from the folder's ``pyproject.toml``, if readable."""
    try:
        project = tomllib.loads((folder / "pyproject.toml").read_text(encoding="utf-8")).get("project", {})
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None, None
    if not isinstance(project, dict):
        return None, None
    name, version = project.get("name"), project.get("version")
    return (name if isinstance(name, str) else None, version if isinstance(version, str) else None)


@dataclass
class DevRepo:
    name: str
    path: Path
    github_repo: str | None
    has_remote: bool


@dataclass
class Row:
    group: str
    folder: str
    path: Path
    slug: str | None
    git: bool
    github_repo: str | None = None
    version: str | None = None
    head: str | None = None
    head_date: str | None = None
    commit_count: int | None = None
    clean: bool | None = None
    made_by_kovac: bool = False
    development: str = NOT_CHECKED
    dev_repos: list[str] = field(default_factory=list)
    status: str = ""
    note: str | None = None

    @property
    def development_shown(self) -> str:
        return NOT_CHECKED_SHOWN if self.development == NOT_CHECKED else self.development

    @property
    def status_shown(self) -> str:
        return f"{self.status} — {self.note}" if self.note else self.status

    def to_json(self) -> dict[str, Any]:
        return {
            "group": self.group, "folder": self.folder, "path": str(self.path), "slug": self.slug,
            "git": self.git, "github_repo": self.github_repo, "version": self.version, "head": self.head,
            "head_date": self.head_date, "commit_count": self.commit_count, "clean": self.clean,
            "made_by_kovac": self.made_by_kovac, "development": self.development,
            "dev_repos": list(self.dev_repos), "status": self.status, "note": self.note,
        }

    def to_record(self, recorded_at: str) -> dict[str, Any]:
        """The registry ``inventory`` object for this stub folder (git stubs only)."""
        return {
            "slug": self.slug, "path": str(self.path), "git": self.git, "github_repo": self.github_repo,
            "version": self.version, "head": self.head, "head_date": self.head_date,
            "commit_count": self.commit_count, "development": self.development,
            "dev_repos": list(self.dev_repos), "recorded_at": recorded_at,
        }


@dataclass
class Inventory:
    stubs_dir: Path
    stubs_dir_found: bool
    scan_roots: list[Path]
    missing_roots: list[Path]
    rows: list[Row]

    def group(self, name: str) -> list[Row]:
        return [row for row in self.rows if row.group == name]

    def recordable(self) -> list[Row]:
        """The rows ``--record`` writes: stub folders under git (never a no-git folder)."""
        return [row for row in self.rows if row.group != GROUP_DEV and row.git]


def _children(folder: Path) -> list[Path]:
    try:
        entries = sorted(folder.iterdir(), key=lambda p: p.name.casefold())
    except OSError:
        return []
    return [p for p in entries if p.is_dir() and not p.name.startswith(".")]


def find_dev_repos(git: GitRunner, roots: Iterable[Path], skip: Iterable[Path] = ()) -> list[DevRepo]:
    """Every sub-folder of each scan root that holds ``.git`` (a stub folder is skipped)."""
    skipped = {p.resolve() for p in skip}
    found: list[DevRepo] = []
    for root in roots:
        for child in _children(root):
            if not (child / ".git").exists() or child.resolve() in skipped:
                continue
            facts = read_git(git, child, full=False)
            found.append(DevRepo(child.name, child, facts.github_repo, facts.remote is not None))
    return found


def development(
    slug: str, stub_repo: str | None, extra_tracked: bool, dev_repos: list[DevRepo], roots_given: bool,
    git: bool = True,
) -> tuple[str, list[DevRepo]]:
    """Where development happens, saying only what was found.

    ``local``, ``cloud`` and ``local and cloud`` as before. Otherwise: for a git stub,
    ``stub only`` when no development repo matched and ``found, other GitHub repo``
    when the only matches point elsewhere; for a folder with no git, ``none found``
    when nothing matched and ``found, not compared (no git)`` when every match has a
    remote (the folder has no origin to compare it with).

    A development repo matches only when its folder name equals the slug, ignoring case.
    """
    if not roots_given:
        return NOT_CHECKED, []
    matches = [repo for repo in dev_repos if repo.name.casefold() == slug.casefold()]
    local = any(not repo.has_remote for repo in matches)
    cloud = extra_tracked or any(_same(repo.github_repo, stub_repo) for repo in matches)
    if local and cloud:
        return BOTH, matches
    if local:
        return LOCAL, matches
    if cloud:
        return CLOUD, matches
    if not git:
        return (NOT_COMPARED if matches else NONE_FOUND), matches
    return (OTHER_REPO if matches else STUB_ONLY), matches


def made_by_kovac(record: StubRecord | None) -> bool:
    return record is not None and any(entry.action in KOVAC_ACTIONS for entry in record.history)


def status(
    *, git: bool, record: StubRecord | None, version: str | None,
    refuses_from: tuple[int, int, int] = validate.STUB_CEILING,
) -> str:
    """``kovac can update it``, or every reason it cannot, joined with ``; ``."""
    if not git:
        return NO_GIT
    reasons: list[str] = []
    kovac_made = made_by_kovac(record)
    if not kovac_made:
        reasons.append(NOT_ADOPTED)
    elif record.public_text == PublicText.RELEASED:
        reasons.append(RELEASED)
    shown = version if version is not None else (record.version if kovac_made else None)
    parts = validate.parse_version(shown or "")
    if shown is None:
        reasons.append("no version in pyproject.toml")
    elif parts is None or parts >= refuses_from:
        reasons.append(f"at {shown}: 0.1.0 or above needs a decision by whoever keeps your brand rules first")
    if kovac_made and version is not None and record.version != version:
        reasons.append(f"versions differ (registry {record.version}, pyproject.toml {version})")
    return "; ".join(reasons) if reasons else CAN_UPDATE


def take(
    stubs_dir: Path,
    scan_roots: list[Path],
    records: list[StubRecord],
    git: GitRunner,
    note_for: Callable[[str], str | None] = lambda name: None,
    refuses_from: tuple[int, int, int] = validate.STUB_CEILING,
) -> Inventory:
    """Take stock. Reads only; never raises for what it finds in a folder."""
    by_slug = {record.slug: record for record in records}
    found_dir = stubs_dir.is_dir()
    stub_folders = _children(stubs_dir) if found_dir else []
    existing_roots = [root for root in scan_roots if root.is_dir()]
    missing_roots = [root for root in scan_roots if not root.is_dir()]
    dev_repos = find_dev_repos(git, existing_roots, skip=stub_folders)
    roots_given = bool(scan_roots)

    rows: list[Row] = []
    matched: set[Path] = set()
    for folder in stub_folders:
        name, version = read_project(folder)
        slug = name or folder.name
        is_git = (folder / ".git").exists()
        row = Row(GROUP_BEFORE, folder.name, folder, slug, is_git, version=version, note=note_for(folder.name))
        extra = False
        if is_git:
            facts = read_git(git, folder)
            row.github_repo, row.head, row.head_date = facts.github_repo, facts.head, facts.head_date
            row.commit_count, row.clean = facts.commit_count, facts.clean
            extra = bool(set(facts.tracked) - stub_files(slug.replace("-", "_")))
            record = by_slug.get(slug)
            row.made_by_kovac = made_by_kovac(record)
            row.group = GROUP_KOVAC if row.made_by_kovac else GROUP_BEFORE
            row.status = status(git=True, record=record, version=version, refuses_from=refuses_from)
            if facts.problem:
                row.status += f"; git could not read it ({facts.problem})"
        else:
            row.status = NO_GIT
        row.development, matches = development(slug, row.github_repo, extra, dev_repos, roots_given, git=is_git)
        row.dev_repos = [str(repo.path) for repo in matches]
        matched |= {repo.path for repo in matches}
        rows.append(row)

    rows.sort(key=lambda r: (GROUPS.index(r.group), (r.slug or r.folder).casefold()))
    for repo in sorted(dev_repos, key=lambda r: r.name.casefold()):
        if repo.path in matched:
            continue
        rows.append(Row(
            GROUP_DEV, repo.name, repo.path, None, True, github_repo=repo.github_repo,
            development=LOCAL if not repo.has_remote else CLOUD, dev_repos=[str(repo.path)],
            status="no stub", note=note_for(repo.name),
        ))
    return Inventory(stubs_dir, found_dir, list(scan_roots), missing_roots, rows)


def facts_for(
    folder: Path, slug: str, scan_roots: list[Path], git: GitRunner,
) -> tuple[str, list[str]]:
    """The development facts for one stub folder (used by ``adopt``)."""
    existing = [root for root in scan_roots if root.is_dir()]
    dev_repos = find_dev_repos(git, existing, skip=[folder])
    facts = read_git(git, folder)
    extra = bool(set(facts.tracked) - stub_files(slug.replace("-", "_")))
    label, matches = development(slug, facts.github_repo, extra, dev_repos, bool(scan_roots))
    return label, [str(repo.path) for repo in matches]


# --- the table, on screen and in the inventory file -----------------------------------

COLUMNS = ("SLUG", "GIT", "GITHUB REPO", "VERSION", "HEAD", "DEVELOPMENT", "DEV REPOS", "STATUS")
FILE_COLUMNS = ("Slug", "Git", "GitHub repo", "Version", "HEAD", "Development", "Dev repos", "Status")
FILE_PREFIX = "inventory"


def cells(row: Row) -> tuple[str, ...]:
    """One row as text cells; ``-`` where nothing was read."""
    head = " ".join(part for part in (row.head, date_shown(row.head_date)) if part) or "-"
    return (
        row.slug or row.folder,
        "yes" if row.git else "no git",
        row.github_repo or "-",
        row.version or "-",
        head,
        row.development_shown,
        "; ".join(row.dev_repos) or "-",
        row.status_shown,
    )


def file_path(handover_dir: Path, stamp: str) -> Path:
    """``{handover_dir}/inventory.{stamp}.md``; an existing name gets ``-2``, ``-3`` and so on."""
    path = handover_dir / f"{FILE_PREFIX}.{stamp}.md"
    number = 2
    while path.exists():
        path = handover_dir / f"{FILE_PREFIX}.{stamp}-{number}.md"
        number += 1
    return path


def inside_a_repo(folder: Path, result: Inventory) -> Path | None:
    """The scanned folder that ``folder`` is, or sits inside, if any."""
    target = folder.resolve()
    for row in result.rows:
        repo = row.path.resolve()
        if target == repo or target.is_relative_to(repo):
            return row.path
    return None


def _md(text: str) -> str:
    return text.replace("|", "\\|")


def render_markdown(result: Inventory, shown_time: str, kovac_version: str) -> str:
    """The inventory file: the same groups and columns as the screen."""
    roots = ", ".join(str(root) for root in result.scan_roots) or "none set"
    out = [
        f"# kovac inventory — {shown_time}",
        f"kovac {kovac_version} · read only: no network call, nothing written in any repository",
        "Internal only. Never commit this file.",
        "",
        f"Stubs folder: {result.stubs_dir}" + ("" if result.stubs_dir_found else " (not found)"),
        f"Scan roots: {roots}",
    ]
    out += [f"Scan root not found: {root}" for root in result.missing_roots]
    for group in GROUPS:
        rows = result.group(group)
        out += ["", f"## {group} ({len(rows)})"]
        if not rows:
            out.append("None.")
            continue
        out.append("| " + " | ".join(FILE_COLUMNS) + " |")
        out.append("|" + "---|" * len(FILE_COLUMNS))
        out += ["| " + " | ".join(_md(cell) for cell in cells(row)) + " |" for row in rows]
    return "\n".join(out) + "\n"
