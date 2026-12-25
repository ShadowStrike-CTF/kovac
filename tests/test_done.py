# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""``kovac done``: a pending step recorded as done by hand, in the registry only."""

from __future__ import annotations

import datetime
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import needs_sydney_zone, with_process_basics
from fakes import FakeHttp
from test_new import FLAGS, _full_env, _full_http, _pypi_down, run
from test_update import LATER, _titles, handover_files, make_stub, registry, update, with_origin

from kovac.cli.main import main
from kovac.core.git import GitRunner
from kovac.core.handover import date_shown

SRC = Path(__file__).resolve().parent.parent / "src"
NO_TERMINAL = "kovac: error: kovac done needs a person at the keyboard. Run it in a terminal.\n"
ABORTED = "kovac: error: Aborted — nothing further was changed.\n"
SENTENCES = {
    "pypi_name_check": "Did you check the name on PyPI for exampletool? [y/N]: ",
    "pypi_name_choice": "Did you choose a name PyPI does not show as taken for exampletool? [y/N]: ",
    "sdist_check": "Did you check the sdist for exampletool? [y/N]: ",
    "github_repo": "Did you create the GitHub repository for exampletool? [y/N]: ",
    "pypi_environment": "Did you create the pypi environment for exampletool? [y/N]: ",
    "push": "Did you push to GitHub for exampletool? [y/N]: ",
    "trusted_publisher": "Did you add the trusted publisher on PyPI for exampletool? [y/N]: ",
    "tag": "Did you push the tag for exampletool? [y/N]: ",
}


class Terminal(io.StringIO):
    """Typed input from a person: a stream that says it is a terminal."""

    def isatty(self) -> bool:
        return True


class CtrlC(Terminal):
    def readline(self, *_args) -> str:
        raise KeyboardInterrupt


def done(argv, env, stdin):
    out, err, http = io.StringIO(), io.StringIO(), FakeHttp()
    code = main(["done", *argv], env=env, http=http, out=out, err=err, stdin=stdin, clock=lambda: LATER)
    assert http.calls == []
    return code, out.getvalue(), err.getvalue()


def forced_stub(env) -> None:
    code, _, err, _ = run(FLAGS + ["--force"], env, _pypi_down(), answers=[True])
    assert code == 0, err


def set_pending(env, *keys: str) -> None:
    record = registry(env).get("exampletool")
    record.pending = list(keys)
    registry(env).upsert(record)


def entry(env) -> dict:
    return json.loads(registry(env).path.read_text(encoding="utf-8"))["tools"][0]


# --- yes ------------------------------------------------------------------------------

def test_done_clears_a_pending_step(env):
    forced_stub(env)
    before = entry(env)
    guides, head = handover_files(env, "*"), GitRunner(env).head(Path(before["local_path"]))
    code, out, err = done(["exampletool", "pypi_name_check"], env, Terminal("y\n"))
    assert (code, err) == (0, "")
    assert out == (
        "Internal-marker list: 1 string loaded.\n" + SENTENCES["pypi_name_check"]
        + f"Recorded: check the name on PyPI (exampletool), confirmed by you on {date_shown(LATER.isoformat())}.\n"
    )
    after = entry(env)
    assert after["pending"] == before["pending"][1:]
    # Only these three change: no history entry, no file, no commit.
    changed = {key for key in after if after[key] != before.get(key)}
    assert changed == {"pending", "updated_at", "confirmed_by_hand"}
    assert handover_files(env, "*") == guides
    assert GitRunner(env).head(Path(before["local_path"])) == head


def test_done_stores_the_time_as_updated_at_does(env):
    forced_stub(env)
    assert done(["exampletool", "pypi_name_check"], env, Terminal("y\n"))[0] == 0
    after = entry(env)
    assert after["confirmed_by_hand"] == [{"step": "pypi_name_check", "on": "2026-12-03T01:07:03Z"}]
    assert after["confirmed_by_hand"][0]["on"] == after["updated_at"]


@needs_sydney_zone
def test_done_line_shows_the_sydney_date(env):
    make_stub(env)
    _, out, _ = done(["exampletool", "push"], env, Terminal("y\n"))
    assert out.endswith("Recorded: push to GitHub (exampletool), confirmed by you on 2026-12-03 Sydney.\n")


def test_done_keeps_earlier_confirmed_steps(env):
    make_stub(env)
    for step in ("github_repo", "push"):
        assert done(["exampletool", step], env, Terminal("y\n"))[0] == 0
    assert [item["step"] for item in entry(env)["confirmed_by_hand"]] == ["github_repo", "push"]
    assert entry(env)["pending"] == ["pypi_environment", "trusted_publisher", "tag"]


@pytest.mark.parametrize("step", sorted(SENTENCES))
def test_done_asks_a_whole_sentence_for_every_step(env, step):
    make_stub(env)
    set_pending(env, *SENTENCES)
    code, out, _ = done(["exampletool", step], env, Terminal("n\n"))
    assert code == 130
    assert out.split("\n", 1)[1] == SENTENCES[step]


# --- anything but yes -----------------------------------------------------------------

@pytest.mark.parametrize("flags", [[], ["--yes"], ["-y"]])
@pytest.mark.parametrize("typed", ["n\n", "N\n", "\n", "no\n", "done\n"])
def test_done_changes_nothing_without_a_yes(env, flags, typed):
    make_stub(env)
    before = registry(env).path.read_bytes()
    code, out, err = done(["exampletool", "push", *flags], env, Terminal(typed))
    assert (code, err) == (130, ABORTED)
    assert out.endswith(SENTENCES["push"])
    assert registry(env).path.read_bytes() == before


def test_done_still_asks_with_yes(env):
    make_stub(env)
    code, out, _ = done(["exampletool", "push", "--yes"], env, Terminal("y\n"))
    assert code == 0 and SENTENCES["push"] in out


@pytest.mark.parametrize("stdin", [Terminal, CtrlC])
def test_done_is_aborted_when_input_ends_in_a_terminal(env, stdin):
    make_stub(env)
    before = registry(env).path.read_bytes()
    code, _, err = done(["exampletool", "push"], env, stdin())
    assert (code, err) == (130, ABORTED)
    assert registry(env).path.read_bytes() == before


@pytest.mark.parametrize("flags", [[], ["--yes"]])
@pytest.mark.parametrize("piped", ["y\n", ""])
def test_done_refuses_without_a_terminal(env, flags, piped):
    make_stub(env)
    before = registry(env).path.read_bytes()
    code, out, err = done(["exampletool", "push", *flags], env, io.StringIO(piped))
    assert (code, err) == (130, NO_TERMINAL)
    assert "Did you" not in out
    assert registry(env).path.read_bytes() == before


@pytest.mark.parametrize("flags", [[], ["--yes"]])
def test_done_refuses_a_real_pipe(env, flags):
    make_stub(env)
    before = registry(env).path.read_bytes()
    result = subprocess.run(
        [sys.executable, "-m", "kovac", "done", "exampletool", "push", *flags], input=b"y\n",
        capture_output=True, env=with_process_basics({**env, "PYTHONPATH": str(SRC)}), check=False,
    )
    assert result.returncode == 130
    assert result.stderr.decode("utf-8").replace(os.linesep, "\n") == NO_TERMINAL
    assert registry(env).path.read_bytes() == before


# --- several steps in one go -----------------------------------------------------------

def _recorded(words: str) -> str:
    return f"Recorded: {words} (exampletool), confirmed by you on {date_shown(LATER.isoformat())}.\n"


def test_two_steps_are_asked_one_by_one_and_both_recorded(env):
    make_stub(env)
    before = entry(env)
    code, out, err = done(["exampletool", "push", "github_repo"], env, Terminal("y\ny\n"))
    assert (code, err) == (0, "")
    assert out.split("\n", 1)[1] == (  # in the order typed, each recorded before the next is asked
        SENTENCES["push"] + _recorded("push to GitHub")
        + SENTENCES["github_repo"] + _recorded("create the GitHub repository")
    )
    after = entry(env)
    assert after["confirmed_by_hand"] == [
        {"step": "push", "on": "2026-12-03T01:07:03Z"}, {"step": "github_repo", "on": "2026-12-03T01:07:03Z"},
    ]
    assert after["pending"] == [key for key in before["pending"] if key not in ("push", "github_repo")]


def test_a_no_stops_and_keeps_the_steps_already_answered(env):
    make_stub(env)
    before = entry(env)["pending"]
    code, out, err = done(["exampletool", "github_repo", "push", "tag"], env, Terminal("y\nn\ny\n"))
    assert (code, err) == (130, ABORTED)
    assert out.endswith(_recorded("create the GitHub repository") + SENTENCES["push"])
    assert [item["step"] for item in entry(env)["confirmed_by_hand"]] == ["github_repo"]
    assert entry(env)["pending"] == [key for key in before if key != "github_repo"]


@pytest.mark.parametrize("steps", [["nosuchstep", "push", "tag"], ["push", "nosuchstep", "tag"],
                                   ["push", "tag", "nosuchstep"]], ids=["first", "middle", "last"])
def test_one_wrong_name_among_three_asks_nothing(env, steps):
    make_stub(env)
    set_pending(env, "push", "tag")
    before = registry(env).path.read_bytes()
    code, out, err = done(["exampletool", *steps], env, Terminal("y\ny\ny\n"))
    assert code == 3 and "Did you" not in out
    assert err == (
        'kovac: error: exampletool has no pending step "nosuchstep".\n'
        "  push: push to GitHub\n"
        "  tag: push the tag\n"
    )
    assert registry(env).path.read_bytes() == before


def test_the_same_step_twice_is_asked_once(env):
    make_stub(env)
    code, out, err = done(["exampletool", "push", "push"], env, Terminal("y\n"))
    assert (code, err) == (0, "")
    assert out.count("Did you") == 1 and out.count("Recorded:") == 1
    assert [item["step"] for item in entry(env)["confirmed_by_hand"]] == ["push"]


def test_several_steps_without_a_terminal_ask_nothing(env):
    make_stub(env)
    before = registry(env).path.read_bytes()
    code, out, err = done(["exampletool", "push", "tag"], env, io.StringIO("y\ny\n"))
    assert (code, err) == (130, NO_TERMINAL) and "Did you" not in out
    assert registry(env).path.read_bytes() == before


def test_done_help_says_that_several_steps_are_taken(env):
    out = io.StringIO()
    assert main(["done", "--help"], env=env, http=FakeHttp(), out=out, err=io.StringIO()) == 0
    shown = " ".join(out.getvalue().split())
    assert ' shown in brackets by "kovac list SLUG". Give several to be asked about each.' in shown


# --- the short names --------------------------------------------------------------------

def test_list_shows_each_steps_short_name(env):
    make_stub(env)
    set_pending(env, *SENTENCES)
    listed = run(["list", "exampletool"], env)[1].split("\n")[1:len(SENTENCES) + 1]
    names = [match[1] for line in listed if (match := re.fullmatch(r"  \d\. .+ \((\w+)\)", line))]
    assert names == list(SENTENCES)
    for name in names:
        code, out, err = done(["exampletool", name], env, Terminal("y\n"))
        assert (code, err) == (0, "") and SENTENCES[name] in out
    assert entry(env)["pending"] == []


# --- refusals -------------------------------------------------------------------------

def test_done_refuses_a_step_that_is_not_pending(env):
    make_stub(env)
    set_pending(env, "push", "tag")
    before = registry(env).path.read_bytes()
    code, out, err = done(["exampletool", "sdist_check"], env, Terminal("y\n"))
    assert code == 3 and "Did you" not in out
    assert err == (
        'kovac: error: exampletool has no pending step "sdist_check".\n'
        "  push: push to GitHub\n"
        "  tag: push the tag\n"
    )
    assert registry(env).path.read_bytes() == before


def test_done_says_when_no_step_is_pending(env):
    make_stub(env)
    set_pending(env)
    code, _, err = done(["exampletool", "push"], env, Terminal("y\n"))
    assert code == 3
    assert err == (
        'kovac: error: exampletool has no pending step "push".\n'
        "  Example Tool (exampletool): no steps still to do.\n"
    )


def test_done_unknown_stub_is_refused_as_list_does(env):
    code, _, err = done(["nosuchtool", "push"], env, Terminal("y\n"))
    assert code == 12
    assert err == (
        'kovac: error: "nosuchtool" is not in kovac\'s registry.\n'
        "  hint: Run kovac list to see the stubs recorded on this machine.\n"
    )


def test_done_refuses_a_released_stub(env):
    make_stub(env)
    record = registry(env).get("exampletool")
    record.public_text, record.released_text = "released", "Example sentence. by Strategos."
    registry(env).upsert(record)
    before = registry(env).path.read_bytes()
    code, _, err = done(["exampletool", "push"], env, Terminal("y\n"))
    assert code == 16
    assert err == "kovac: error: Example Tool is released. Its versions and text come from its own release, not from kovac.\n"
    assert registry(env).path.read_bytes() == before


# --- what later commands say ----------------------------------------------------------

def test_a_step_done_by_hand_is_never_shown_as_checked(env):
    forced_stub(env)
    assert done(["exampletool", "pypi_name_check"], env, Terminal("y\n"))[0] == 0
    listed = run(["list", "exampletool"], env)[1]
    assert listed.startswith("Example Tool (exampletool): 5 steps still to do.\n") and "check the name" not in listed
    code, out, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 0, err
    texts = [out] + [path.read_text(encoding="utf-8") for path in handover_files(env, "exampletool.update*.md")]
    assert len(texts) == 3  # the screen, the guide and the update report
    for text in texts:
        assert "check the name on pypi" not in text.casefold()
        assert "confirmed_by_hand" not in text and "PyPI check" not in text


def test_update_keeps_the_steps_done_by_hand(env):
    make_stub(env)
    assert done(["exampletool", "github_repo"], env, Terminal("y\n"))[0] == 0
    kept = entry(env)["confirmed_by_hand"]
    assert update(["-x", "walled", "-y"], env)[0] == 0
    assert entry(env)["version"] == "0.0.2" and entry(env)["confirmed_by_hand"] == kept


# --- the sdist check, when the version moves ---------------------------------------------

SDIST_TITLE = "Build and list the sdist"
#: A resumed run comes later than the run it finishes, so its guide is the newest by name.
MINUTE = datetime.timedelta(minutes=1)


def _confirm_sdist(env, *before: str) -> list[dict]:
    """The sdist check pending on version 0.0.1, after ``before``, then confirmed by hand."""
    set_pending(env, *before, "sdist_check", *entry(env)["pending"])
    assert done(["exampletool", "sdist_check"], env, Terminal("y\n"))[0] == 0
    assert "sdist_check" not in entry(env)["pending"]
    return entry(env)["confirmed_by_hand"]


def _newest_update_guide(env) -> str:
    return handover_files(env, "exampletool.update.*.md")[-1].read_text(encoding="utf-8")


def test_update_asks_for_the_sdist_check_again(env):
    make_stub(env)
    kept, pending = _confirm_sdist(env), entry(env)["pending"]
    code, _, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 0, err
    assert entry(env)["version"] == "0.0.2"
    assert entry(env)["pending"] == ["sdist_check", *pending]
    assert entry(env)["confirmed_by_hand"] == kept
    guide = _newest_update_guide(env)
    assert _titles(guide)[0] == SDIST_TITLE and _titles(guide).count(SDIST_TITLE) == 1
    assert "\npython -m tarfile -l 'exampletool_sdist/exampletool-0.0.2.tar.gz'\n" in guide


@pytest.mark.parametrize("name_step", ["pypi_name_check", "pypi_name_choice"])
def test_update_puts_the_sdist_check_after_the_name_step(env, name_step):
    make_stub(env)
    _confirm_sdist(env, name_step)
    code, _, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 0, err
    assert entry(env)["pending"][:3] == [name_step, "sdist_check", "github_repo"]
    assert _titles(_newest_update_guide(env))[:2] == ["Check the name on PyPI", SDIST_TITLE]


def test_a_resumed_update_asks_for_the_sdist_check_once(env, tmp_path):
    stub = make_stub(env)
    kept = _confirm_sdist(env)
    # The push fails after the new version is in the files and before the registry has it.
    assert update(["-x", "walled", "--full", "-y"], env)[0] == 9
    assert 'version = "0.0.2"' in (stub / "pyproject.toml").read_text(encoding="utf-8")
    assert entry(env)["version"] == "0.0.1"
    with_origin(env, tmp_path, stub)
    code, _, err, _ = update(["--resume"], env, answers=[""], clock=LATER + MINUTE)
    assert code == 0, err
    assert entry(env)["pending"] == ["sdist_check", "pypi_environment", "trusted_publisher", "tag"]
    # Stopped again before the tag, now with the new version in the registry.
    code, _, err, _ = update(["--resume"], env, answers=[""], clock=LATER + 2 * MINUTE)
    assert code == 0, err
    assert entry(env)["pending"] == ["sdist_check", "pypi_environment", "trusted_publisher", "tag"]
    assert _titles(_newest_update_guide(env)).count(SDIST_TITLE) == 1
    assert entry(env)["confirmed_by_hand"] == kept


def test_a_resumed_update_keeps_the_new_sdist_check(env, tmp_path):
    with_origin(env, tmp_path, make_stub(env))
    _confirm_sdist(env)
    code, _, err, _ = update(["-x", "walled", "--full", "-y"], env, answers=[""])
    assert code == 0, err
    assert entry(env)["version"] == "0.0.2" and entry(env)["pending"][0] == "sdist_check"
    # The person checks the new version, then resumes to push its tag.
    assert done(["exampletool", "sdist_check"], env, Terminal("y\n"))[0] == 0
    code, _, err, _ = update(["--resume"], env, answers=["v0.0.2"], clock=LATER + MINUTE)
    assert code == 0, err
    assert entry(env)["last_tag"] == "v0.0.2" and entry(env)["pending"] == ["pypi_environment"]
    assert [item["step"] for item in entry(env)["confirmed_by_hand"]] == ["sdist_check", "sdist_check"]
    assert SDIST_TITLE not in _titles(_newest_update_guide(env))


def test_update_does_not_add_an_sdist_check_never_confirmed(env):
    make_stub(env)
    before = entry(env)["pending"]
    assert "confirmed_by_hand" not in entry(env)
    assert update(["-x", "walled", "-y"], env)[0] == 0
    assert entry(env)["version"] == "0.0.2" and entry(env)["pending"] == before
    assert SDIST_TITLE not in _titles(_newest_update_guide(env))


def test_update_does_not_bring_back_another_confirmed_step(env):
    make_stub(env)
    assert done(["exampletool", "github_repo"], env, Terminal("y\n"))[0] == 0
    before = entry(env)["pending"]
    assert update(["-x", "walled", "-y"], env)[0] == 0
    assert entry(env)["version"] == "0.0.2" and entry(env)["pending"] == before
    assert "github_repo" not in before and "sdist_check" not in before


def test_a_resumed_new_keeps_the_steps_done_by_hand(env, tmp_path):
    bare = _full_env(env, tmp_path)
    http = _full_http(bare)
    no_yes = [arg for arg in FLAGS if arg != "-y"]
    assert run(no_yes + ["--full"], env, http, answers=[True, True, True, False])[0] == 0
    assert done(["exampletool", "trusted_publisher"], env, Terminal("y\n"))[0] == 0
    kept = entry(env)["confirmed_by_hand"]
    code, _, err, _ = run(["new", "exampletool", "--resume"], env, http, answers=[True])
    assert code == 0, err
    assert entry(env)["last_tag"] == "v0.0.1" and entry(env)["confirmed_by_hand"] == kept


def test_done_help_says_what_it_does(env):
    for argv in (["--help"], ["done", "--help"]):
        out = io.StringIO()
        assert main(argv, env=env, http=FakeHttp(), out=out, err=io.StringIO()) == 0
        assert "Record that you did a pending step yourself." in " ".join(out.getvalue().split())
    assert out.getvalue().startswith("usage: kovac done ") and "SLUG STEP" in out.getvalue()


def test_done_help_explains_slug_and_step(env):
    out = io.StringIO()
    assert main(["done", "--help"], env=env, http=FakeHttp(), out=out, err=io.StringIO()) == 0
    shown = " ".join(out.getvalue().split())
    assert " SLUG The stub whose step you did. " in shown
    assert ' STEP The step\'s short name, shown in brackets by "kovac list SLUG". ' in shown
