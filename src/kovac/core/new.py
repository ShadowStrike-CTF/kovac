# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""``kovac new``: make a stub, check it, commit it locally and record it.

By default a run prepares the stub only: nothing is created on GitHub and
nothing is pushed or tagged; the handover guide lists those steps for the
person. A ``--full`` run also creates the repository and its "pypi"
environment, pushes, and tags after the trusted-publisher gate.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import unicodedata
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from kovac import __version__
from kovac.core import handover, validate
from kovac.core.errors import ERROR_CLASSES, ExitCode, KovacError, error
from kovac.core.git import read_stub_marker, write_stub_marker
from kovac.core.github import GitHubClient, clone_url
from kovac.core.handover import Done, Handover, LeftStep
from kovac.core.models import (
    GitHubState,
    GitHubStatus,
    HistoryEntry,
    PublicText,
    PyPIState,
    PyPIStatus,
    RunStatus,
    StubRecord,
    StubSpec,
)
from kovac.core.pypi import PYPI_JSON_URL, PyPIClient
from kovac.core.runstate import RunJournal
from kovac.core.sdist import NOT_RUN, NOT_RUN_REASON, Builder, check_sdist, python_build
from kovac.core.template import TemplateSource
from kovac.core.workflow import Context, Mark, Step, Workflow, step_line

COMMAND = "new"
SUBJECT = "chore: initial stub — {display} namespace secured"
TRAILER = "Co-Authored-By: Digger ({model}) <noreply@anthropic.com>"
#: Shown beside "GitHub check" when there is no token to check with.
GITHUB_NOT_CHECKED = "not checked: GITHUB_TOKEN is not set"
PLACEHOLDER_GREP = 'git grep -n -w -E "PACKAGENAME|DISPLAYNAME|REPONAME|ONELINER|YEAR"'
_PLACEHOLDER_RE = re.compile(r"\b(PACKAGENAME|DISPLAYNAME|REPONAME|ONELINER|YEAR)\b")

PROMPT_SLUG = "PyPI package name (lowercase, hyphens allowed): "
PROMPT_DISPLAY = "Display name (e.g. Canalis): "
PROMPT_TIER = "Tier:\n  1) Suite\n  2) SA Tools\n  3) CTF Line\n  4) Personal\nChoose 1-4: "
PROMPT_ORIGIN = (
    "Origin:\n  1) d\n  2) sa\n  3) m\n  4) c\n  5) infra  — patch-wide infrastructure\nChoose 1-5: "
)
PROMPT_C2 = (
    "{display} has origin {origin}, but Tier {tier} is {holder}. "
    "Has the IP been assigned to {holder} in writing? [y/N]: "
)
PROMPT_TEXT = (
    'Public text:\n  1) walled   — "{walled}"\n'
    '  2) reserved — "{reserved}" (a name with no concept yet)\nChoose 1-2 [1]: '
)

#: What each pending step key means, in the words shown on screen. The registry keeps the keys.
PENDING_WORDS = {
    "pypi_name_check": "check the name on PyPI",
    "pypi_name_choice": "choose a name PyPI does not show as taken",
    "sdist_check": "check the sdist",
    "github_repo": "create the GitHub repository",
    "pypi_environment": "create the pypi environment",
    "push": "push to GitHub",
    "trusted_publisher": "add the trusted publisher on PyPI",
    "tag": "push the tag",
}


def text_prompt(rules, tier: int, display: str) -> str:
    """The public-text question, each choice previewed exactly as the line would be written."""
    return PROMPT_TEXT.format(
        walled=rules.public_line(tier, "walled", display), reserved=rules.public_line(tier, "reserved", display),
    )


def pending_word(key: str) -> str:
    """One pending step in the words shown on screen."""
    return PENDING_WORDS.get(key, key.replace("_", " "))


def pending_words(keys: list[str]) -> str:
    return ", ".join(pending_word(key) for key in keys)


def tier_words(tier: int, entry) -> str:
    """``Tier 2 (Strategos)``: the tier with the name it publishes under."""
    return f"Tier {tier} ({entry.author})"
PROMPT_REPO = "GitHub repository name [{slug}]: "
PROMPT_STDLIB = "Continue with this name? [y/N]: "
PROMPT_PROCEED = "Proceed? [y/N]: "
PROMPT_W1 = "Use this existing empty repository? [y/N]: "
PROMPT_W7 = "Run the GitHub and PyPI steps now? [y/N]: "
PROMPT_GATE = (
    "Before tagging: the tag v{version} will start the PyPI publish workflow.\n"
    "It only succeeds if PyPI trusts this repository:\n"
    "  PyPI → Your account → Publishing → Add a (pending) publisher\n"
    "  Owner: {org} · Repository: {repo} · Workflow: publish.yml · Environment: pypi\n"
    "Is the trusted publisher configured? [y/N]: "
)
#: Shown for the create step when an existing empty repository was used: nothing was created.
EXISTING_REPO_REASON = "not created: the existing empty repository was used"
#: Why the trusted-publisher check is not run when no tag is wanted.
NO_TAG_REASON = "not run: --no-tag"
#: Why the PyPI check did no work when --force passed an answer that was not "available".
PYPI_FORCED_REASONS = {
    "unknown": "not run: PyPI could not be reached; --force",
    "taken": "not run: PyPI shows the name as taken; --force",
}
#: The pending step left when --force carried a run past each PyPI answer.
PYPI_PENDING_KEYS = {"unknown": "pypi_name_check", "taken": "pypi_name_choice"}
#: Stops that a resumed run only gets past with --force: PyPI could not be reached.
FORCE_TO_RESUME = frozenset({"pypi_unknown"})
#: The PyPI hint in a dry run, which leaves no run to resume.
PYPI_UNKNOWN_DRY_RUN_HINT = "Check your connection, or re-run with --force to skip the check."
W7_TEXT = (
    "Creating a GitHub repository has not passed its contract test yet. --full creates the repo, "
    "pushes and tags, and the tag publishes to PyPI."
)


# --- inputs and dependencies -----------------------------------------------------------

@dataclass
class NewOptions:
    """Flags for one run, already resolved against the environment and config."""

    slug: str | None = None
    display: str | None = None
    tier: str | None = None
    origin: str | None = None
    text: str | None = None
    family: str | None = None
    repo: str | None = None
    org: str = ""
    workspace: Path = Path(".")
    folder_source: str = ""
    """Which setting chose ``workspace``, in words for the summary."""
    handover_dir: Path = Path(".")
    template: Path | None = None
    force: bool = False
    yes: bool = False
    no_input: bool = False
    no_tag: bool = False
    resume: bool = False
    dry_run: bool = False
    full: bool = False


@dataclass
class NewDeps:
    pypi: PyPIClient
    github: GitHubClient | None
    trailer_model: str
    sdist_builder: Builder = python_build
    remote_url: Any = None
    """Optional ``(org, repo) -> url`` for the push remote; tests use a local bare repository."""


@dataclass
class NewOutcome:
    status: RunStatus
    exit_code: int
    lines: list[str] = field(default_factory=list)
    """Final checklist (stdout), ending with the handover line."""
    error: KovacError | None = None
    progress: list[str] = field(default_factory=list)
    guide_path: Path | None = None
    guide_text: str = ""
    guide_unwritten: str | None = None
    """Why the guide could not be written (W6), or None."""


# --- small helpers ---------------------------------------------------------------------

def trailer_line(model: str) -> str:
    return TRAILER.format(model=model)


def check_trailer_model(model: str | None, markers, config_path: Path) -> str:
    """The configured trailer model, checked (exit 14)."""
    if not model or not model.strip():
        raise error("trailer_unset", config_path=config_path)
    if any(ch in model for ch in "<>\r\n"):
        raise error("trailer_invalid", reason="it contains <, > or a line break", config_path=config_path)
    if markers.hit(model):
        raise error("trailer_invalid", reason="it contains internal-only text", config_path=config_path)
    return model.strip()


def commit_message(display: str, model: str, markers) -> str:
    message = f"{SUBJECT.format(display=display)}\n\n{trailer_line(model)}\n"
    if markers.hit(message):
        raise error("trailer_invalid", reason="the commit message would contain internal-only text",
                    config_path="the kovac config")
    return message


def _owners_text(status: PyPIStatus) -> str:
    if not status.owners:
        return "unknown"
    text = ", ".join(f"{owner.name} ({owner.role})" for owner in status.owners)
    if status.owners_from_metadata:
        text += " (package metadata, not PyPI account)"
    return text


def pypi_text(status: PyPIStatus) -> str:
    if status.state == PyPIState.AVAILABLE_UNCONFIRMED:
        return "available — not found on PyPI"
    if status.state == PyPIState.UNKNOWN:
        return f"unknown — {status.reason or 'no answer'}"
    return (
        f"taken — owners: {_owners_text(status)}; latest {status.latest_version or 'unknown'}, "
        f"last upload {_upload_date(status)}"
    )


def _upload_date(status: PyPIStatus) -> str:
    return status.last_upload[:10] if status.last_upload else "unknown"


def github_text(status: GitHubStatus) -> str:
    if status.state == GitHubState.NOT_CHECKED:
        return "not checked (GITHUB_TOKEN not set)"
    if status.state == GitHubState.ABSENT:
        return "name free"
    if status.state == GitHubState.EXISTS_EMPTY:
        return "exists but is empty"
    if status.state == GitHubState.EXISTS:
        return f"exists ({status.reason or status.url or 'exists'})"
    return f"unknown — {status.reason or 'no answer'}"


def spec_to_inputs(spec: StubSpec) -> dict[str, Any]:
    data = asdict(spec)
    data["public_text"] = str(spec.public_text)
    return data


def spec_from_inputs(data: dict[str, Any]) -> StubSpec:
    try:
        return StubSpec(
            slug=str(data["slug"]), display_name=str(data["display_name"]), tier=int(data["tier"]),
            origin=str(data["origin"]), public_text=PublicText(data["public_text"]), repo=str(data["repo"]),
            org=str(data["org"]), year=int(data["year"]), family=data.get("family"),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise error("journal_corrupt", path="the run journal", reason=f"its inputs cannot be read ({exc})") from exc


# --- the run ---------------------------------------------------------------------------

class NewRun:
    def __init__(self, opts: NewOptions, ctx: Context, deps: NewDeps) -> None:
        self.opts = opts
        self.ctx = ctx
        self.deps = deps
        self.rules = ctx.rules
        self.template: TemplateSource | None = None
        self.spec: StubSpec | None = None
        self.target: Path | None = None
        self.pypi_status: PyPIStatus | None = None
        self.github_status: GitHubStatus | None = None
        self.full = opts.full
        self.sdist_result = None
        self.flow: Workflow | None = None

    # --- preflight ---------------------------------------------------------------------

    def preflight(self) -> None:
        """Checks that need no slug: git, the template. (Markers, config, trailer and
        rules are checked by the caller before this object exists.)"""
        git = self.ctx.git
        git.check_version()
        git.check_identity()
        self.template = TemplateSource.resolve(self.opts.template)
        self.template.check_required(self.ctx.markers)
        for message in self.template.warnings:
            self.ctx.reporter.warning(message)
        if self.full and self.deps.github is None:
            raise error("github_no_token", org=self.opts.org)

    def _check_slug_free(self, slug: str) -> None:
        if self.opts.resume:
            return
        if self.ctx.registry.get(slug) is not None:
            raise error("already_registered", slug=slug)
        if RunJournal.exists(self.ctx.config.home, slug, COMMAND):
            raise error(
                "journal_exists", command=COMMAND, slug=slug,
                journal_path=self.ctx.config.home / "runs" / f"{slug}.{COMMAND}.json",
            )

    # --- asking ------------------------------------------------------------------------

    def _ask(self, prompt: str, check, value: str | None, field_name: str, flag: str) -> str:
        """A field from its flag, or asked; re-asked after each error (§2.1)."""
        if value is not None:
            result = check(value)
            if result.ok:
                return result.value
            if self.opts.no_input:
                validate.require(result, field_name)
            self.ctx.reporter.info(f"  ✘ {result.error}")
        elif self.opts.no_input:
            raise error("missing_field", field=field_name, flag=flag)
        while True:
            result = check(self.ctx.prompter.ask(prompt))
            if result.ok:
                return result.value
            self.ctx.reporter.info(f"  ✘ {result.error}")

    def _confirm(self, prompt: str) -> bool:
        """A confirmation --yes answers. With --no-input and no --yes: aborted (exit 130)."""
        if self.opts.yes:
            return True
        if self.opts.no_input:
            raise error("aborted")
        return self.ctx.prompter.confirm(prompt)

    def collect(self) -> StubSpec:
        opts, rules = self.opts, self.rules
        while True:
            slug = self._ask(PROMPT_SLUG, validate.slug, opts.slug, "Package name", "SLUG")
            warning = validate.slug(slug).warning
            if warning is None:
                break
            self.ctx.reporter.info(warning)
            if self._confirm(PROMPT_STDLIB):
                break
            opts.slug = None
        self._check_slug_free(slug)
        if opts.no_input:
            # Every required field is checked before any network call starts.
            for value, field_name, flag in (
                (opts.display, "Display name", "--display"), (opts.tier, "Tier", "--tier"),
                (opts.origin, "Origin", "--origin"),
            ):
                if value is None:
                    raise error("missing_field", field=field_name, flag=flag)
        with ThreadPoolExecutor(max_workers=2) as pool:
            pypi_future = pool.submit(self.deps.pypi.check, slug)
            display = self._ask(PROMPT_DISPLAY, validate.display, opts.display, "Display name", "--display")
            tier = int(self._ask(PROMPT_TIER, validate.tier, opts.tier, "Tier", "--tier"))
            entry = rules.tier(tier)
            origin = self._ask(
                PROMPT_ORIGIN, lambda raw: validate.origin(raw, rules.accepted_origins), opts.origin,
                "Origin", "--origin",
            )
            rules.check_origin_tier(origin, tier)
            if rules.needs_written_assignment(origin, tier):
                prompt = PROMPT_C2.format(display=display, origin=origin, tier=tier, holder=entry.holder)
                if opts.no_input or not self.ctx.prompter.confirm(prompt):
                    raise error(
                        "rule_refused",
                        reason=(
                            f"{display} has origin {origin}; a Tier {tier} stub needs the IP "
                            f"assigned to {entry.holder} in writing first."
                        ),
                    )
            if opts.text is not None or opts.no_input:
                text = opts.text or rules.default_text
            else:
                prompt = text_prompt(rules, tier, display)
                text = self._ask(prompt, lambda raw: validate.text_mode(raw or "1"), None, "Public text", "--text")
            if opts.repo is not None or opts.no_input:
                repo = validate.require(validate.repo(opts.repo or slug), "Repository name")
            else:
                repo = self._ask(
                    PROMPT_REPO.format(slug=slug), lambda raw: validate.repo(raw or slug), None,
                    "Repository name", "--repo",
                )
            github_future: Future | None = None
            if self.deps.github is not None:
                github_future = pool.submit(self.deps.github.repo_status, opts.org, repo)
            self.pypi_status = pypi_future.result()
            self.github_status = (
                github_future.result() if github_future is not None else GitHubStatus(GitHubState.NOT_CHECKED)
            )
        year = self.ctx.clock().astimezone().year
        family = unicodedata.normalize("NFC", opts.family.strip()) if opts.family else None
        self.spec = StubSpec(slug, display, tier, origin, PublicText(text), repo, opts.org, year, family)
        self.target = opts.workspace / repo
        handover.check_outside(opts.handover_dir, self.target)
        return self.spec

    def summary_lines(self) -> list[str]:
        spec, entry = self.spec, self.rules.tier(self.spec.tier)
        public_line = self.rules.public_line(spec.tier, str(spec.public_text), spec.display_name)
        source = f" ({self.opts.folder_source})" if self.opts.folder_source else ""
        return [
            "About to scaffold:",
            f"  Package   : {spec.slug}  (import {spec.import_name})",
            f"  Display   : {spec.display_name}",
            f"  Version   : v{self.rules.initial_version}",
            f"  Tier      : {tier_words(spec.tier, entry)}, origin {spec.origin}",
            f"  Public    : {public_line}",
            f"  GitHub    : github.com/{spec.org}/{spec.repo}",
            f"  Local     : {self.target}{source}",
            f"  PyPI      : {pypi_text(self.pypi_status)}",
            f"  Repo      : {github_text(self.github_status)}",
        ]

    # --- steps -------------------------------------------------------------------------

    @property
    def version(self) -> str:
        return self.rules.initial_version

    @property
    def tag(self) -> str:
        return f"v{self.version}"

    def _step_pypi(self, flow: Workflow) -> dict[str, Any]:
        if self.pypi_status is None:
            self.pypi_status = self.deps.pypi.check(self.spec.slug)
        status, slug = self.pypi_status, self.spec.slug
        if status.state != PyPIState.AVAILABLE_UNCONFIRMED:
            if not self.opts.force:
                if status.state == PyPIState.TAKEN:
                    raise error(
                        "pypi_taken", slug=slug, owners=_owners_text(status),
                        version=status.latest_version or "unknown", date=_upload_date(status),
                    )
                failure = error("pypi_unknown", slug=slug, reason=status.reason or "no answer")
                if self.opts.dry_run:
                    # A dry run leaves no run to resume.
                    failure.hint = PYPI_UNKNOWN_DRY_RUN_HINT
                raise failure
            self.ctx.reporter.warning(
                f'Continuing although PyPI reports "{slug}" as {status.state.value.split("_")[0]} '
                "(--force). Publishing will fail unless you own this project."
            )
        url = PYPI_JSON_URL.format(slug=slug)
        data = {"evidence": f"GET {url} → {pypi_text(status)}"}
        if status.state != PyPIState.AVAILABLE_UNCONFIRMED:
            data["forced"] = status.state.value
        return data

    def _step_github(self, flow: Workflow) -> dict[str, Any]:
        if self.github_status is None:
            self.github_status = (
                self.deps.github.repo_status(self.spec.org, self.spec.repo)
                if self.deps.github is not None else GitHubStatus(GitHubState.NOT_CHECKED)
            )
        status, spec = self.github_status, self.spec
        if status.state == GitHubState.UNKNOWN:
            code = ExitCode(status.exit_code or ExitCode.NETWORK)
            raise ERROR_CLASSES[code]("github_check", status.reason or "GitHub did not answer.", None)
        if status.state == GitHubState.EXISTS:
            if status.reason == "redirects to another name":
                raise error("github_repo_renamed", org=spec.org, repo=spec.repo)
            raise error("github_repo_exists", org=spec.org, repo=spec.repo)
        if status.state == GitHubState.EXISTS_EMPTY:
            self.ctx.reporter.warning(f"Repository {spec.org}/{spec.repo} already exists but is empty.")
            if not self._confirm(PROMPT_W1):
                raise error("declined_reuse", org=spec.org, repo=spec.repo)
        where = f"GET https://api.github.com/repos/{spec.org}/{spec.repo} → " if status.state != GitHubState.NOT_CHECKED else ""
        return {"evidence": where + github_text(status), "state": str(status.state), "url": status.url}

    def _generate_done(self, flow: Workflow) -> bool:
        return self.target.is_dir() and read_stub_marker(self.target) == self.spec.slug

    def _step_generate(self, flow: Workflow) -> dict[str, Any]:
        target = self.target
        if target.exists() and (not target.is_dir() or any(target.iterdir())):
            raise error("target_exists", path=target)
        scratch = Path(tempfile.mkdtemp(prefix="kovac-render-"))
        try:
            built = scratch / "stub"
            result = self.template.render(self.spec, self.rules, built, self.ctx.markers)
            for message in result.warnings:
                if message not in self.template.warnings:
                    self.ctx.reporter.warning(message)
            hits = [
                f"{rel}:{n}" for rel, path in _walk(built) for n, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1)
                if _PLACEHOLDER_RE.search(line)
            ]
            if hits:
                raise error("template_leftover", token="(placeholder)", file=", ".join(hits))
            if target.is_dir():
                target.rmdir()
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(built), str(target))
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        self.ctx.git.init(target)
        write_stub_marker(target, self.spec.slug)
        files = [rel for rel, _ in _walk(target)]
        return {"path": str(target), "files": files}

    def _step_sdist(self, flow: Workflow) -> dict[str, Any]:
        result = check_sdist(self.target, self.rules.sdist_forbidden, self.rules.sdist_pending, self.deps.sdist_builder)
        if result.pending:
            self.ctx.reporter.info(
                f"  The sdist includes {', '.join(result.pending)}, which the brand rules list as pending. "
                "Nothing to do now."
            )
        self.sdist_result = result
        return {"ran": result.ran, "members": list(result.members), "pending": list(result.pending)}

    def _step_create_repo(self, flow: Workflow) -> dict[str, Any]:
        spec = self.spec
        checked = flow.data.get("github") or {}
        if checked.get("state") == GitHubState.EXISTS_EMPTY:
            # The check found it empty and the person chose to use it: nothing to create.
            return {"html_url": checked.get("url") or f"https://github.com/{spec.org}/{spec.repo}",
                    "clone_url": clone_url(spec.org, spec.repo), "existed_empty": True}
        public_line = self.rules.public_line(spec.tier, str(spec.public_text), spec.display_name)
        created = self.deps.github.create_repo(spec.org, spec.repo, public_line)
        return {"html_url": created.html_url, "clone_url": created.clone_url, "existed_empty": created.existed_empty}

    def _step_environment(self, flow: Workflow) -> dict[str, Any]:
        reason = self.deps.github.ensure_environment(self.spec.org, self.spec.repo)
        if reason is not None:
            self.ctx.reporter.warning(
                f'Could not create the "pypi" environment ({reason}). Create it manually: GitHub → '
                f'{self.spec.org}/{self.spec.repo} → Settings → Environments → New environment → "pypi".'
            )
        return {"created": reason is None, "reason": reason}

    def _expected_subject(self) -> str:
        return SUBJECT.format(display=self.spec.display_name)

    def _commit_done(self, flow: Workflow) -> bool:
        return self.target.is_dir() and self.ctx.git.head_subject(self.target) == self._expected_subject()

    def _step_commit(self, flow: Workflow) -> dict[str, Any]:
        git, target = self.ctx.git, self.target
        files = sorted(rel for rel, _ in _walk(target))
        message = commit_message(self.spec.display_name, self.deps.trailer_model, self.ctx.markers)
        git.add_paths(target, files)
        sha = git.commit(target, message)
        listed = git.ls_files(target)
        if listed != files:
            raise error("template_output", reason=f"git ls-files lists {listed}, not the rendered files {files}")
        return {"commit": sha, "files": files}

    def _remote(self) -> str:
        spec = self.spec
        if self.deps.remote_url is not None:
            return self.deps.remote_url(spec.org, spec.repo)
        created = self.flow.data.get("create_repo") or {}
        return created.get("clone_url") or clone_url(spec.org, spec.repo)

    def _push_done(self, flow: Workflow) -> bool:
        git = self.ctx.git
        if not self.target.is_dir() or git.remote_url(self.target) is None:
            return False
        head = git.head(self.target)
        return head is not None and git.ls_remote("origin", "refs/heads/main", self.target) == head

    def _step_push(self, flow: Workflow) -> dict[str, Any]:
        git, target = self.ctx.git, self.target
        if git.remote_url(target) is None:
            git.add_remote(target, self._remote())
        git.push(target, "main", set_upstream=True)
        return {"remote_head": git.ls_remote("origin", "refs/heads/main", target)}

    def _tag_done(self, flow: Workflow) -> bool:
        git = self.ctx.git
        if not self.target.is_dir() or git.remote_url(self.target) is None:
            return False
        head = git.head(self.target)
        return head is not None and git.ls_remote("origin", f"refs/tags/{self.tag}", self.target) == head

    def _gate_skip(self, flow: Workflow) -> str | None:
        """With --no-tag nothing is checked: the step is shown as not run, never as done."""
        return NO_TAG_REASON if self.opts.no_tag else None

    def _step_gate(self, flow: Workflow) -> dict[str, Any]:
        prompt = PROMPT_GATE.format(version=self.version, org=self.spec.org, repo=self.spec.repo)
        if self.opts.yes:
            # --yes never answers this question: it is not asked, so it is not confirmed
            # and the tag is not pushed. Only a person's own "y" pushes the tag.
            return {"confirmed": False, "reason": "--yes"}
        if self.opts.no_input:
            return {"confirmed": False, "reason": "--no-input"}
        return {"confirmed": self.ctx.prompter.confirm(prompt)}

    def _tag_wanted(self, flow: Workflow) -> bool:
        return bool((flow.data.get("gate") or {}).get("confirmed"))

    def _step_tag(self, flow: Workflow) -> dict[str, Any]:
        git, target = self.ctx.git, self.target
        git.create_tag(target, self.tag)
        git.push(target, f"refs/tags/{self.tag}")
        return {"tag": self.tag, "remote": git.ls_remote("origin", f"refs/tags/{self.tag}", target)}

    def pending(self, flow: Workflow) -> list[str]:
        items = []
        forced = (flow.data.get("pypi") or {}).get("forced")
        if forced in PYPI_PENDING_KEYS:
            items.append(PYPI_PENDING_KEYS[forced])
        if not (flow.data.get("sdist") or {}).get("ran", True):
            items.append("sdist_check")
        if not self.full:
            return items + ["github_repo", "pypi_environment", "push", "trusted_publisher", "tag"]
        if not (flow.data.get("environment") or {}).get("created", True):
            items.append("pypi_environment")
        if flow.marks().get("tag") not in (Mark.DONE, Mark.SKIPPED):
            items += ["trusted_publisher", "tag"]
        return items

    def _record_done(self, flow: Workflow) -> bool:
        record = self.ctx.registry.get(self.spec.slug)
        commit = (flow.data.get("commit") or {}).get("commit") or self.ctx.git.head(self.target)
        if record is None or not record.history:
            return False
        tagged = flow.marks().get("tag") in (Mark.DONE, Mark.SKIPPED)
        return record.history[-1].commit == commit and (record.last_tag is not None) == tagged

    def _step_record(self, flow: Workflow) -> dict[str, Any]:
        spec, rules, now = self.spec, self.rules, self.ctx.now()
        entry = rules.tier(spec.tier)
        commit = (flow.data.get("commit") or {}).get("commit") or self.ctx.git.head(self.target)
        tagged = flow.marks().get("tag") in (Mark.DONE, Mark.SKIPPED)
        existing = self.ctx.registry.get(spec.slug)
        record = StubRecord(
            slug=spec.slug, import_name=spec.import_name, display_name=spec.display_name, tier=spec.tier,
            origin=spec.origin, owner=entry.owner, family=spec.family, public_text=str(spec.public_text),
            released_text=None, rules_version=rules.rules_version, version=self.version, github_org=spec.org,
            repo=spec.repo, github_url=f"https://github.com/{spec.org}/{spec.repo}", local_path=str(self.target),
            template_version=self.template.version, created_at=existing.created_at if existing else now,
            updated_at=now, last_tag=self.tag if tagged else None, pending=self.pending(flow),
            history=[
                item for item in (existing.history if existing else [])
                if not (item.action == "new" and item.commit == commit)
            ] + [HistoryEntry("new", now, self.version, [], commit, self.tag if tagged else None, __version__)],
        )
        self.ctx.registry.upsert(record)
        return {"at": now, "commit": commit}

    def steps(self) -> list[Step]:
        steps = [
            Step("pypi", "PyPI check", self._step_pypi,
                 not_run=lambda data: PYPI_FORCED_REASONS.get(data.get("forced", ""))),
            Step("github", "GitHub check", self._step_github,
                 skip=lambda flow: GITHUB_NOT_CHECKED if self.deps.github is None else None),
            Step("generate", "Generate stub", self._step_generate, self._generate_done),
            Step("sdist", "Sdist check", self._step_sdist,
                 not_run=lambda data: None if data.get("ran", True) else NOT_RUN_REASON),
        ]
        if self.full:
            steps += [
                Step("create_repo", "Create GitHub repository", self._step_create_repo,
                     not_run=lambda data: EXISTING_REPO_REASON if data.get("existed_empty") else None),
                Step("environment", 'Create "pypi" environment', self._step_environment),
            ]
        steps.append(Step("commit", "Initial commit", self._step_commit, self._commit_done))
        if self.full:
            steps += [
                Step("push", "Push to main", self._step_push, self._push_done),
                Step("gate", "Trusted-publisher check", self._step_gate, self._tag_done, skip=self._gate_skip),
                Step("tag", f"Tag {self.tag}", self._step_tag, self._tag_done, wanted=self._tag_wanted),
            ]
        steps.append(Step("record", "Record in registry", self._step_record, self._record_done))
        return steps

    # --- the guide ---------------------------------------------------------------------

    def guide(self, flow: Workflow | None, status: RunStatus, failure: KovacError | None) -> Handover:
        spec, shell = self.spec, self.ctx.config.get("handover_shell")
        data = flow.data if flow else {}
        done: list[Done] = []
        labels = {step.name: step.label for step in flow.steps} if flow else {}
        for name in (flow.done_names() if flow else []):
            done.append(Done(labels[name], self._evidence(name, data.get(name) or {})))
        not_run = [f"{labels[name]} — {reason}" for name, reason in flow.not_run().items()] if flow else []
        files = handover.file_hashes(self.target) if self.target and self.target.is_dir() else []
        sdist = data.get("sdist")
        if sdist is None:
            sdist_line = "sdist build-and-list: not run in this run"
        elif sdist.get("ran"):
            sdist_line = (
                "sdist build-and-list: built outside the stub; no TEMPLATE_GUIDE.md, CLAUDE.md or "
                f"CLAUDE.local.md; contents: {', '.join(sdist.get('members', []))}"
            )
        else:
            sdist_line = f"sdist build-and-list: {NOT_RUN}"
        committed = "commit" in data
        checks = [
            f"Placeholder check: `{PLACEHOLDER_GREP if committed else 'file walk over the rendered files'}` → "
            + (self._placeholder_result() if files else "not run (no stub on disk)"),
            "Template guide: deleted before the first commit; git ls-files shows no template guide"
            if committed else "Template guide: never written to the stub",
            sdist_line,
            "Public-content check: internal-only text check on the template, every rendered file "
            "and the commit message → none found" if files else "Public-content check: template checked → none found",
        ]
        left = self._left_steps(flow, status, failure, shell)
        stops = [
            "A SHA-256 in the Files table does not match the file on disk → stop and report it.",
            f"https://pypi.org/project/{spec.slug}/ shows a project → stop; the name is not free.",
            "A push is rejected → stop; never force-push.",
            "Any `kovac: error:` line → stop and report it with this guide.",
        ]
        commit = (data.get("commit") or {}).get("commit")
        report = (
            f"Send back: the 404 screenshot of https://pypi.org/project/{spec.slug}/, the push output"
            + (f" (commit {commit})" if commit else "")
            + ", and the tag push and publish result. The registry entry for "
            f"{spec.slug} lists the steps still pending until then."
        )
        return Handover(
            command=COMMAND, status=status, display=spec.display_name, slug=spec.slug, version=self.version,
            template_version=self.template.version or "unknown", kovac_version=__version__,
            when=handover.sydney_time(self.ctx.clock()), shell=shell, done=done, not_run=not_run, files=files,
            checks=checks, left=left, stops=stops, report_back=report,
        )

    def _placeholder_result(self) -> str:
        hits = [
            f"{rel}:{n}: {line}" for rel, path in _walk(self.target)
            for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").split("\n"), 1)
            if _PLACEHOLDER_RE.search(line)
        ]
        return "; ".join(hits) if hits else "none"

    def _evidence(self, name: str, data: dict[str, Any]) -> str:
        if name in ("pypi", "github"):
            return data.get("evidence", "checked")
        if name == "generate":
            return f"{len(data.get('files', []))} files written to {data.get('path', self.target)}; SHA-256 of each under Files"
        if name == "sdist":
            if data.get("ran"):
                return f"`python -m build --sdist` → {len(data.get('members', []))} members, none forbidden"
            return NOT_RUN
        if name == "create_repo":
            return f"{data.get('html_url')} → " + ("already existed and was empty" if data.get("existed_empty") else "201 Created")
        if name == "environment":
            return "PUT environments/pypi → 200" if data.get("created") else f"not created: {data.get('reason')}"
        if name == "commit":
            return f"commit {data.get('commit')}; git ls-files lists exactly the {len(data.get('files', []))} rendered files"
        if name == "push":
            return f"git ls-remote origin refs/heads/main → {data.get('remote_head')}"
        if name == "gate":
            # From what happened at the gate, never a fixed text.
            if data.get("reason") in ("--yes", "--no-input"):
                return f"not asked ({data['reason']})"
            if data.get("confirmed"):
                return "trusted publisher confirmed configured"
            return "trusted publisher not confirmed (the answer was no)"
        if name == "tag":
            return f"git ls-remote origin refs/tags/{self.tag} → {data.get('remote')}"
        if name == "record":
            return f"{self.ctx.registry.path} entry {self.spec.slug}, history new at {data.get('at')}"
        return "done"

    def _left_steps(self, flow, status: RunStatus, failure: KovacError | None, shell: str) -> list[LeftStep]:
        spec = self.spec
        q = lambda text: handover.quote(shell, text)  # noqa: E731
        path = q(str(self.target))
        marks = flow.marks() if flow else {}
        steps: list[LeftStep] = []
        if failure is not None:
            steps.append(LeftStep(
                "Fix the error, then resume",
                f"The run stopped with: {failure.message}",
                (flow.resume_command() if flow else f"kovac new {spec.slug}",),
                "the remaining steps marked ✔ or ↷",
                "The resumed run ends without a `kovac: error:` line.",
            ))
            return steps
        if status == RunStatus.DRY_RUN:
            command = (
                f"kovac new {spec.slug} --display {q(spec.display_name)} --tier {spec.tier} "
                f"--origin {spec.origin} --text {spec.public_text} --repo {spec.repo}"
            )
            for step in (flow.steps if flow else []):
                if marks.get(step.name) == Mark.NOT_STARTED:
                    steps.append(LeftStep(
                        f"{step.label} (planned)", "Planned: a run without --dry-run does this step.",
                        (command,), f"  ✔ {step.label}", "The run reaches the next step without an error.",
                    ))
            return steps
        data = flow.data if flow else {}
        if not (data.get("sdist") or {}).get("ran", True):
            steps.append(LeftStep(
                "Build and list the sdist",
                "kovac could not build it here (the build module is not installed); check that no "
                "TEMPLATE_GUIDE.md, CLAUDE.md or CLAUDE.local.md would be published.",
                (handover.temp_dir_command(shell), "python -m pip install build",
                 f"python -m build --sdist --outdir {q(spec.slug + '_sdist')} {path}",
                 f"python -m tarfile -l {q(f'{spec.slug}_sdist/{spec.slug}-{self.version}.tar.gz')}"),
                "a member list with no TEMPLATE_GUIDE.md, CLAUDE.md or CLAUDE.local.md",
                "None of the three names is listed.",
            ))
        github_url = f"https://github.com/{spec.org}/{spec.repo}"
        if marks.get("create_repo") not in (Mark.DONE, Mark.SKIPPED):
            steps.append(LeftStep(
                "Create the GitHub repository",
                f"GitHub first: a public, empty repository {spec.org}/{spec.repo} (no README, licence or .gitignore).",
                (f"# In a browser: https://github.com/new → Owner {spec.org} · Name {spec.repo} · Public · nothing added",),
                f"{github_url} with the empty-repository quick setup page",
                "The repository exists and is empty.",
            ))
        if marks.get("push") not in (Mark.DONE, Mark.SKIPPED):
            commit = (data.get("commit") or {}).get("commit", "the initial commit")
            steps.append(LeftStep(
                "Push the initial commit",
                f"Publishes commit {commit} to main.",
                (f"cd {path}", f"git remote add origin {clone_url(spec.org, spec.repo)}", "git push -u origin main"),
                "`main -> main` and `branch 'main' set up to track 'origin/main'`",
                f"{github_url} shows the six stub files at commit {commit}.",
            ))
        if marks.get("tag") not in (Mark.DONE, Mark.SKIPPED):
            steps.append(LeftStep(
                "Check the name on PyPI",
                f"Open https://pypi.org/project/{spec.slug}/. It must show 404 Not Found. Screenshot it. If it shows a project, stop.",
                (f"# In a browser: https://pypi.org/project/{spec.slug}/",),
                "404 Not Found",
                "The 404 screenshot is saved.",
            ))
            steps.append(LeftStep(
                "Add the pending publisher on PyPI",
                "The tag only publishes if PyPI trusts this repository's workflow.",
                ("# PyPI → Your account → Publishing → Add a pending publisher",
                 f"# Project {spec.slug} · Owner {spec.org} · Repository {spec.repo} · Workflow publish.yml · Environment pypi"),
                f"the pending publisher for {spec.slug} in the Publishing list",
                "The pending publisher is listed.",
            ))
        if not (data.get("environment") or {}).get("created", False):
            steps.append(LeftStep(
                'Create the "pypi" environment',
                "The publish workflow runs in this environment.",
                (f"# GitHub → {spec.org}/{spec.repo} → Settings → Environments → New environment → pypi",),
                "an environment named pypi",
                "The environment exists.",
            ))
        if marks.get("tag") not in (Mark.DONE, Mark.SKIPPED):
            steps.append(LeftStep(
                f"Tag {self.tag} to publish",
                f"Pushing the tag starts the publish workflow for {spec.slug} {self.version}.",
                (f"cd {path}", f"git -c tag.gpgSign=false tag {self.tag}", f"git push origin {self.tag}"),
                f"`* [new tag] {self.tag} -> {self.tag}`, then a green publish run in GitHub Actions",
                f"https://pypi.org/project/{spec.slug}/{self.version}/ exists.",
            ))
        steps.append(LeftStep(
            "Check the release from outside the repository",
            "Downloads what PyPI serves, not the local files.",
            (handover.temp_dir_command(shell),
             f"python -m pip download {spec.slug}=={self.version} --no-deps -d {spec.slug}_check"),
            f"`Successfully downloaded {spec.slug}`",
            "The download worked.",
        ))
        return steps

    # --- the final checklist -----------------------------------------------------------

    def final_lines(self, flow: Workflow, status: RunStatus) -> list[str]:
        spec = self.spec
        github_url = f"https://github.com/{spec.org}/{spec.repo}"
        registry_line = f"  Registry: {self.ctx.registry.path} updated"
        rules_line = f"  Rules:    brand_rules v{self.rules.rules_version}"
        if status == RunStatus.DRY_RUN:
            return [f"kovac — dry run for {spec.display_name}: nothing was written except the handover guide."]
        pending = pending_words(self.pending(flow))
        if status == RunStatus.PREPARED:
            commit = (flow.data.get("commit") or {}).get("commit", "")
            return [
                f"kovac — scaffold PREPARED: {spec.display_name} (pending: {pending})",
                f"  Local:    {self.target}",
                f"  Commit:   {commit}",
                f"  GitHub:   not created in a prepare run ({github_url})",
                f"  PyPI:     {spec.slug} (not published; the handover guide lists the steps)",
                rules_line,
                registry_line,
            ]
        trusted = [
            "  Trusted publisher: confirm configured on PyPI → Publishing:",
            f"            Owner {spec.org} · Repository {spec.repo} · Workflow publish.yml · Environment pypi",
        ]
        if status == RunStatus.COMPLETE:
            first = f"kovac — scaffold complete: {spec.display_name}"
            pypi = f"  PyPI:     {spec.slug} (available — tag {self.tag} pushed; publish runs via GitHub Actions)"
        else:
            first = f"kovac — scaffold PARTIAL: {spec.display_name} (pending: {pending})"
            pypi = f"  PyPI:     {spec.slug} (available — push stub to publish: tag not yet pushed)"
        return [first, pypi, f"  GitHub:   {github_url}", f"  Local:    {self.target}", *trusted, rules_line, registry_line]

    # --- running -----------------------------------------------------------------------

    def run(self) -> NewOutcome:
        if self.opts.resume:
            journal = RunJournal.resume(self.ctx.config.home, self.opts.slug, COMMAND)
            inputs = journal.inputs
            self.spec = spec_from_inputs(inputs["spec"])
            self.full = bool(inputs.get("full"))
            self.opts.no_tag = bool(inputs.get("no_tag")) or self.opts.no_tag
            if self.opts.force and not inputs.get("force"):
                # --force given now is kept, and saved for any later resume.
                inputs["force"] = True
                journal.save()
            self.opts.force = bool(inputs.get("force"))
            self.target = Path(inputs["target"])
            handover.check_outside(self.opts.handover_dir, self.target)
            self.pypi_status = None
            self.github_status = None
        else:
            journal = None
            self.collect()
            for line in self.summary_lines():
                self.ctx.reporter.info(line)
            if not self.opts.dry_run and not self._confirm(PROMPT_PROCEED):
                raise error("aborted")
            if self.full and not self.opts.dry_run:
                self.ctx.reporter.warning(W7_TEXT)
                if not self._confirm(PROMPT_W7):
                    raise error("aborted")
        if self.opts.dry_run:
            return self._dry_run()
        if journal is None:
            journal = RunJournal.start(
                self.ctx.config.home, self.spec.slug, COMMAND,
                {"spec": spec_to_inputs(self.spec), "full": self.full, "no_tag": self.opts.no_tag,
                 "force": self.opts.force, "target": str(self.target)},
                self.ctx.now(),
            )
        self.flow = Workflow(
            COMMAND, self.spec.slug, self.steps(), self.ctx, journal, force_to_resume=FORCE_TO_RESUME,
        )
        try:
            self.flow.run()
        except KovacError as exc:
            return self._finish(RunStatus.FAILED, int(exc.exit_code), exc)
        except KeyboardInterrupt:
            return self._finish(RunStatus.FAILED, int(ExitCode.ABORTED), error("aborted"))
        if not self.full:
            status = RunStatus.PREPARED
        elif self.flow.marks().get("tag") in (Mark.DONE, Mark.SKIPPED) and not self.pending(self.flow):
            status = RunStatus.COMPLETE
        else:
            status = RunStatus.PARTIAL
        keep_journal = status == RunStatus.PARTIAL and self.flow.marks().get("tag") not in (Mark.DONE, Mark.SKIPPED)
        if not keep_journal:
            self.flow.finish()
        outcome = self._finish(status, int(ExitCode.OK), None)
        if keep_journal:
            outcome.lines[:0] = [
                "Tag not pushed. When the trusted publisher is configured, run:",
                f"  kovac new {self.spec.slug} --resume",
            ]
        return outcome

    def _dry_run(self) -> NewOutcome:
        self.flow = Workflow(COMMAND, self.spec.slug, self.steps(), self.ctx, None)
        for step, record in zip(self.flow.steps, self.flow.records):
            if step.name in ("pypi", "github"):
                reason = step.skip(self.flow) if step.skip is not None else None
                if reason:
                    record.mark, record.reason = Mark.SKIPPED, reason
                    self.ctx.reporter.step(record.mark, step_line(record.mark, step.label, reason))
                    continue
                try:
                    self.flow.data[step.name] = step.run(self.flow)
                except KovacError as exc:
                    record.mark = Mark.FAILED
                    return self._finish(RunStatus.FAILED, int(exc.exit_code), exc, write_progress=False)
                reason = step.not_run(self.flow.data[step.name] or {}) if step.not_run is not None else None
                record.mark, record.reason = (Mark.SKIPPED, reason) if reason else (Mark.DONE, None)
                self.ctx.reporter.step(record.mark, step_line(record.mark, step.label, reason))
        self.ctx.reporter.info("Planned steps:")
        for step, record in zip(self.flow.steps, self.flow.records):
            if record.mark == Mark.NOT_STARTED:
                self.ctx.reporter.info(f"  · {step.label} (planned)")
        return self._finish(RunStatus.DRY_RUN, int(ExitCode.OK), None)

    def _finish(self, status: RunStatus, code: int, failure: KovacError | None, write_progress: bool = True) -> NewOutcome:
        outcome = NewOutcome(status, code, error=failure)
        if failure is not None and self.flow is not None and write_progress:
            outcome.progress = self.flow.progress_lines()
        else:
            outcome.lines = self.final_lines(self.flow, status) if failure is None else []
        guide = self.guide(self.flow, status, failure)
        text = handover.scrub(handover.render(guide), _secrets(self.ctx.env), self.ctx.markers)
        path = handover.guide_path(self.opts.handover_dir, self.spec.slug, COMMAND, guide.when)
        reason = handover.write(path, text)
        outcome.guide_text = text
        if reason is None:
            outcome.guide_path = path
        else:
            outcome.guide_unwritten = reason
        return outcome


def _walk(root: Path) -> list[tuple[str, Path]]:
    rows = []
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if rel.parts and rel.parts[0] == ".git":
            continue
        if path.is_file():
            rows.append((rel.as_posix(), path))
    return sorted(rows)


def _secrets(env) -> list[str]:
    return [env.get("GITHUB_TOKEN", "")]
