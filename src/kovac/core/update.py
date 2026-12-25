# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""``kovac update``: change a kovac stub's display name, public text or version.

Safeguards, in order: a released tool is refused, then a stub at 0.1.0 or
above (or whose registry and pyproject versions differ), before anything is
read or written. Every file change gets the next 0.0.N version; the old
files are copied to a snapshot first; the change is a new commit and a new
tag, never an amended commit or a moved tag. A run prepares locally by
default; with --full it pushes the commit, and pushes the tag only when the
person types it. Every finished run writes a report and a handover guide.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from kovac import __version__
from kovac.core import handover, report, validate
from kovac.core.errors import ExitCode, KovacError, error
from kovac.core.handover import Done, Handover, LeftStep, LocalTime
from kovac.core.models import HistoryEntry, PublicText, RunStatus, StubRecord
from kovac.core.new import TRAILER, _secrets
from kovac.core.runstate import RunJournal
from kovac.core.stubfile import LineChange, StubFiles, StubValues
from kovac.core.workflow import Context, Mark, Step, Workflow

COMMAND = "update"
SUBJECT = "chore: update stub — {display}"
#: The sync result kept in the run journal when the stub has no origin remote.
NO_REMOTE = "no remote, local only"
#: Shown beside "Sync with origin" when there is nothing to sync with.
SYNC_SKIPPED = "skipped: this stub has no origin remote yet"

PROMPT_U2 = (
    "What do you want to change? (comma-separated, e.g. 1,3)\n"
    "  1) public text (reserved → walled)\n  2) display name\n  3) version\nChoose: "
)
U2_ERROR = "Enter one or more of 1, 2, 3 separated by commas."
PROMPT_U3 = "Change {display} to walled? A concept now exists behind this name. [y/N]: "
U3_REFUSED = "{display} is {public_text}; kovac can only move a reserved stub to walled."
PROMPT_U4 = "New display name [{current}]: "
PROMPT_U5 = "Version: {current} → {next} (a stub steps within 0.0.x). Press Enter to accept, or type 0.0.N: "
PROMPT_C2_PREPARE = "Commit these changes? [y/N]: "
PROMPT_C2_FULL = "Commit and push these changes? [y/N]: "
PROMPT_S4 = (
    "Pushing tag v{version} publishes {slug} {version} to PyPI. PyPI never takes a version twice: "
    "check that {slug} {version} is not already on PyPI. Type the tag to publish it, or press Enter to stop: "
)


@dataclass
class UpdateOptions:
    slug: str
    display: str | None = None
    text: str | None = None
    bump: str | None = None
    set_version: str | None = None
    path: Path | None = None
    org: str | None = None
    workspace: Path = Path(".")
    folder_source: str = ""
    """Which setting chose ``workspace``, in words for the summary."""
    handover_dir: Path = Path(".")
    yes: bool = False
    no_input: bool = False
    no_tag: bool = False
    resume: bool = False
    dry_run: bool = False
    full: bool = False

    @property
    def flags_mode(self) -> bool:
        return any(v is not None for v in (self.display, self.text, self.bump, self.set_version))


@dataclass
class UpdateDeps:
    trailer_model: str
    clone_url: Any = None
    """Optional ``(org, repo) -> url`` to clone from; default github.com over HTTPS."""


@dataclass
class UpdateOutcome:
    status: RunStatus | None
    exit_code: int
    lines: list[str] = field(default_factory=list)
    error: KovacError | None = None
    progress: list[str] = field(default_factory=list)
    guide_path: Path | None = None
    guide_text: str = ""
    guide_unwritten: str | None = None
    report_path: Path | None = None


#: Changed fields in the words shown on screen; the registry history keeps the names.
CHANGED_WORDS = {"public_text": "public text", "display_name": "display name", "version": "version"}


def _stub_state(reason: str) -> KovacError:
    return error("stub_state", reason=reason)


def released_error(record: StubRecord) -> KovacError:
    """The refusal for a released stub, shared with ``kovac done``."""
    return _stub_state(
        f"{record.display_name} is released. Its versions and text come from its own release, not from kovac."
    )


def _change_to_dict(change: LineChange) -> dict[str, Any]:
    return {"file": change.file, "line": change.line, "old_raw": change.old_raw.hex(), "old": change.old, "new": change.new}


def _change_from_dict(data: dict[str, Any]) -> LineChange:
    return LineChange(data["file"], int(data["line"]), bytes.fromhex(data["old_raw"]), data["old"], data["new"])


class UpdateRun:
    def __init__(self, opts: UpdateOptions, ctx: Context, deps: UpdateDeps) -> None:
        self.opts, self.ctx, self.deps = opts, ctx, deps
        self.rules = ctx.rules
        self.record: StubRecord | None = None
        self.stub: Path | None = None
        self.sync_result = ""
        self.parent = ""
        self.old: StubValues | None = None
        self.new: StubValues | None = None
        self.new_mode = ""
        self.changed: list[str] = []
        self.changes: list[LineChange] = []
        self.files: StubFiles | None = None
        self.flow: Workflow | None = None
        self.full = opts.full
        self.tag_pushed_at: LocalTime | None = None
        #: Where the stub's folder came from, in words, when the stubs folder chose it.
        self.stub_source = ""

    # --- refusals, before anything is read from or written to the stub -----------------

    @property
    def refuses_from(self) -> tuple[int, int, int]:
        limit = validate.parse_version(self.rules.update_refuses_from or "")
        return limit or validate.STUB_CEILING

    def _s7(self, version: str | None) -> None:
        parts = validate.parse_version(version or "")
        if parts is None or parts >= self.refuses_from:
            raise _stub_state(
                f"{self.opts.slug} is at {version or 'an unknown version'}. A stub at 0.1.0 or above "
                "needs a decision by whoever keeps your brand rules first; kovac will not choose its next version."
            )

    def refuse_early(self) -> StubRecord:
        record = self.ctx.registry.get(self.opts.slug)
        if record is None:
            raise error("not_registered", slug=self.opts.slug)
        if record.public_text == PublicText.RELEASED:
            raise released_error(record)
        self._s7(record.version)
        self.record = record
        return record

    def locate(self) -> Path:
        record, opts = self.record, self.opts
        org = opts.org or record.github_org or ""
        repo = record.repo or opts.slug
        if opts.path is not None:
            if (opts.path / ".git").exists():
                return opts.path
            raise error("stub_not_found", slug=opts.slug, org=org, repo=repo)
        if record.local_path and (Path(record.local_path) / ".git").exists():
            return Path(record.local_path)
        dest = opts.workspace / repo
        self.stub_source = opts.folder_source
        if (dest / ".git").exists():
            return dest
        url = self.deps.clone_url(org, repo) if self.deps.clone_url else f"https://github.com/{org}/{repo}.git"
        try:
            self.ctx.git.clone(url, dest)
        except KovacError as exc:
            raise error("stub_not_found", slug=opts.slug, org=org, repo=repo) from exc
        return dest

    def check_stub(self) -> None:
        """S-7 on the files, then the clean tree and sync. Nothing is written."""
        self.files = StubFiles(self.stub, self.record.import_name)
        on_disk = self.files.pyproject_version()
        self._s7(on_disk)
        if on_disk != self.record.version:
            raise _stub_state(
                f"{self.opts.slug} is at {self.record.version} in the registry and {on_disk} in "
                "pyproject.toml. A stub at 0.1.0 or above needs a decision by whoever keeps your brand rules first; kovac will not "
                "choose its next version."
            )
        handover.check_outside(self.opts.handover_dir, self.stub)
        git = self.ctx.git
        git.require_clean(self.stub)
        self.sync_result = git.sync_main(self.stub) if git.remote_url(self.stub) else NO_REMOTE
        self.parent = git.head(self.stub) or ""

    # --- asking ------------------------------------------------------------------------

    def _values(self, display: str, mode: str, version: str) -> StubValues:
        tier = self.record.tier
        return StubValues(display, self.rules.public_line(tier, mode, display), self.rules.header(tier, mode, display), version)

    def _ask(self, prompt: str, check) -> str:
        while True:
            result = check(self.ctx.prompter.ask(prompt))
            if result.ok:
                return result.value
            self.ctx.reporter.info(f"  ✘ {result.error}")

    def _field(self, value: str | None, prompt: str, check, name: str) -> str:
        result = check(value)
        if result.ok:
            return result.value
        if self.opts.no_input:
            validate.require(result, name)
        self.ctx.reporter.info(f"  ✘ {result.error}")
        return self._ask(prompt, check)

    def _confirm(self, prompt: str) -> bool:
        if self.opts.yes:
            return True
        if self.opts.no_input:
            raise error("aborted")
        return self.ctx.prompter.confirm(prompt)

    def collect(self) -> bool:
        """Ask for or take the changes. Returns False when nothing would change."""
        record, opts = self.record, self.opts
        current_display, current_mode, current = record.display_name, record.public_text, record.version
        for line in (
            f"Current values for {record.slug}:",
            f"  Display name : {current_display}",
            f"  Public text  : {current_mode}",
            f"  Released text: {record.released_text or '(none)'}",
            f"  Version      : {current}",
        ):
            self.ctx.reporter.info(line)
        display, mode, version_asked = current_display, current_mode, False
        next_version = validate.next_stub_version(current, record.slug, self.refuses_from)
        check_version = lambda raw: validate.version(raw or next_version, current, record.slug, self.refuses_from)  # noqa: E731
        if opts.flags_mode:
            if opts.text is not None and opts.text != current_mode:
                if not (current_mode == PublicText.RESERVED and opts.text == PublicText.WALLED):
                    raise error(
                        "rule_refused",
                        reason=(
                            f"{current_display} is {current_mode}; kovac cannot change it to {opts.text}. "
                            "That change needs a brand-rules decision first."
                        ),
                    )
                mode = PublicText.WALLED
            if opts.display is not None:
                display = self._field(
                    opts.display, PROMPT_U4.format(current=current_display),
                    lambda raw: validate.display(raw or current_display), "Display name",
                )
            version_asked = opts.bump is not None or opts.set_version is not None
            file_change = display != current_display or mode != current_mode
            if not (version_asked or file_change):
                return False
            if opts.set_version is not None:
                version = self._field(opts.set_version, PROMPT_U5.format(current=current, next=next_version), check_version, "Version")
            else:
                version = next_version
        else:
            if opts.no_input:
                raise error("missing_field", field="A change", flag="--display, --text, --bump-version or --set-version")
            while True:
                raw = self.ctx.prompter.ask(PROMPT_U2)
                parts = [part.strip() for part in raw.split(",") if part.strip()]
                if not parts or any(part not in ("1", "2", "3") for part in parts):
                    self.ctx.reporter.info(f"  ✘ {U2_ERROR}")
                    continue
                if "1" in parts and current_mode != PublicText.RESERVED:
                    self.ctx.reporter.info(U3_REFUSED.format(display=current_display, public_text=current_mode))
                    continue
                break
            if "1" in parts and self._confirm(PROMPT_U3.format(display=current_display)):
                mode = PublicText.WALLED
            if "2" in parts:
                display = self._ask(PROMPT_U4.format(current=current_display), lambda raw: validate.display(raw or current_display))
            version_asked = "3" in parts
            file_change = display != current_display or mode != current_mode
            if not (version_asked or file_change):
                return False
            version = self._ask(PROMPT_U5.format(current=current, next=next_version), check_version)
        self.old = self._values(current_display, current_mode, current)
        self.new = self._values(display, str(mode), version)
        self.new_mode = str(mode)
        self.changed = [
            name for name, differs in (
                ("public_text", mode != current_mode), ("display_name", display != current_display), ("version", True),
            ) if differs
        ]
        self.changes = self.files.plan(self.old, self.new)
        return True

    def diff_lines(self) -> list[str]:
        lines = []
        for name in self.files.names:
            mine = [change for change in self.changes if change.file == name]
            if not mine:
                continue
            lines += [f"--- a/{name}", f"+++ b/{name}"]
            for change in mine:
                lines += [f"@@ line {change.line} @@", f"-{change.old}", f"+{change.new}"]
        return lines

    # --- steps -------------------------------------------------------------------------

    @property
    def tag(self) -> str:
        return f"v{self.new.version}"

    def _subject(self) -> str:
        return SUBJECT.format(display=self.new.display)

    def _apply_done(self, flow: Workflow) -> bool:
        try:
            current = StubFiles(self.stub, self.record.import_name)
            current.plan(self.new, self.new)
        except KovacError:
            return False
        return current.pyproject_version() == self.new.version and self.new.version != self.old.version

    def _step_apply(self, flow: Workflow) -> dict[str, Any]:
        contents = self.files.apply(self.changes)
        self.files.check(contents, self.new)
        changed = self.files.changed_files(contents)
        when = handover.sydney_time(self.ctx.clock())
        folder = self.opts.handover_dir / f"{self.record.slug}.snapshot.{when.stamp}"
        handover.check_outside(folder, self.stub)
        if folder.exists():
            raise error("snapshot_exists", path=folder)
        sums = []
        for name in changed:
            target = folder.joinpath(*name.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.files.original[name])
            sums.append(f"{hashlib.sha256(self.files.original[name]).hexdigest()}  {name}")
        (folder / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8", newline="\n")
        self.files.write(contents)
        files = [
            (name, hashlib.sha256(self.files.original[name]).hexdigest(), hashlib.sha256(contents[name]).hexdigest())
            for name in changed
        ]
        return {"snapshot": str(folder), "files": files, "changes": [_change_to_dict(c) for c in self.changes]}

    def _commit_done(self, flow: Workflow) -> bool:
        git = self.ctx.git
        return git.head(self.stub) != self.parent and git.head_subject(self.stub) == self._subject()

    def _step_commit(self, flow: Workflow) -> dict[str, Any]:
        message = f"{self._subject()}\n\n{TRAILER.format(model=self.deps.trailer_model)}\n"
        if self.ctx.markers.hit(message):
            raise error("trailer_invalid", reason="the commit message would contain internal-only text", config_path="the kovac config")
        names = [row[0] for row in (flow.data.get("apply") or {}).get("files", [])] or list(self.files.names)
        self.ctx.git.add_paths(self.stub, names)
        return {"commit": self.ctx.git.commit(self.stub, message)}

    def _push_done(self, flow: Workflow) -> bool:
        git = self.ctx.git
        if git.remote_url(self.stub) is None:
            return False
        return git.ls_remote("origin", "refs/heads/main", self.stub) == git.head(self.stub)

    def _step_push(self, flow: Workflow) -> dict[str, Any]:
        git = self.ctx.git
        if git.remote_url(self.stub) is None:
            raise error("git_failed", subcommand="push", stderr_last_line="this stub has no origin remote",
                        step_hint="Add the GitHub repository as origin, then re-run with --resume.")
        git.push(self.stub, "main")
        return {"remote_head": git.ls_remote("origin", "refs/heads/main", self.stub)}

    def _tag_done(self, flow: Workflow) -> bool:
        git, head = self.ctx.git, self.ctx.git.head(self.stub)
        if self.full:
            return git.remote_url(self.stub) is not None and git.ls_remote("origin", f"refs/tags/{self.tag}", self.stub) == head
        return git.tag_target(self.stub, self.tag) == head

    def _step_tag(self, flow: Workflow) -> dict[str, Any]:
        git = self.ctx.git
        git.create_tag(self.stub, self.tag)
        if not self.full:
            return {"pushed": False}
        prompt = PROMPT_S4.format(version=self.new.version, slug=self.record.slug)
        if self.opts.no_input:
            return {"pushed": False, "reason": "--no-input"}
        typed = self.ctx.prompter.ask(prompt)
        if typed != self.tag:
            return {"pushed": False, "reason": "the tag was not typed"}
        git.push(self.stub, f"refs/tags/{self.tag}")
        self.tag_pushed_at = handover.sydney_time(self.ctx.clock())
        return {"pushed": True, "remote": git.ls_remote("origin", f"refs/tags/{self.tag}", self.stub),
                "typed_at": self.ctx.now()}

    def tag_pushed(self, flow: Workflow) -> bool:
        if (flow.data.get("tag") or {}).get("pushed"):
            return True
        return self.full and flow.marks().get("tag") == Mark.SKIPPED

    def pending(self, flow: Workflow) -> list[str]:
        """The registry's pending steps after this run: what was pending before (for
        example the remote steps of a prepared "new"), less what this run did. An sdist
        check confirmed by hand was for the earlier version, so a new version puts that
        step back, after any PyPI-name step; ``confirmed_by_hand`` itself is only read."""
        items = list(self.record.pending)
        if self.full:
            items = [item for item in items if item not in ("github_repo", "push")]
            if self.tag_pushed(flow):
                items = [item for item in items if item not in ("trusted_publisher", "tag")]
            elif "tag" not in items:
                items.append("tag")
        else:
            items += [item for item in ("push", "tag") if item not in items]
        confirmed = {entry["step"] for entry in self.record.confirmed_by_hand or []}
        if self.new.version != self.record.version and "sdist_check" in confirmed and "sdist_check" not in items:
            after_name = [index + 1 for index, item in enumerate(items) if item in handover.PYPI_NAME_KEYS]
            items.insert(max(after_name, default=0), "sdist_check")
        return items

    def _record_done(self, flow: Workflow) -> bool:
        record = self.ctx.registry.get(self.record.slug)
        head = self.ctx.git.head(self.stub)
        return (
            record is not None and record.version == self.new.version and bool(record.history)
            and record.history[-1].commit == head and (record.last_tag == self.tag) == self.tag_pushed(flow)
        )

    def _step_record(self, flow: Workflow) -> dict[str, Any]:
        now = self.ctx.now()
        current = self.ctx.registry.get(self.record.slug) or self.record
        commit = (flow.data.get("commit") or {}).get("commit") or self.ctx.git.head(self.stub)
        pushed = self.tag_pushed(flow)
        history = [h for h in current.history if not (h.action == "update" and h.commit == commit)]
        history.append(HistoryEntry("update", now, self.new.version, list(self.changed), commit,
                                    self.tag if pushed else None, __version__))
        updated = StubRecord(**{**asdict(current), "history": []})
        updated.display_name = self.new.display
        updated.public_text = self.new_mode
        updated.version = self.new.version
        updated.rules_version = self.rules.rules_version
        updated.local_path = str(self.stub)
        updated.updated_at = now
        updated.last_tag = self.tag if pushed else current.last_tag
        updated.pending = self.pending(flow)
        updated.history = history
        self.ctx.registry.upsert(updated)
        return {"at": now}

    def steps(self) -> list[Step]:
        steps = [
            Step("locate", "Locate stub", lambda flow: {"path": str(self.stub)}),
            Step("sync", "Sync with origin", lambda flow: {"result": self.sync_result, "head": self.parent},
                 skip=lambda flow: SYNC_SKIPPED if self.sync_result == NO_REMOTE else None),
            Step("read", "Read current values", lambda flow: {"version": self.old.version}),
            Step("apply", "Apply changes", self._step_apply, self._apply_done),
            Step("commit", "Commit", self._step_commit, self._commit_done),
        ]
        if self.full:
            steps.append(Step("push", "Push to main", self._step_push, self._push_done))
        steps.append(Step("tag", f"Tag {self.tag}", self._step_tag, self._tag_done, wanted=lambda flow: not self.opts.no_tag))
        steps.append(Step("record", "Record in registry", self._step_record, self._record_done))
        return steps

    # --- running -----------------------------------------------------------------------

    def _inputs(self) -> dict[str, Any]:
        return {
            "path": str(self.stub), "old": asdict(self.old), "new": asdict(self.new), "new_mode": self.new_mode,
            "changed": self.changed, "parent": self.parent, "sync": self.sync_result, "full": self.full,
            "no_tag": self.opts.no_tag, "changes": [_change_to_dict(c) for c in self.changes],
            "folder_source": self.stub_source,
        }

    def _load(self, inputs: dict[str, Any]) -> None:
        try:
            self.stub = Path(inputs["path"])
            self.old = StubValues(**inputs["old"])
            self.new = StubValues(**inputs["new"])
            self.new_mode = str(inputs["new_mode"])
            self.changed = list(inputs["changed"])
            self.parent = str(inputs["parent"])
            self.sync_result = str(inputs["sync"])
            self.full = bool(inputs["full"])
            self.opts.no_tag = bool(inputs["no_tag"])
            self.changes = [_change_from_dict(c) for c in inputs["changes"]]
            self.stub_source = str(inputs.get("folder_source") or "")
        except (KeyError, TypeError, ValueError) as exc:
            raise error("journal_corrupt", path="the run journal", reason=f"its inputs cannot be read ({exc})") from exc
        handover.check_outside(self.opts.handover_dir, self.stub)
        self.files = StubFiles(self.stub, self.record.import_name)

    def _require_person(self) -> None:
        """A full run stops here unless input is a real terminal (exit 130)."""
        if self.full and not self.ctx.prompter.at_terminal():
            raise error("public_no_terminal")

    def run(self) -> UpdateOutcome:
        self.refuse_early()
        if self.opts.resume:
            journal = RunJournal.resume(self.ctx.config.home, self.opts.slug, COMMAND)
            self._load(journal.inputs)
            # A resumed update does its steps for real, even with --dry-run.
            self._require_person()
        else:
            if not self.opts.dry_run:
                self._require_person()
            if RunJournal.exists(self.ctx.config.home, self.opts.slug, COMMAND):
                raise error("journal_exists", command=COMMAND, slug=self.opts.slug,
                            journal_path=self.ctx.config.home / "runs" / f"{self.opts.slug}.{COMMAND}.json")
            self.stub = self.locate()
            self.check_stub()
            if not self.collect():
                return UpdateOutcome(None, int(ExitCode.OK), [f"No changes requested for {self.record.slug}."])
            for line in self.diff_lines():
                self.ctx.reporter.info(line)
            if self.opts.dry_run:
                return UpdateOutcome(None, int(ExitCode.OK), ["Dry run: nothing was written."])
            if not self._confirm(PROMPT_C2_FULL if self.full else PROMPT_C2_PREPARE):
                raise error("aborted")
            journal = RunJournal.start(self.ctx.config.home, self.opts.slug, COMMAND, self._inputs(), self.ctx.now())
        self.flow = Workflow(COMMAND, self.opts.slug, self.steps(), self.ctx, journal)
        try:
            self.flow.run()
        except KovacError as exc:
            return self._finish(RunStatus.FAILED, int(exc.exit_code), exc)
        except KeyboardInterrupt:
            return self._finish(RunStatus.FAILED, int(ExitCode.ABORTED), error("aborted"))
        if not self.full:
            status = RunStatus.PREPARED
        elif self.tag_pushed(self.flow):
            status = RunStatus.COMPLETE
        else:
            status = RunStatus.PARTIAL
        keep = status == RunStatus.PARTIAL and not self.opts.no_tag
        if not keep:
            self.flow.finish()
        return self._finish(status, int(ExitCode.OK), None)

    # --- what the person gets ----------------------------------------------------------

    def _report(self, status: RunStatus) -> Path | None:
        data = self.flow.data
        apply = data.get("apply") or {}
        rules, record = self.rules, self.record
        own = set()
        for mode in ("walled", "reserved"):
            for display in {self.old.display, self.new.display}:
                for version in {self.old.version, self.new.version}:
                    values = self._values(display, mode, version)
                    own |= {f"# {display}", values.public_line, f'description = "{values.public_line}"',
                            f'version = "{version}"', f"# {display} — {values.header}"}
        commit = (data.get("commit") or {}).get("commit") or self.ctx.git.head(self.stub)
        made = self.flow.marks().get("tag") in (Mark.DONE, Mark.SKIPPED)
        pushed_at = self.tag_pushed_at
        when = handover.sydney_time(self.ctx.clock())
        text = report.render(report.UpdateReport(
            display=self.new.display, slug=record.slug, when=when, kovac_version=__version__, status=status,
            tier=record.tier, owner=record.owner, origin=record.origin, rules_version=rules.rules_version,
            old_version=self.old.version, new_version=self.new.version, commit=commit, parent=self.parent,
            tag_made=made, tag_pushed_at=pushed_at, snapshot=apply.get("snapshot", "(not recorded)"),
            files=[tuple(row) for row in apply.get("files", [])],
            changes=[_change_from_dict(c) for c in apply.get("changes", [])] or self.changes,
            own_renderings=frozenset(own),
        ))
        text = handover.scrub(text, _secrets(self.ctx.env), self.ctx.markers)
        path = handover.guide_path(self.opts.handover_dir, record.slug, "update-report", when)
        reason = handover.write(path, text)
        if reason is not None:
            self.ctx.reporter.warning(f"Could not write the update report ({reason}).")
            return None
        return path

    def _guide(self, status: RunStatus, failure: KovacError | None, report_path: Path | None) -> Handover:
        flow, data, spec_slug = self.flow, self.flow.data, self.record.slug
        shell = self.ctx.config.get("handover_shell")
        q = lambda text: handover.quote(shell, text)  # noqa: E731
        labels = {step.name: step.label for step in flow.steps}
        done = [Done(labels[name], self._evidence(name, data.get(name) or {})) for name in flow.done_names()]
        not_run = [f"{labels[name]} — {reason}" for name, reason in flow.not_run().items()]
        untracked = self.ctx.git.untracked_files(self.stub) if (self.stub / ".git").exists() else []
        snapshot = (data.get("apply") or {}).get("snapshot")
        checks = [
            "Layout check: the display, public line, description, version and header lines were each found exactly once",
            f"Snapshot: {snapshot} with SHA256SUMS.txt — local only; never attach it to a chat or relay"
            if snapshot else "Snapshot: not written in this run",
            "Public-content check: internal-only text check on the commit message → none found",
            (f"Untracked files in the stub folder: {', '.join(untracked)} — not committed by kovac; they will not reach GitHub."
             if untracked else "Untracked files in the stub folder: none"),
        ]
        left: list[LeftStep] = []
        path = q(str(self.stub))
        if failure is not None:
            left.append(LeftStep("Fix the error, then resume", f"The run stopped with: {failure.message}",
                                 (flow.resume_command(),), "the remaining steps marked ✔ or ↷",
                                 "The resumed run ends without a `kovac: error:` line."))
        else:
            org, repo = self.record.github_org, self.record.repo
            no_origin = self.ctx.git.remote_url(self.stub) is None
            left += handover.steps_for(self.pending(flow), shell=shell, slug=spec_slug, version=self.new.version,
                                       stub=self.stub)
            if no_origin:
                left.append(LeftStep(
                    "Create the GitHub repository",
                    f"This stub was never pushed: a public, empty repository {org}/{repo} is needed first "
                    "(no README, licence or .gitignore).",
                    (f"# In a browser: https://github.com/new → Owner {org} · Name {repo} · Public · nothing added",),
                    f"https://github.com/{org}/{repo} with the empty-repository quick setup page",
                    "The repository exists and is empty."))
            if flow.marks().get("push") not in (Mark.DONE, Mark.SKIPPED):
                commands = (f"cd {path}", "git push origin main")
                if no_origin:
                    commands = (f"cd {path}", f"git remote add origin https://github.com/{org}/{repo}.git",
                                "git push -u origin main")
                left.append(LeftStep("Push the commits", "Publishes the stub's commits, this update included, to main.",
                                     commands, "`main -> main`", "GitHub shows the update commit on main."))
            if not self.tag_pushed(flow):
                left.append(LeftStep(
                    "Check the new version is free on PyPI",
                    f"Open https://pypi.org/project/{spec_slug}/{self.new.version}/. It must show 404 Not Found. If it shows a release, stop.",
                    (f"# In a browser: https://pypi.org/project/{spec_slug}/{self.new.version}/",),
                    "404 Not Found", "The 404 is seen."))
                if "trusted_publisher" in self.record.pending:
                    left.append(LeftStep(
                        "Add the pending publisher on PyPI",
                        "The tag only publishes if PyPI trusts this repository's workflow.",
                        ("# PyPI → Your account → Publishing → Add a pending publisher",
                         f"# Project {spec_slug} · Owner {org} · Repository {repo} · Workflow publish.yml · Environment pypi"),
                        f"the pending publisher for {spec_slug} in the Publishing list", "The pending publisher is listed."))
                if "pypi_environment" in self.record.pending:
                    left.append(LeftStep(
                        'Create the "pypi" environment', "The publish workflow runs in this environment.",
                        (f"# GitHub → {org}/{repo} → Settings → Environments → New environment → pypi",),
                        "an environment named pypi", "The environment exists."))
                commands = (f"cd {path}", f"git push origin {self.tag}")
                if self.opts.no_tag:
                    commands = (f"cd {path}", f"git -c tag.gpgSign=false tag {self.tag}", f"git push origin {self.tag}")
                left.append(LeftStep(f"Push tag {self.tag} to publish",
                                     f"Pushing the tag publishes {spec_slug} {self.new.version} to PyPI.",
                                     commands, f"`* [new tag] {self.tag} -> {self.tag}`, then a green publish run",
                                     f"https://pypi.org/project/{spec_slug}/{self.new.version}/ exists."))
            left.append(LeftStep(
                "Check the release from outside the repository", "Downloads what PyPI serves, not the local files.",
                (handover.temp_dir_command(shell),
                 f"python -m pip download {spec_slug}=={self.new.version} --no-deps -d {spec_slug}_check"),
                f"`Successfully downloaded {spec_slug}`", "The download worked."))
        stops = [
            "A SHA-256 in the Files table does not match the file on disk → stop and report it.",
            f"https://pypi.org/project/{spec_slug}/{self.new.version}/ already shows a release → stop; PyPI never takes a version twice.",
            "A push is rejected → stop; never force-push.",
            "Any `kovac: error:` line → stop and report it with this guide.",
        ]
        report_back = (
            f"Send back the update report{f' ({report_path})' if report_path else ''} for review, and the tag push "
            "and publish result. Never send the snapshot folder."
        )
        return Handover(
            command=COMMAND, status=status, display=self.new.display, slug=spec_slug, version=self.new.version,
            template_version=handover.template_shown(self.record), kovac_version=__version__,
            when=handover.sydney_time(self.ctx.clock()), shell=shell, done=done, not_run=not_run,
            files=handover.file_hashes(self.stub), checks=checks, left=left, stops=stops, report_back=report_back,
        )

    def _evidence(self, name: str, data: dict[str, Any]) -> str:
        if name == "locate":
            return f"stub at {data.get('path', self.stub)}"
        if name == "sync":
            return f"git status clean; main {data.get('result', self.sync_result)} at {data.get('head', self.parent)}"
        if name == "read":
            return f"registry and pyproject.toml both at {self.old.version}"
        if name == "apply":
            return f"{len(data.get('files', []))} files changed; snapshot {data.get('snapshot', '(not recorded)')}"
        if name == "commit":
            return f"commit {data.get('commit', self.ctx.git.head(self.stub))} on {self.parent}"
        if name == "push":
            return f"git ls-remote origin refs/heads/main → {data.get('remote_head')}"
        if name == "tag":
            if data.get("pushed"):
                return f"git ls-remote origin refs/tags/{self.tag} → {data.get('remote')}"
            return f"{self.tag} → {self.ctx.git.tag_target(self.stub, self.tag)} (local)"
        if name == "record":
            return f"{self.ctx.registry.path} entry {self.record.slug}, history update at {data.get('at')}"
        return "done"

    def final_lines(self, status: RunStatus) -> list[str]:
        slug, changed = self.record.slug, ", ".join(CHANGED_WORDS.get(name, name) for name in self.changed)
        commit = (self.flow.data.get("commit") or {}).get("commit") or self.ctx.git.head(self.stub)
        if status == RunStatus.COMPLETE:
            first = f"kovac — {slug} updated: {changed}; tagged {self.tag} — publish runs via GitHub Actions"
        elif status == RunStatus.PARTIAL:
            first = f"kovac — {slug} updated: {changed}; tag {self.tag} not pushed"
        else:
            tag = "no tag (--no-tag)" if self.opts.no_tag else f"tag {self.tag} made locally"
            first = f"kovac — {slug} updated locally: {changed}; commit {commit}, {tag}; nothing pushed"
        source = f" ({self.stub_source})" if self.stub_source else ""
        return [first, f"  Version:  {self.old.version} → {self.new.version}", f"  Local:    {self.stub}{source}",
                f"  Registry: {self.ctx.registry.path} updated"]

    def _finish(self, status: RunStatus, code: int, failure: KovacError | None) -> UpdateOutcome:
        outcome = UpdateOutcome(status, code, error=failure)
        report_path = None
        if failure is None:
            report_path = self._report(status)
            outcome.report_path = report_path
            outcome.lines = self.final_lines(status)
            if report_path is not None:
                outcome.lines.append(f"  Report:   {report_path}")
        else:
            outcome.progress = self.flow.progress_lines()
        guide = self._guide(status, failure, report_path)
        text = handover.scrub(handover.render(guide), _secrets(self.ctx.env), self.ctx.markers)
        path = handover.guide_path(self.opts.handover_dir, self.record.slug, COMMAND, guide.when)
        reason = handover.write(path, text)
        outcome.guide_text = text
        if reason is None:
            outcome.guide_path = path
        else:
            outcome.guide_unwritten = reason
        return outcome
