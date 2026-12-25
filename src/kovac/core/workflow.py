# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The step engine shared by ``new`` and ``update``.

A workflow is an ordered list of steps. Each completed step is written to
the run journal with the data later steps need. On ``--resume`` a step is
skipped when its own check of the real state says it is already done (or,
for a step with no such check, when the journal records it). The first
failure stops the run, is recorded in the journal, and leaves a progress
table and the resume command for the person.

The core never prints: everything the person sees goes through the
``Reporter`` and every question through the ``Prompter`` in the ``Context``.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from kovac.core.errors import ExitCode, KovacError
from kovac.core.runstate import RunJournal

# --- what the person sees and answers --------------------------------------------------


class Reporter(Protocol):
    def step(self, mark: str, text: str) -> None:
        """One step line, already formatted after the mark."""

    def info(self, text: str) -> None:
        """A line of normal output."""

    def warning(self, text: str) -> None:
        """A warning (``kovac: warning: …``)."""


class Prompter(Protocol):
    def at_terminal(self) -> bool:
        """True when a person can type the answers: input is a real terminal."""

    def ask(self, prompt: str) -> str:
        """Ask for a line of text. Ctrl+C raises KeyboardInterrupt."""

    def confirm(self, prompt: str) -> bool:
        """A ``[y/N]`` question: only y or yes is yes."""


class Mark(StrEnum):
    DONE = "✔"
    FAILED = "✘"
    SKIPPED = "↷"
    NOT_STARTED = "·"


def step_line(mark: Mark, label: str, reason: str | None = None) -> str:
    """One step line. A step that was not run on purpose shows why, in brackets."""
    if reason:
        return f"  {mark} {label} ({reason})"
    if mark == Mark.SKIPPED:
        return f"  {mark} {label} (already done)"
    if mark == Mark.NOT_STARTED:
        return f"  {mark} {label} (not started)"
    return f"  {mark} {label}"


def utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


def iso_utc(moment: datetime.datetime) -> str:
    """``2026-12-03T10:15:00Z``: the form every stored time uses."""
    return moment.astimezone(datetime.UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass
class Context:
    """Everything a run uses, injected so tests can replace any part."""

    config: Any
    rules: Any
    http: Any
    git: Any
    registry: Any
    markers: Any
    reporter: Reporter
    prompter: Prompter
    env: Mapping[str, str]
    clock: Callable[[], datetime.datetime] = utc_now

    def now(self) -> str:
        return iso_utc(self.clock())


# --- steps and the engine ---------------------------------------------------------------

StepRun = Callable[["Workflow"], "dict[str, Any] | None"]
StepCheck = Callable[["Workflow"], bool]


@dataclass
class Step:
    """One step. ``run`` returns the data to keep; ``is_done`` re-checks real state;
    ``wanted`` (if given) may leave the step not started, for example a tag the
    person chose not to push yet. ``skip`` (if given) returns the reason the step
    is not run this time, in plain words, or None to run it; a step it skips is
    shown with that reason and is never shown or recorded as done. ``not_run``
    (if given) reads the step's own data after it ran (or when found already
    done) and returns the reason it could not do its work, or None; such a step
    keeps its data but is shown with that reason and is never shown as done."""

    name: str
    label: str
    run: StepRun
    is_done: StepCheck | None = None
    wanted: StepCheck | None = None
    skip: Callable[["Workflow"], str | None] | None = None
    not_run: Callable[[dict[str, Any]], str | None] | None = None


@dataclass
class StepRecord:
    name: str
    label: str
    mark: Mark = Mark.NOT_STARTED
    reason: str | None = None


@dataclass
class Workflow:
    command: str
    slug: str
    steps: list[Step]
    ctx: Context
    journal: RunJournal | None
    records: list[StepRecord] = field(default_factory=list)
    data: dict[str, dict[str, Any]] = field(default_factory=dict)
    failure: KovacError | None = None
    #: Error keys whose stop is only got past with --force, so the resume command adds it.
    force_to_resume: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        names = [step.name for step in self.steps]
        if len(set(names)) != len(names):
            raise ValueError("step names must be unique")
        self.records = [StepRecord(step.name, step.label) for step in self.steps]

    def run(self) -> None:
        """Run every step in order. A failure is recorded, then raised again."""
        for step, record in zip(self.steps, self.records):
            if step.wanted is not None and not step.wanted(self):
                continue
            reason = step.skip(self) if step.skip is not None else None
            if reason:
                record.mark, record.reason = Mark.SKIPPED, reason
                self.ctx.reporter.step(record.mark, step_line(record.mark, step.label, reason))
                continue
            if self._already_done(step):
                record.mark, record.reason = Mark.SKIPPED, self._no_work_reason(step)
                self.ctx.reporter.step(record.mark, step_line(record.mark, step.label, record.reason))
                continue
            try:
                result = step.run(self)
            except KovacError as exc:
                self._fail(record, int(exc.exit_code), exc.message)
                self.failure = exc
                raise
            except KeyboardInterrupt:
                self._fail(record, int(ExitCode.ABORTED), "interrupted")
                raise
            self.data[step.name] = dict(result or {})
            if self.journal is not None:
                self.journal.mark_done(step.name, self.ctx.now(), self.data[step.name])
            record.reason = self._no_work_reason(step)
            record.mark = Mark.SKIPPED if record.reason else Mark.DONE
            self.ctx.reporter.step(record.mark, step_line(record.mark, step.label, record.reason))

    def _no_work_reason(self, step: Step) -> str | None:
        if step.not_run is None:
            return None
        return step.not_run(self.data.get(step.name) or {}) or None

    def _already_done(self, step: Step) -> bool:
        recorded = self.journal.done(step.name) if self.journal is not None else None
        if step.is_done is not None:
            if not step.is_done(self):
                return False
        elif recorded is None:
            return False
        self.data[step.name] = dict(recorded or {})
        return True

    def _fail(self, record: StepRecord, code: int, message: str) -> None:
        record.mark = Mark.FAILED
        self.ctx.reporter.step(record.mark, step_line(record.mark, record.label))
        if self.journal is not None:
            self.journal.mark_failed(record.name, self.ctx.now(), code, message)

    def finish(self) -> None:
        """The run is over: the journal is no longer needed."""
        if self.journal is not None:
            self.journal.delete()

    # --- what the person reads after a failure -----------------------------------------

    def progress_lines(self) -> list[str]:
        lines = [f"Progress for {self.slug} ({self.command}):"]
        lines += [step_line(record.mark, record.label, record.reason) for record in self.records]
        lines.append(f"Resume with:  {self.resume_command()}")
        return lines

    def resume_command(self) -> str:
        command = f"kovac {self.command} {self.slug} --resume"
        if self.failure is not None and self.failure.key in self.force_to_resume:
            command += " --force"
        return command

    def marks(self) -> dict[str, Mark]:
        return {record.name: record.mark for record in self.records}

    def done_names(self) -> list[str]:
        """The steps done in this run or found already done: never a step that was not run."""
        return [record.name for record in self.records
                if record.mark in (Mark.DONE, Mark.SKIPPED) and not record.reason]

    def not_run(self) -> dict[str, str]:
        """Each step that was not run on purpose, with the reason shown for it."""
        return {record.name: record.reason for record in self.records if record.reason}
