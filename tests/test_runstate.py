# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The run journal and the step engine: recording, failure, resume and Ctrl+C."""

from __future__ import annotations

import datetime
import json

import pytest
from fakes import RecordingReporter, ScriptedPrompter

from kovac.core.errors import KovacError, error
from kovac.core.runstate import RunJournal, journal_path
from kovac.core.workflow import Context, Mark, Step, Workflow, iso_utc, step_line

AT = "2026-12-03T01:02:03Z"
FIXED = datetime.datetime(2026, 12, 3, 1, 2, 3, tzinfo=datetime.UTC)


def _ctx(reporter=None) -> Context:
    return Context(
        config=None, rules=None, http=None, git=None, registry=None, markers=None,
        reporter=reporter or RecordingReporter(), prompter=ScriptedPrompter(), env={},
        clock=lambda: FIXED,
    )


# --- the journal file ----------------------------------------------------------------

def test_rj_path(tmp_path):
    assert journal_path(tmp_path, "exampletool", "new") == tmp_path / "runs" / "exampletool.new.json"
    assert journal_path(tmp_path, "exampletool", "update") == tmp_path / "runs" / "exampletool.update.json"
    with pytest.raises(ValueError):
        journal_path(tmp_path, "exampletool", "record-text")


def test_rj_start_writes_schema_1(tmp_path):
    journal = RunJournal.start(tmp_path, "exampletool", "new", {"slug": "exampletool"}, AT)
    data = json.loads(journal.path.read_text(encoding="utf-8"))
    assert data == {
        "schema_version": 1, "command": "new", "slug": "exampletool", "started_at": AT,
        "inputs": {"slug": "exampletool"}, "completed": [], "failed": None,
    }
    assert b"\r\n" not in journal.path.read_bytes()


def test_rj_existing_journal_without_resume_exit_13(tmp_path):
    first = RunJournal.start(tmp_path, "exampletool", "new", {}, AT)
    with pytest.raises(KovacError) as info:
        RunJournal.start(tmp_path, "exampletool", "new", {}, AT)
    assert info.value.exit_code == 13 and info.value.key == "journal_exists"
    assert info.value.message == 'An unfinished "new" run for "exampletool" exists.'
    assert info.value.hint == f"Re-run with --resume, or delete {first.path} to start over."


def test_rj_resume_without_journal_exit_13(tmp_path):
    with pytest.raises(KovacError) as info:
        RunJournal.resume(tmp_path, "exampletool", "new")
    assert info.value.exit_code == 13
    assert info.value.message == 'No unfinished run to resume for "exampletool".'


def test_rj_round_trip(tmp_path):
    journal = RunJournal.start(tmp_path, "exampletool", "new", {"tier": 2}, AT)
    journal.mark_done("generate", AT, {"path": "/x"})
    journal.mark_failed("commit", AT, 9, "git commit failed: no")
    back = RunJournal.resume(tmp_path, "exampletool", "new")
    assert back.inputs == {"tier": 2}
    assert back.done("generate") == {"path": "/x"}
    assert back.done("commit") is None
    assert back.failed == {"step": "commit", "at": AT, "error_code": 9, "message": "git commit failed: no"}
    back.mark_done("commit", AT)
    assert back.failed is None


@pytest.mark.parametrize(
    "text",
    ["{not json", json.dumps({"schema_version": 2, "command": "new", "inputs": {}, "completed": []}),
     json.dumps({"schema_version": 1, "command": "update", "inputs": {}, "completed": []}),
     json.dumps({"schema_version": 1, "command": "new", "inputs": {}, "completed": [{"no": "step"}]})],
)
def test_rj_unreadable_journal_exit_13(tmp_path, text):
    path = journal_path(tmp_path, "exampletool", "new")
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(KovacError) as info:
        RunJournal.resume(tmp_path, "exampletool", "new")
    assert info.value.exit_code == 13 and info.value.key == "journal_corrupt"
    assert info.value.message.startswith(f"The run journal {path} cannot be read (")
    assert path.read_text(encoding="utf-8") == text


def test_rj_save_is_atomic_and_leaves_no_temp_files(tmp_path):
    journal = RunJournal.start(tmp_path, "exampletool", "new", {}, AT)
    for n in range(5):
        journal.mark_done(f"s{n}", AT)
    assert sorted(p.name for p in journal.path.parent.iterdir()) == ["exampletool.new.json"]


# --- the engine ----------------------------------------------------------------------

def _steps(log, fail_at=None, interrupt_at=None, checks=None):
    checks = checks or {}

    def make(name):
        def run(flow):
            if name == fail_at:
                raise error("git_failed", subcommand="push", stderr_last_line="denied", step_hint="Try again.")
            if name == interrupt_at:
                raise KeyboardInterrupt
            log.append(name)
            return {"made_by": name}
        return run

    return [Step(name, f"Label {name}", make(name), checks.get(name)) for name in ("one", "two", "three")]


def _flow(tmp_path, steps, journal=None, reporter=None):
    journal = journal or RunJournal.start(tmp_path, "exampletool", "new", {}, AT)
    return Workflow("new", "exampletool", steps, _ctx(reporter), journal)


def test_rj_all_steps_run_and_are_recorded(tmp_path):
    log, reporter = [], RecordingReporter()
    flow = _flow(tmp_path, _steps(log), reporter=reporter)
    flow.run()
    assert log == ["one", "two", "three"]
    assert reporter.texts("step") == ["  ✔ Label one", "  ✔ Label two", "  ✔ Label three"]
    assert [entry["step"] for entry in flow.journal.completed] == ["one", "two", "three"]
    assert flow.data["two"] == {"made_by": "two"}
    flow.finish()
    assert not flow.journal.path.exists()


@pytest.mark.parametrize("fail_at", ["one", "two", "three"])
def test_rj_failure_at_each_step_is_recorded_and_journal_kept(tmp_path, fail_at):
    log = []
    flow = _flow(tmp_path, _steps(log, fail_at=fail_at))
    with pytest.raises(KovacError) as info:
        flow.run()
    assert info.value.exit_code == 9
    order = ["one", "two", "three"]
    index = order.index(fail_at)
    assert log == order[:index]
    saved = json.loads(flow.journal.path.read_text(encoding="utf-8"))
    assert [e["step"] for e in saved["completed"]] == order[:index]
    assert saved["failed"] == {"step": fail_at, "at": AT, "error_code": 9, "message": "git push failed: denied"}
    marks = flow.marks()
    assert [marks[n] for n in order] == [Mark.DONE] * index + [Mark.FAILED] + [Mark.NOT_STARTED] * (2 - index)


def test_rj_progress_table_and_resume_command(tmp_path):
    flow = _flow(tmp_path, _steps([], fail_at="two"))
    with pytest.raises(KovacError):
        flow.run()
    assert flow.progress_lines() == [
        "Progress for exampletool (new):",
        "  ✔ Label one",
        "  ✘ Label two",
        "  · Label three (not started)",
        "Resume with:  kovac new exampletool --resume",
    ]


def test_rj_resume_command_adds_force_after_a_listed_stop(tmp_path):
    flow = _flow(tmp_path, _steps([], fail_at="two"))
    flow.force_to_resume = frozenset({"git_failed"})
    with pytest.raises(KovacError):
        flow.run()
    assert flow.resume_command() == "kovac new exampletool --resume --force"
    assert flow.progress_lines()[-1] == "Resume with:  kovac new exampletool --resume --force"


def test_rj_resume_skips_recorded_steps(tmp_path):
    log = []
    first = _flow(tmp_path, _steps(log, fail_at="two"))
    with pytest.raises(KovacError):
        first.run()
    log.clear()
    reporter = RecordingReporter()
    again = _flow(tmp_path, _steps(log), journal=RunJournal.resume(tmp_path, "exampletool", "new"), reporter=reporter)
    again.run()
    assert log == ["two", "three"]
    assert reporter.texts("step") == ["  ↷ Label one (already done)", "  ✔ Label two", "  ✔ Label three"]
    assert again.data["one"] == {"made_by": "one"}


def test_rj_real_state_check_overrides_the_journal(tmp_path):
    """A step whose own check says it is not done runs again, whatever the journal says."""
    log = []
    first = _flow(tmp_path, _steps(log, fail_at="three"))
    with pytest.raises(KovacError):
        first.run()
    log.clear()
    checks = {"one": lambda flow: False, "two": lambda flow: True}
    again = _flow(tmp_path, _steps(log, checks=checks), journal=RunJournal.resume(tmp_path, "exampletool", "new"))
    again.run()
    assert log == ["one", "three"]
    assert again.marks() == {"one": Mark.DONE, "two": Mark.SKIPPED, "three": Mark.DONE}


def test_rj_ctrl_c_keeps_the_journal(tmp_path):
    log = []
    flow = _flow(tmp_path, _steps(log, interrupt_at="two"))
    with pytest.raises(KeyboardInterrupt):
        flow.run()
    saved = json.loads(flow.journal.path.read_text(encoding="utf-8"))
    assert [e["step"] for e in saved["completed"]] == ["one"]
    assert saved["failed"]["error_code"] == 130


def test_rj_without_a_journal_dry_runs_record_nothing(tmp_path):
    flow = Workflow("new", "exampletool", _steps([]), _ctx(), None)
    flow.run()
    flow.finish()
    assert not (tmp_path / "runs").exists()


def test_rj_step_names_unique(tmp_path):
    step = Step("same", "Same", lambda flow: None)
    with pytest.raises(ValueError):
        Workflow("new", "exampletool", [step, step], _ctx(), None)


def test_step_line_forms():
    assert step_line(Mark.DONE, "Initial commit") == "  ✔ Initial commit"
    assert step_line(Mark.FAILED, "Push to main") == "  ✘ Push to main"
    assert step_line(Mark.SKIPPED, "PyPI check") == "  ↷ PyPI check (already done)"
    assert step_line(Mark.NOT_STARTED, "Tag v0.0.1") == "  · Tag v0.0.1 (not started)"
    assert step_line(Mark.SKIPPED, "Sync", "skipped: made-up reason") == "  ↷ Sync (skipped: made-up reason)"


def _skipping(log, reason):
    steps = _steps(log)
    steps[1] = Step("two", "Label two", steps[1].run, skip=lambda flow: reason)
    return steps


def test_rj_a_skipped_step_is_not_run_shown_with_its_reason_and_never_done(tmp_path):
    log, reporter = [], RecordingReporter()
    flow = _flow(tmp_path, _skipping(log, "skipped: made-up reason"), reporter=reporter)
    flow.run()
    assert log == ["one", "three"]
    assert reporter.texts("step") == ["  ✔ Label one", "  ↷ Label two (skipped: made-up reason)", "  ✔ Label three"]
    assert [entry["step"] for entry in flow.journal.completed] == ["one", "three"]
    assert "two" not in flow.data
    assert flow.done_names() == ["one", "three"]
    assert flow.not_run() == {"two": "skipped: made-up reason"}
    assert flow.progress_lines()[2] == "  ↷ Label two (skipped: made-up reason)"


def test_rj_a_skip_that_gives_no_reason_runs_the_step(tmp_path):
    log = []
    flow = _flow(tmp_path, _skipping(log, None))
    flow.run()
    assert log == ["one", "two", "three"]
    assert flow.not_run() == {} and flow.done_names() == ["one", "two", "three"]


def test_rj_resume_asks_the_skip_again(tmp_path):
    first = _flow(tmp_path, _skipping([], "skipped: made-up reason"))
    first.run()
    log, reporter = [], RecordingReporter()
    again = _flow(tmp_path, _skipping(log, None), journal=RunJournal.resume(tmp_path, "exampletool", "new"),
                  reporter=reporter)
    again.run()
    assert log == ["two"]
    assert reporter.texts("step") == ["  ↷ Label one (already done)", "  ✔ Label two", "  ↷ Label three (already done)"]
    assert again.done_names() == ["one", "two", "three"]


def _ran_without_doing_its_work(log, **options):
    steps = _steps(log, **options)
    steps[1] = Step("two", "Label two", steps[1].run,
                    not_run=lambda data: "not run: made-up reason" if data.get("made_by") == "two" else None)
    return steps


def test_rj_a_step_that_ran_but_did_no_work_is_shown_with_its_reason_and_never_done(tmp_path):
    log, reporter = [], RecordingReporter()
    flow = _flow(tmp_path, _ran_without_doing_its_work(log), reporter=reporter)
    flow.run()
    assert log == ["one", "two", "three"]
    assert reporter.texts("step") == ["  ✔ Label one", "  ↷ Label two (not run: made-up reason)", "  ✔ Label three"]
    assert flow.data["two"] == {"made_by": "two"}  # its data is kept for later steps
    assert flow.done_names() == ["one", "three"]
    assert flow.not_run() == {"two": "not run: made-up reason"}


def test_rj_resume_still_shows_why_a_step_did_no_work(tmp_path):
    first = _flow(tmp_path, _ran_without_doing_its_work([], interrupt_at="three"))
    with pytest.raises(KeyboardInterrupt):
        first.run()
    log, reporter = [], RecordingReporter()
    again = _flow(tmp_path, _ran_without_doing_its_work(log), journal=RunJournal.resume(tmp_path, "exampletool", "new"),
                  reporter=reporter)
    again.run()
    assert log == ["three"]
    assert reporter.texts("step") == [
        "  ↷ Label one (already done)", "  ↷ Label two (not run: made-up reason)", "  ✔ Label three"]
    assert again.not_run() == {"two": "not run: made-up reason"}


def test_iso_utc():
    sydney = datetime.timezone(datetime.timedelta(hours=11))
    assert iso_utc(datetime.datetime(2026, 12, 3, 12, 2, 3, 999, tzinfo=sydney)) == "2026-12-03T01:02:03Z"
