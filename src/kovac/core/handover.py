# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The handover guide: what a run did, how it checked it, and what is left.

The guide is an internal file written outside the stub, never committed.
It has a fixed layout: a header, "Done and verified" with evidence, every
stub file with its SHA-256, the checks run, the steps left for the person
in order with exact commands and gates, stop conditions, and what to report
back. A token value never appears in it, and a line holding internal-only
text is withheld.
"""

from __future__ import annotations

import datetime
import hashlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from kovac.core.errors import error
from kovac.core.markers import MarkerList
from kovac.core.models import RunStatus, StubRecord

#: The pending keys about the name on PyPI. One guide step explains both.
PYPI_NAME_KEYS = frozenset({"pypi_name_check", "pypi_name_choice"})
SYDNEY = "Australia/Sydney"
REDACTED = "[redacted]"
WITHHELD = "[line withheld: it contains internal-only text]"
#: The template version shown for an adopted stub, which no kovac template made.
ADOPTED_TEMPLATE = "unknown (adopted: kovac did not make this stub, so it has no template version)"


def template_shown(record: StubRecord) -> str:
    """The template version a guide shows for a recorded stub, saying why when it is unknown
    because the stub was adopted."""
    if record.template_version:
        return record.template_version
    return ADOPTED_TEMPLATE if record.adopted else "unknown"


# --- time ------------------------------------------------------------------------------

@dataclass(frozen=True)
class LocalTime:
    moment: datetime.datetime
    label: str

    @property
    def stamp(self) -> str:
        """``YYYYMMDD-HHMMSS`` for file names."""
        return self.moment.strftime("%Y%m%d-%H%M%S")

    @property
    def shown(self) -> str:
        """``YYYY-MM-DD HH:MM {label}`` for the guide header."""
        return f"{self.moment.strftime('%Y-%m-%d %H:%M')} {self.label}"


def sydney_time(moment: datetime.datetime) -> LocalTime:
    """Sydney time when the time-zone data is present; otherwise this machine's
    local time, labelled with its UTC offset so it is never mistaken for Sydney."""
    try:
        return LocalTime(moment.astimezone(ZoneInfo(SYDNEY)), "Sydney time")
    except (ZoneInfoNotFoundError, ValueError, OSError):
        pass
    local = moment.astimezone()
    offset = local.strftime("%z")
    return LocalTime(local, f"local time (UTC{offset[:3]}:{offset[3:]})")


def date_shown(stamp: str | None) -> str | None:
    """An ISO 8601 time as ``YYYY-MM-DD Sydney``: the date in the guide's zone, with its label.

    Without the zone data the label is the local UTC offset, as in the guide. None when
    the value is missing or not a time with an offset.
    """
    try:
        moment = datetime.datetime.fromisoformat(stamp or "")
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    local = sydney_time(moment)
    label = "Sydney" if local.label == "Sydney time" else local.label
    return f"{local.moment.strftime('%Y-%m-%d')} {label}"


# --- the guide's content ---------------------------------------------------------------

@dataclass(frozen=True)
class Done:
    label: str
    evidence: str


@dataclass(frozen=True)
class LeftStep:
    title: str
    why: str
    commands: tuple[str, ...]
    must_show: str
    gate: str
    #: True when the step itself makes something public: a repository, a push or a tag.
    public: bool = False


@dataclass
class Handover:
    command: str
    status: RunStatus
    display: str
    slug: str
    version: str
    template_version: str
    kovac_version: str
    when: LocalTime
    shell: str
    done: list[Done] = field(default_factory=list)
    #: Steps not run on purpose in this run, each as "{label} — {reason}".
    not_run: list[str] = field(default_factory=list)
    files: list[tuple[str, str]] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    left: list[LeftStep] = field(default_factory=list)
    stops: list[str] = field(default_factory=list)
    report_back: str = ""
    no_files_note: str = "No stub files are on disk."


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render(guide: Handover) -> str:
    """The guide as Markdown, in the fixed layout, ending with one newline."""
    out = [
        f"# {guide.display} stub — handover ({guide.command}, {guide.status})",
        f"{guide.slug} · version {guide.version} · template {guide.template_version} · "
        f"kovac {guide.kovac_version} · {guide.when.shown}",
        "Internal only. Never commit this file.",
        "",
    ]
    if any(step.public for step in guide.left):
        out += [
            "## Before anything public",
            "Get the approval your brand rules need, from whoever keeps them, before the first public step. "
            "Creating the GitHub repository already counts as public.",
            "",
        ]
    out += [
        "## Done and verified",
        "| Step | Evidence |",
        "|---|---|",
    ]
    out += [f"| {_cell(item.label)} | {_cell(item.evidence)} |" for item in guide.done]
    if not guide.done:
        out.append("| (none) | Nothing was done in this run. |")
    if guide.not_run:
        out += ["", "## Not run in this run"]
        out += [f"- {line}" for line in guide.not_run]
    out += ["", "## Files", "| File | SHA-256 |", "|---|---|"]
    out += [f"| {_cell(name)} | {digest} |" for name, digest in guide.files]
    if not guide.files:
        out.append(f"| (none) | {_cell(guide.no_files_note)} |")
    out += ["", "## Checks run"]
    out += [f"- {line}" for line in guide.checks]
    out += ["", "## Left for you, in order"]
    if not guide.left:
        out.append("Nothing. Every step is done.")
    for number, step in enumerate(guide.left, start=1):
        out += [
            f"### {number}. {step.title}",
            step.why,
            f"```{guide.shell}",
            *step.commands,
            "```",
            f"Must show: {step.must_show}",
            f"Gate: {step.gate}",
            "",
        ]
    if guide.left:
        out.pop()
    out += ["", "## Stop conditions"]
    out += [f"- {line}" for line in guide.stops]
    out += ["", "## Report back", guide.report_back]
    return "\n".join(out).rstrip("\n") + "\n"


def scrub(text: str, secrets: Iterable[str], markers: MarkerList) -> str:
    """Replace any secret value, and withhold every line that internal-only text touches,
    including each line of a string that runs across a line break."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    lines = text.split("\n")
    touched = markers.hit_lines(text)
    if not touched and markers.hit(text):
        touched = set(range(1, len(lines) + 1))  # never expected; withhold everything rather than guess
    return "\n".join(WITHHELD if number in touched else line for number, line in enumerate(lines, start=1))


# --- files and paths -------------------------------------------------------------------

def file_hashes(stub: Path) -> list[tuple[str, str]]:
    """Every file under ``stub`` except ``.git/``, sorted, with ``/`` separators."""
    rows = []
    for path in stub.rglob("*"):
        rel = path.relative_to(stub)
        if rel.parts and rel.parts[0] == ".git":
            continue
        if path.is_file():
            rows.append((rel.as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()))
    return sorted(rows)


def check_outside(handover_dir: Path, stub: Path) -> None:
    """Refuse a handover folder that is the stub folder or inside it (exit 13)."""
    folder = handover_dir.resolve()
    tree = stub.resolve()
    if folder == tree or folder.is_relative_to(tree):
        raise error("handover_in_repo", path=handover_dir)


def guide_path(handover_dir: Path, slug: str, command: str, when: LocalTime) -> Path:
    path = handover_dir / f"{slug}.{command}.{when.stamp}.md"
    number = 2
    while path.exists():
        path = handover_dir / f"{slug}.{command}.{when.stamp}-{number}.md"
        number += 1
    return path


def write(path: Path, text: str) -> str | None:
    """Write the guide. Returns None, or the reason it could not be written."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    except OSError as exc:
        return exc.strerror or type(exc).__name__
    return None


# --- shell commands --------------------------------------------------------------------

def quote(shell: str, text: str) -> str:
    """Quote one argument for the person's shell."""
    if shell == "powershell":
        return "'" + text.replace("'", "''") + "'"
    return "'" + text.replace("'", "'\\''") + "'"


def temp_dir_command(shell: str) -> str:
    return "cd $env:TEMP" if shell == "powershell" else 'cd "${TMPDIR:-/tmp}"'


# --- steps that more than one guide explains -------------------------------------------

def steps_for(keys: Iterable[str], *, shell: str, slug: str, version: str, stub: Path) -> list[LeftStep]:
    """The guide steps for the sdist and PyPI-name keys among ``keys``, in the order of
    ``keys``, with the name step once. Every other key is left to the guide's own steps."""
    steps: list[LeftStep] = []
    name_step = False
    # The file name the build writes: the package name with its hyphens as underscores.
    archive = f"{slug.replace('-', '_')}-{version}.tar.gz"
    for key in keys:
        if key == "sdist_check":
            steps.append(LeftStep(
                "Build and list the sdist",
                "kovac could not build it here (the build module is not installed); check that no "
                "TEMPLATE_GUIDE.md, CLAUDE.md or CLAUDE.local.md would be published.",
                (temp_dir_command(shell), "python -m pip install build",
                 f"python -m build --sdist --outdir {quote(shell, slug + '_sdist')} {quote(shell, str(stub))}",
                 f"python -m tarfile -l {quote(shell, f'{slug}_sdist/{archive}')}"),
                "a member list with no TEMPLATE_GUIDE.md, CLAUDE.md or CLAUDE.local.md",
                "None of the three names is listed.",
            ))
        elif key in PYPI_NAME_KEYS and not name_step:
            name_step = True
            steps.append(LeftStep(
                "Check the name on PyPI",
                f"Open https://pypi.org/project/{slug}/. It must show 404 Not Found. Screenshot it. If it shows a project, stop.",
                (f"# In a browser: https://pypi.org/project/{slug}/",),
                "404 Not Found",
                "The 404 screenshot is saved.",
            ))
    return steps


@dataclass(frozen=True)
class PublicSteps:
    """The steps from an empty GitHub account to a release on PyPI, for one stub version.

    ``new`` and ``update`` share them. Each guide says which steps are left and gives
    the parts that differ; ``in_order`` puts them in the order of ``kovac list``.
    """

    slug: str
    org: str
    repo: str
    version: str
    shell: str

    @property
    def github_url(self) -> str:
        return f"https://github.com/{self.org}/{self.repo}"

    def repository(self, why: str) -> LeftStep:
        return LeftStep(
            "Create the GitHub repository",
            why,
            (f"# In a browser: https://github.com/new → Owner {self.org} · Name {self.repo} · Public · nothing added",),
            f"{self.github_url} with the empty-repository quick setup page",
            "The repository exists and is empty.",
            public=True,
        )

    def environment(self) -> LeftStep:
        return LeftStep(
            'Create the "pypi" environment',
            "The publish workflow runs in this environment.",
            (f"# Open {self.github_url}/settings/environments and add an environment named pypi",),
            "an environment named pypi",
            "The environment exists.",
        )

    def publisher(self) -> LeftStep:
        return LeftStep(
            "Add the pending publisher on PyPI",
            "The tag only publishes if PyPI trusts this repository's workflow.",
            ("# Open https://pypi.org/manage/account/publishing/ and add a pending publisher for GitHub:",
             f"# PyPI Project Name: {self.slug}",
             f"# Owner: {self.org}",
             f"# Repository name: {self.repo}",
             "# Workflow name: publish.yml",
             "# Environment name: pypi"),
            f"the pending publisher for {self.slug} in the Publishing list",
            "The pending publisher is listed.",
        )

    def tag(self, title: str, commands: tuple[str, ...], must_show: str) -> LeftStep:
        return LeftStep(
            title,
            f"Pushing the tag publishes {self.slug} {self.version} to PyPI. This is final: the version can never be "
            "used again and its public text cannot be edited.",
            commands,
            must_show,
            f"https://pypi.org/project/{self.slug}/{self.version}/ exists.",
            public=True,
        )

    def release_check(self) -> LeftStep:
        return LeftStep(
            "Check the release from outside the repository",
            "Downloads what PyPI serves, not the local files.",
            (temp_dir_command(self.shell),
             f"python -m pip download {self.slug}=={self.version} --no-deps -d {self.slug}_check"),
            f"`Successfully downloaded {self.slug}`",
            "The download worked.",
        )

    def in_order(
        self, *, repository: LeftStep | None = None, environment: LeftStep | None = None,
        push: LeftStep | None = None, name_check: LeftStep | None = None,
        publisher: LeftStep | None = None, tag: LeftStep | None = None,
    ) -> list[LeftStep]:
        """The steps that are left, in the one order both guides use, then the release check."""
        steps = (repository, environment, push, name_check, publisher, tag, self.release_check())
        return [step for step in steps if step is not None]

    def failed_publish_stop(self) -> str:
        """The stop condition for a publish run that fails after the tag was pushed."""
        return (
            "The publish run fails → do not move, delete or push the tag again. Read the error at "
            f"{self.github_url}/actions, fix the setting and re-run the failed job. "
            "If the fix needs a new commit, or PyPI already shows a file for this version, stop."
        )
