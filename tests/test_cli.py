# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The command line: version, list and check, with exact text and exit codes."""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from conftest import needs_sydney_zone, with_process_basics
from fakes import FakeHttp, response

from kovac import __version__
from kovac.cli.main import main
from kovac.core.http import TransportError
from kovac.core.models import HistoryEntry, StubRecord
from kovac.core.registry import Registry

ROOT = Path(__file__).resolve().parent.parent
PYPI = "https://pypi.org/pypi/{}/json"
GH = "https://api.github.com"
CAVEAT = "        (PyPI may still refuse a name that is too similar to an existing project; final confirmation happens at first publish.)"


def run(argv, env, http=None):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, env=env, http=http or FakeHttp(), out=out, err=err)
    return code, out.getvalue(), err.getvalue()


# --- version, help, usage -----------------------------------------------------------

#: Both lines of ``kovac version``. Which first line shows depends on where the tests run.
VERSION_LINES = re.compile(
    re.escape(f"kovac {__version__}")
    + r"( \((working copy, commit [0-9a-f]{7}(, with local changes)?|installed copy, commit not known)\))?\n"
    + re.escape(f"Running from {ROOT / 'src' / 'kovac'}\n")
)


@pytest.mark.parametrize("argv", [["version"], ["--version"], ["-V"], ["list", "--version"]])
def test_version(kovac_env, argv):
    code, out, err = run(argv, kovac_env)
    assert (code, err) == (0, "")
    if argv == ["version"]:
        assert VERSION_LINES.fullmatch(out), out
    else:
        assert out == f"kovac {__version__}\n"
    assert __version__ == "1.0.0"


def test_help_lists_only_the_built_commands(kovac_env):
    code, out, _ = run(["--help"], kovac_env)
    assert code == 0
    commands = [line.split()[0] for line in out.split("\n") if line.startswith("    ") and line[4:5].strip()]
    assert commands == ["version", "list", "check", "new", "update", "record-text", "done", "inventory", "adopt",
                        "setup", "verify"]


INVENTORY_HELP = (
    "Take stock of the stub folders and your development repos. Nothing in them is changed; "
    "the list is also written to the handover folder."
)


@pytest.mark.parametrize("argv", [["--help"], ["inventory", "--help"]])
def test_inventory_help_says_it_writes_a_list(kovac_env, argv):
    code, out, _ = run(argv, kovac_env)
    assert code == 0
    text = " ".join(out.split())
    assert INVENTORY_HELP in text
    assert "(read only)" not in text


def test_no_command_prints_help_and_exits_2(kovac_env):
    code, out, err = run([], kovac_env)
    assert code == 2 and out == ""
    assert err.startswith("usage: kovac")


def test_unknown_command_exit_2(kovac_env):
    code, out, err = run(["frobnicate"], kovac_env)
    assert code == 2 and out == ""
    assert "kovac: error: argument command: invalid choice: 'frobnicate'" in err


def test_unknown_flag_exit_2(kovac_env):
    code, _, err = run(["check", "demo-tool", "--bogus"], kovac_env)
    assert code == 2
    assert "unrecognized arguments: --bogus" in err


def test_missing_slug_exit_2(kovac_env):
    code, _, err = run(["check"], kovac_env)
    assert code == 2
    assert "SLUG" in err


def test_global_options_before_or_after_the_command(kovac_env):
    http = FakeHttp().add("GET", PYPI.format("demo-tool"), response(404))
    for argv in (["--verbose", "check", "demo-tool"], ["check", "demo-tool", "--verbose"], ["check", "--no-color", "demo-tool"]):
        assert run(argv, kovac_env, http)[0] == 0


# --- list ---------------------------------------------------------------------------

def _record(slug, **changes):
    values = dict(
        slug=slug, import_name=slug.replace("-", "_"), display_name="Démo", tier=2, origin="c", owner="strategos",
        family=None, public_text="walled", released_text=None, rules_version="6", version="0.0.1",
        github_org="Example-Org", repo=slug, github_url=f"https://github.com/Example-Org/{slug}", local_path=None,
        template_version="1.0.15", created_at="2026-11-30T10:00:00+11:00", updated_at="2026-12-01T09:00:00+11:00",
        last_tag=None, pending=[], history=[HistoryEntry("new", "2026-11-30T10:00:00+11:00", "0.0.1", [], None, None, "1.0.0")],
    )
    values.update(changes)
    return StubRecord(**values)


def _seed(env, *records):
    registry = Registry.at_home(Path(env["KOVAC_HOME"]))
    for record in records:
        registry.upsert(record)
    return registry


def test_list_empty_registry(kovac_env):
    code, out, err = run(["list"], kovac_env)
    assert (code, out, err) == (0, 'No stubs recorded yet. Make one with "kovac new".\n', "")
    assert not Path(kovac_env["KOVAC_HOME"]).exists()


@pytest.mark.parametrize("argv", [["list", "--verbose"], ["--verbose", "list"]])
def test_list_empty_registry_verbose_shows_the_path(kovac_env, argv):
    code, out, err = run(argv, kovac_env)
    path = Path(kovac_env["KOVAC_HOME"]) / "registry.json"
    assert (code, out, err) == (
        0,
        f'No stubs recorded yet. Make one with "kovac new".\nRegistry: {path}\n',
        "",
    )


def test_list_empty_json(kovac_env):
    assert run(["list", "--json"], kovac_env)[:2] == (0, "[]\n")


@needs_sydney_zone
def test_list_table_sorted_by_slug(kovac_env):
    _seed(kovac_env, _record("zeta-stub", tier=4, origin="m", owner="shadowstrike", public_text="reserved"), _record("alpha-stub"))
    code, out, _ = run(["list"], kovac_env)
    assert code == 0
    assert out.split("\n") == [
        "SLUG        DISPLAY  TIER  ORIGIN  OWNER         TEXT      VERSION  UPDATED            GITHUB                  PENDING",
        "alpha-stub  Démo     2     c       strategos     walled    0.0.1    2026-12-01 Sydney  Example-Org/alpha-stub  0",
        "zeta-stub   Démo     4     m       shadowstrike  reserved  0.0.1    2026-12-01 Sydney  Example-Org/zeta-stub   0",
        "",
        "PENDING counts the steps still to do for each stub.",
        "To see one stub's steps, run: kovac list <slug>.",
        "",
    ]


NOTE = ["PENDING counts the steps still to do for each stub.", "To see one stub's steps, run: kovac list <slug>."]


def _guide(env, name):
    folder = Path(env["KOVAC_HOME"]) / "handovers"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text("made-up guide\n", encoding="utf-8")
    return folder.resolve()


def test_list_one_stub_shows_its_steps_in_words(kovac_env):
    _seed(kovac_env, _record("alpha-stub", pending=["github_repo", "push", "tag"]), _record("zeta-stub"))
    folder = _guide(kovac_env, "alpha-stub.new.20261201-090000.md")
    code, out, err = run(["list", "alpha-stub"], kovac_env)
    assert (code, err) == (0, "")
    assert out.split("\n") == [
        "Démo (alpha-stub): 3 steps still to do.",
        "  1. create the GitHub repository (github_repo)",
        "  2. push to GitHub (push)",
        "  3. push the tag (tag)",
        f"The handover guide alpha-stub.new.20261201-090000.md in {folder} says how to do each one.",
        "",
    ]


def test_list_one_stub_names_its_newest_guide(kovac_env):
    _seed(kovac_env, _record("alpha-stub", pending=["push"]), _record("zeta-stub"))
    for name in (
        "alpha-stub.new.20261201-090000.md",
        "alpha-stub.new.20261202-080000.md",
        "alpha-stub.update.20261203-100000.md",
        "alpha-stub.update.20261203-100000-2.md",
        "alpha-stub.update.20261203-100000-10.md",
        "alpha-stub.update-report.20261205-120000.md",
        "zeta-stub.update.20261209-120000.md",
    ):
        folder = _guide(kovac_env, name)
    out = run(["list", "alpha-stub"], kovac_env)[1]
    assert out.split("\n")[-2] == (
        f"The handover guide alpha-stub.update.20261203-100000-10.md in {folder} says how to do each one."
    )


def test_list_one_stub_names_an_update_guide_newer_than_its_new_guide(kovac_env):
    _seed(kovac_env, _record("alpha-stub", pending=["push"]))
    _guide(kovac_env, "alpha-stub.update.20261201-090000.md")
    folder = _guide(kovac_env, "alpha-stub.new.20261130-090000.md")
    out = run(["list", "alpha-stub"], kovac_env)[1]
    assert out.split("\n")[-2] == (
        f"The handover guide alpha-stub.update.20261201-090000.md in {folder} says how to do each one."
    )


def test_list_one_stub_with_one_step_and_no_guide(kovac_env):
    _seed(kovac_env, _record("alpha-stub", pending=["sdist_check"]))
    assert run(["list", "alpha-stub"], kovac_env)[1] == "Démo (alpha-stub): 1 step still to do.\n  1. check the sdist (sdist_check)\n"


def test_list_one_stub_with_nothing_to_do(kovac_env):
    _seed(kovac_env, _record("alpha-stub"))
    _guide(kovac_env, "alpha-stub.new.20261201-090000.md")
    assert run(["list", "alpha-stub"], kovac_env)[:2] == (0, "Démo (alpha-stub): no steps still to do.\n")


@pytest.mark.parametrize("seeded", [False, True])
def test_list_one_stub_not_in_the_registry_exit_12(kovac_env, seeded):
    if seeded:
        _seed(kovac_env, _record("alpha-stub"))
    code, out, err = run(["list", "nostub"], kovac_env)
    assert (code, out) == (12, "")
    assert err.startswith('kovac: error: "nostub" is not in kovac\'s registry.')


def test_list_one_stub_not_in_the_registry_has_a_plain_hint(kovac_env):
    _seed(kovac_env, _record("alpha-stub"))
    code, out, err = run(["list", "nostub"], kovac_env)
    assert (code, out) == (12, "")
    assert err == (
        'kovac: error: "nostub" is not in kovac\'s registry.\n'
        "  hint: Run kovac list to see the stubs recorded on this machine.\n"
    )


def test_list_one_stub_as_json_is_that_entry_only(kovac_env):
    _seed(kovac_env, _record("alpha-stub", pending=["push"]), _record("zeta-stub"))
    code, out, _ = run(["list", "alpha-stub", "--json"], kovac_env)
    assert code == 0
    assert [entry["slug"] for entry in json.loads(out)] == ["alpha-stub"]
    assert json.loads(out)[0]["pending"] == ["push"]


@pytest.mark.parametrize("width", [None, 80])
def test_list_says_what_pending_counts_and_where_to_see_the_steps(kovac_env, width):
    _seed(kovac_env, _record("alpha-stub", pending=["github_repo", "push", "tag"]), _record("zeta-stub"))
    out, err = io.StringIO(), io.StringIO()
    assert main(["list"], env=kovac_env, http=FakeHttp(), out=out, err=err, width=width) == 0
    lines = out.getvalue().split("\n")
    assert lines[-4:] == ["", *NOTE, ""]
    assert lines.count(NOTE[0]) == 1


def test_list_on_a_narrow_screen_keeps_every_line_within_the_width(kovac_env):
    # Dates differ by time zone, but no line may be wider than the screen.
    _seed(kovac_env, _record("alpha-stub", pending=["github_repo", "push", "tag"]))
    out, err = io.StringIO(), io.StringIO()
    assert main(["list"], env=kovac_env, http=FakeHttp(), out=out, err=err, width=80) == 0
    assert max(len(line) for line in out.getvalue().split("\n")) <= 80


def test_list_note_only_under_a_list(kovac_env):
    assert NOTE[0] not in run(["list"], kovac_env)[1]
    _seed(kovac_env, _record("alpha-stub", pending=["push"]))
    assert NOTE[0] not in run(["list", "--json"], kovac_env)[1]
    assert run(["list", "-g", "d"], kovac_env)[1] == "No stubs match the filters.\n"


@needs_sydney_zone
def test_list_on_a_narrow_screen_shows_one_block_per_stub(kovac_env):
    _seed(kovac_env, _record("zeta-stub", tier=4, origin="m", owner="shadowstrike", public_text="reserved"), _record("alpha-stub"))
    out, err = io.StringIO(), io.StringIO()
    assert main(["list"], env=kovac_env, http=FakeHttp(), out=out, err=err, width=80) == 0
    lines = out.getvalue().split("\n")
    assert lines[:12] == [
        "alpha-stub",
        "  Display:  Démo",
        "  Tier:     2",
        "  Origin:   c",
        "  Owner:    strategos",
        "  Text:     walled",
        "  Version:  0.0.1",
        "  Updated:  2026-12-01 Sydney",
        "  GitHub:   Example-Org/alpha-stub",
        "  Pending:  0",
        "",
        "zeta-stub",
    ]
    assert max(len(line) for line in lines) <= 80


def test_list_on_a_wide_screen_keeps_the_table(kovac_env):
    _seed(kovac_env, _record("alpha-stub"))
    out, err = io.StringIO(), io.StringIO()
    assert main(["list"], env=kovac_env, http=FakeHttp(), out=out, err=err, width=200) == 0
    assert out.getvalue().split("\n")[0].startswith("SLUG        DISPLAY  TIER")


@needs_sydney_zone
def test_fx_f6_list_date_in_sydney_and_pending_shown(kovac_env):
    # 23:30 UTC on 1 December is already 2 December in Sydney.
    _seed(kovac_env, _record("alpha-stub", updated_at="2026-12-01T23:30:00+00:00",
                             pending=["github_repo", "push", "tag"]))
    out = run(["list"], kovac_env)[1].split("\n")
    assert out[1] == ("alpha-stub  Démo     2     c       strategos  walled  0.0.1    2026-12-02 Sydney  "
                      "Example-Org/alpha-stub (not created yet)  3")


def test_fx_f7_check_names_a_stub_already_in_the_registry(kovac_env):
    _seed(kovac_env, _record("alpha-stub"))
    http = FakeHttp().add("GET", PYPI.format("alpha-stub"), response(404))
    code, out, _ = run(["check", "alpha-stub"], kovac_env, http)
    assert code == 0
    assert 'Registry: already scaffolded on this machine ("kovac list" shows it).' in out
    code, out, _ = run(["check", "alpha-stub", "--json"], kovac_env, http)
    assert "Registry" not in out and json.loads(out)["slug"] == "alpha-stub"
    code, out, _ = run(["check", "other-stub"], kovac_env, FakeHttp().add("GET", PYPI.format("other-stub"), response(404)))
    assert code == 0 and "Registry:" not in out


def test_fx_f7_unreadable_registry_is_a_warning(kovac_env):
    home = Path(kovac_env["KOVAC_HOME"])
    home.mkdir(parents=True)
    (home / "registry.json").write_text("{not json", encoding="utf-8")
    http = FakeHttp().add("GET", PYPI.format("alpha-stub"), response(404))
    code, out, err = run(["check", "alpha-stub"], kovac_env, http)
    assert code == 0
    assert "kovac: warning: The registry was not checked: Registry " in err
    assert (home / "registry.json").read_text(encoding="utf-8") == "{not json"


def test_list_filters(kovac_env):
    _seed(kovac_env, _record("zeta-stub", tier=4, origin="m", owner="shadowstrike"), _record("alpha-stub"))
    out = run(["list", "--origin", "m"], kovac_env)[1]
    assert "zeta-stub" in out and "alpha-stub" not in out
    out = run(["list", "--owner", "strategos"], kovac_env)[1]
    assert "alpha-stub" in out and "zeta-stub" not in out
    assert run(["list", "-g", "d"], kovac_env)[1] == "No stubs match the filters.\n"


def test_br11_list_rejects_an_origin_outside_the_rules(kovac_env):
    code, out, err = run(["list", "--origin", "zz"], kovac_env)
    assert code == 2 and out == ""
    assert "argument --origin/-g: invalid choice: 'zz' (choose from c, m, d, sa, infra)" in err


def test_list_rejects_an_unknown_owner(kovac_env):
    code, _, err = run(["list", "--owner", "nobody"], kovac_env)
    assert code == 2
    assert "(choose from strategos, shadowstrike)" in err


def test_list_json(kovac_env):
    _seed(kovac_env, _record("alpha-stub"))
    code, out, _ = run(["list", "--json"], kovac_env)
    data = json.loads(out)
    assert code == 0
    assert data[0]["slug"] == "alpha-stub"
    assert data[0]["display_name"] == "Démo"
    assert "Démo" in out


def test_list_schema_1_shows_question_marks(kovac_env):
    home = Path(kovac_env["KOVAC_HOME"])
    home.mkdir(parents=True)
    (home / "registry.json").write_text(json.dumps({"schema_version": 1, "tools": [{"slug": "old-stub", "display_name": "Old"}]}), encoding="utf-8")
    out = run(["list"], kovac_env)[1]
    assert out.split("\n")[1] == "old-stub  Old      ?     ?       ?      ?     ?        ?        ?       0"


def test_list_corrupt_registry_exit_11(kovac_env):
    home = Path(kovac_env["KOVAC_HOME"])
    home.mkdir(parents=True)
    (home / "registry.json").write_text("{oops", encoding="utf-8")
    code, out, err = run(["list"], kovac_env)
    assert code == 11 and out == ""
    assert err.startswith(f"kovac: error: Registry {home / 'registry.json'} is not valid JSON (")
    assert err.endswith("  hint: Fix or move the file, then re-run.\n")


def test_list_bad_config_exit_14(kovac_env):
    home = Path(kovac_env["KOVAC_HOME"])
    home.mkdir(parents=True)
    (home / "config.toml").write_text("x = \n", encoding="utf-8")
    assert run(["list"], kovac_env)[0] == 14


def test_unreadable_config_shows_the_single_quote_hint(kovac_env):
    home = Path(kovac_env["KOVAC_HOME"])
    home.mkdir(parents=True)
    (home / "config.toml").write_text('stubs_dir = "C:\\Users\\Example\\stubs"\n', encoding="utf-8")
    code, out, err = run(["list"], kovac_env)
    assert (code, out) == (14, "")
    assert err.endswith("  hint: On Windows, put folder paths in single quotes, for example stubs_dir = 'D:\\stubs'.\n")


def test_list_config_warning_goes_to_stderr(kovac_env):
    home = Path(kovac_env["KOVAC_HOME"])
    home.mkdir(parents=True)
    (home / "config.toml").write_text('colour = "x"\n', encoding="utf-8")
    code, out, err = run(["list"], kovac_env)
    assert code == 0
    assert err == f'kovac: warning: {home / "config.toml"} has an unknown key "colour"; it is ignored.\n'


def test_list_broken_rules_file_exit_10_only_when_filtering(kovac_env, tmp_path):
    bad = tmp_path / "rules.toml"
    bad.write_text("nope = \n", encoding="utf-8")
    env = {**kovac_env, "KOVAC_RULES_FILE": str(bad)}
    assert run(["list"], env)[0] == 0
    assert run(["list", "--origin", "c"], env)[0] == 10


# --- check: human text ---------------------------------------------------------------

TAKEN = {
    "info": {"version": "0.0.3"},
    "ownership": {"organization": None, "roles": [{"role": "Owner", "user": "demo-owner"}]},
    "releases": {"0.0.3": [{"upload_time_iso_8601": "2026-03-01T00:00:09.000000Z"}]},
}


def test_check_available_without_token(kovac_env):
    http = FakeHttp().add("GET", PYPI.format("demo-tool"), response(404))
    code, out, err = run(["check", "demo-tool"], kovac_env, http)
    assert code == 0 and err == ""
    assert out.split("\n") == [
        "PyPI:   available — not found on PyPI",
        CAVEAT,
        "GitHub: not checked (GITHUB_TOKEN not set)",
        "  To check GitHub too, set GITHUB_TOKEN to a fine-grained token with read access to ShadowStrike-CTF.",
        "",
    ]
    assert [c.url for c in http.calls] == [PYPI.format("demo-tool")]


def test_check_token_hint_names_the_org_in_use(kovac_env):
    http = FakeHttp().add("GET", PYPI.format("demo-tool"), response(404))
    code, out, _ = run(["check", "demo-tool", "--org", "Example-Org"], kovac_env, http)
    assert code == 0
    assert out.split("\n")[3] == "  To check GitHub too, set GITHUB_TOKEN to a fine-grained token with read access to Example-Org."


def test_check_ok_has_no_result_line(kovac_env):
    http = _with_github(FakeHttp().add("GET", PYPI.format("demo-tool"), response(404)), response(404))
    code, out, _ = run(["check", "demo-tool"], _token_env(kovac_env), http)
    assert code == 0
    assert "Result:" not in out
    assert "To check GitHub too" not in out


def test_check_taken_exit_4(kovac_env):
    http = FakeHttp().add("GET", PYPI.format("demo-tool"), response(200, TAKEN))
    code, out, _ = run(["check", "demo-tool"], kovac_env, http)
    assert code == 4
    assert out.split("\n")[0] == "PyPI:   taken — owners: demo-owner (Owner); latest 0.0.3, last upload 2026-03-01"
    assert out.split("\n")[-2:] == ["Result: taken on PyPI (exit 4)", ""]


def test_check_pypi_unknown_exit_7(kovac_env):
    http = FakeHttp().add("GET", PYPI.format("demo-tool"), TransportError("timed out"))
    code, out, _ = run(["check", "demo-tool"], kovac_env, http)
    assert code == 7
    assert out.split("\n")[0] == "PyPI:   unknown — timed out"
    assert out.split("\n")[-2:] == ["Result: could not reach PyPI (exit 7)", ""]


def _with_github(http, repo_answer, commits_answer=None, owner="Example-Org", repo="demo-tool"):
    http.add("GET", f"{GH}/users/{owner}", response(200, {"type": "Organization"}))
    http.add("GET", f"{GH}/repos/{owner}/{repo}", repo_answer)
    if commits_answer is not None:
        http.add("GET", f"{GH}/repos/{owner}/{repo}/commits?per_page=1", commits_answer)
    return http


def _token_env(kovac_env):
    return {**kovac_env, "GITHUB_TOKEN": "tok-123456", "KOVAC_GITHUB_ORG": "Example-Org"}


def test_check_with_token_name_free(kovac_env):
    http = _with_github(FakeHttp().add("GET", PYPI.format("demo-tool"), response(404)), response(404))
    code, out, _ = run(["check", "demo-tool"], _token_env(kovac_env), http)
    assert code == 0
    assert out.split("\n")[2] == "GitHub: Example-Org/demo-tool — name free"
    assert http.calls[-1].headers["Authorization"] == "Bearer tok-123456"


def test_check_repo_exists_exit_5(kovac_env):
    http = _with_github(
        FakeHttp().add("GET", PYPI.format("demo-tool"), response(404)),
        response(200, {"html_url": "https://github.com/Example-Org/demo-tool"}),
        response(200, [{}]),
    )
    code, out, _ = run(["check", "demo-tool"], _token_env(kovac_env), http)
    assert code == 5
    assert out.split("\n")[2] == "GitHub: Example-Org/demo-tool — exists (https://github.com/Example-Org/demo-tool)"
    assert out.split("\n")[3:] == ["Result: GitHub repository exists (exit 5)", ""]


def test_check_repo_exists_empty_exit_5(kovac_env):
    http = _with_github(FakeHttp().add("GET", PYPI.format("demo-tool"), response(404)), response(200, {}), response(409))
    code, out, _ = run(["check", "demo-tool"], _token_env(kovac_env), http)
    assert code == 5
    assert out.split("\n")[2] == "GitHub: Example-Org/demo-tool — exists but is empty"
    assert out.split("\n")[3:] == ["Result: GitHub repository exists (exit 5)", ""]


def test_check_repo_flag_and_org_flag(kovac_env):
    http = _with_github(FakeHttp().add("GET", PYPI.format("demo-tool"), response(404)), response(404), owner="Other-Org", repo="other-name")
    code, out, _ = run(["check", "demo-tool", "-r", "other-name", "--org", "Other-Org"], _token_env(kovac_env), http)
    assert code == 0
    assert out.split("\n")[2] == "GitHub: Other-Org/other-name — name free"


def test_check_bad_token_exit_6(kovac_env):
    http = FakeHttp().add("GET", PYPI.format("demo-tool"), response(404)).add("GET", f"{GH}/users/Example-Org", response(401))
    code, out, _ = run(["check", "demo-tool"], _token_env(kovac_env), http)
    assert code == 6
    assert out.split("\n")[2] == "GitHub: unknown — GitHub rejected the token (401)."
    assert out.split("\n")[3:] == ["Result: GitHub rejected the token (exit 6)", ""]


def test_check_github_network_exit_7(kovac_env):
    http = FakeHttp().add("GET", PYPI.format("demo-tool"), response(404)).add("GET", f"{GH}/users/Example-Org", TransportError("refused"))
    code, out, _ = run(["check", "demo-tool"], _token_env(kovac_env), http)
    assert code == 7
    assert out.split("\n")[-2:] == ["Result: could not reach GitHub (exit 7)", ""]


def test_check_both_unreachable_exit_7(kovac_env):
    http = FakeHttp().add("GET", PYPI.format("demo-tool"), TransportError("timed out"))
    http.add("GET", f"{GH}/users/Example-Org", TransportError("refused"))
    code, out, _ = run(["check", "demo-tool"], _token_env(kovac_env), http)
    assert code == 7
    assert out.split("\n")[-2:] == ["Result: could not reach PyPI or GitHub (exit 7)", ""]


def test_check_github_api_error_exit_8(kovac_env):
    http = FakeHttp().add("GET", PYPI.format("demo-tool"), response(404)).add("GET", f"{GH}/users/Example-Org", response(500))
    code, out, _ = run(["check", "demo-tool"], _token_env(kovac_env), http)
    assert code == 8
    assert out.split("\n")[-2:] == ["Result: GitHub API error (exit 8)", ""]


def test_check_taken_wins_over_repo_exists(kovac_env):
    http = _with_github(FakeHttp().add("GET", PYPI.format("demo-tool"), response(200, TAKEN)), response(200, {}), response(200, [{}]))
    code, out, _ = run(["check", "demo-tool"], _token_env(kovac_env), http)
    assert code == 4
    assert out.split("\n")[-2:] == ["Result: taken on PyPI (exit 4)", ""]


def test_check_invalid_slug_exit_3(kovac_env):
    code, out, err = run(["check", "Bad_Name"], kovac_env)
    assert code == 3 and out == ""
    assert err == (
        "kovac: error: Package name: Use lowercase letters, digits and single hyphens; "
        "start with a letter (e.g. canalis, kovac-tools).\n"
    )


def test_check_invalid_repo_exit_3(kovac_env):
    # "--repo -bad" would be read as an unknown option (exit 2); "=" passes the value.
    code, _, err = run(["check", "demo-tool", "--repo=-bad"], kovac_env)
    assert code == 3
    assert err == "kovac: error: Repository name: Use lowercase letters, digits and hyphens; no leading/trailing hyphen.\n"


def test_check_stdlib_name_warns_and_continues(kovac_env):
    http = FakeHttp().add("GET", PYPI.format("json"), response(200, TAKEN))
    code, _, err = run(["check", "json"], kovac_env, http)
    assert code == 4
    assert err == 'kovac: warning: ⚠ "json" shadows a Python standard-library module.\n'


# --- check --json ----------------------------------------------------------------------

def test_check_json_available(kovac_env):
    http = FakeHttp().add("GET", PYPI.format("demo-tool"), response(404))
    code, out, err = run(["check", "demo-tool", "--json"], kovac_env, http)
    assert code == 0 and err == ""
    assert json.loads(out) == {
        "slug": "demo-tool",
        "pypi": {"state": "available_unconfirmed", "owners": [], "organization": None, "latest_version": None, "last_upload": None},
        "github": {"state": "not_checked", "url": None},
    }


def test_check_json_taken_still_prints_json(kovac_env):
    http = FakeHttp().add("GET", PYPI.format("demo-tool"), response(200, TAKEN))
    code, out, _ = run(["check", "demo-tool", "--json"], kovac_env, http)
    data = json.loads(out)
    assert code == 4
    assert data["pypi"]["state"] == "taken"
    assert data["pypi"]["owners"] == [{"name": "demo-owner", "role": "Owner"}]


@pytest.mark.parametrize(("answers", "state"), [((response(404),), "absent"), ((response(200, {}), response(409)), "exists_empty")])
def test_check_json_github_states(kovac_env, answers, state):
    http = _with_github(FakeHttp().add("GET", PYPI.format("demo-tool"), response(404)), *answers)
    out = run(["check", "demo-tool", "--json"], _token_env(kovac_env), http)[1]
    assert json.loads(out)["github"]["state"] == state


# --- safety ---------------------------------------------------------------------------

def test_token_never_printed(kovac_env):
    env = {**_token_env(kovac_env), "GITHUB_TOKEN": "secret-value-91ab"}
    http = FakeHttp().add("GET", PYPI.format("demo-tool"), response(404)).add("GET", f"{GH}/users/Example-Org", response(403, {"message": "nope"}))
    for flags in ([], ["--json"], ["--verbose"]):
        _, out, err = run(["check", "demo-tool", *flags], env, http)
        assert "secret-value-91ab" not in out + err


def test_verbose_prints_method_and_url(kovac_env, monkeypatch):
    calls = []

    class Opener:
        def open(self, req, timeout):
            calls.append(req.full_url)
            raise __import__("urllib.error").error.URLError("offline")

    import kovac.core.http as http_module

    monkeypatch.setattr(http_module.urllib.request, "build_opener", lambda *a: Opener())
    out, err = io.StringIO(), io.StringIO()
    code = main(["check", "demo-tool", "--verbose"], env=kovac_env, out=out, err=err)
    assert code == 7
    assert err.getvalue() == "  GET https://pypi.org/pypi/demo-tool/json\n"


def test_internal_error_exit_1(kovac_env, monkeypatch):
    import kovac.cli.main as cli

    monkeypatch.setattr(cli, "_cmd_version", lambda *a: 1 / 0)
    code, _, err = run(["version"], kovac_env)
    assert code == 1
    assert err == (
        "kovac: error: Unexpected error: ZeroDivisionError: division by zero\n"
        "  hint: Please report this with the output of --verbose.\n"
    )


def test_ctrl_c_exit_130(kovac_env, monkeypatch):
    import kovac.cli.main as cli

    def interrupt(*a):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_cmd_version", interrupt)
    code, _, err = run(["version"], kovac_env)
    assert code == 130
    assert err == "kovac: error: Aborted — nothing further was changed.\n"


def test_colour_only_when_wanted(kovac_env):
    class Tty(io.StringIO):
        def isatty(self):
            return True

    for argv, env, coloured in ((["check", "Bad"], kovac_env, True), (["--no-color", "check", "Bad"], kovac_env, False), (["check", "Bad"], {**kovac_env, "NO_COLOR": "1"}, False)):
        err = Tty()
        main(argv, env=env, http=FakeHttp(), out=io.StringIO(), err=err)
        assert ("\033[31m" in err.getvalue()) is coloured


# --- entry points ------------------------------------------------------------------------

def test_console_script_entry_point():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["scripts"] == {"kovac": "kovac.cli.main:main"}
    assert data["project"]["version"] == "1.0.0"


def test_python_dash_m(kovac_env):
    env = with_process_basics({**kovac_env, "PYTHONPATH": str(ROOT / "src")})
    result = subprocess.run([sys.executable, "-m", "kovac", "version"], capture_output=True, text=True, env=env, check=False)
    assert result.returncode == 0
    assert VERSION_LINES.fullmatch(result.stdout), result.stdout


def test_output_stays_in_order_when_piped(kovac_env, tmp_path):
    """stdout and stderr into one pipe, with Python's default buffering: the lines
    come out in the order kovac printed them."""
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    env = with_process_basics(
        {**kovac_env, "PYTHONPATH": str(ROOT / "src"), "KOVAC_HANDOVER_DIR": str(tmp_path / "handovers")})
    assert "PYTHONUNBUFFERED" not in env
    result = subprocess.run(
        [sys.executable, "-m", "kovac", "inventory", "--stubs-dir", str(stubs), "--scan-root", str(tmp_path / "nowhere")],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, check=False,
    )
    assert result.returncode == 0
    lines = result.stdout.decode("utf-8").splitlines()
    first = next(n for n, line in enumerate(lines) if line.startswith("Stubs folder:"))
    warning = next(n for n, line in enumerate(lines) if line.startswith("kovac: warning: Scan root"))
    assert first < warning
    assert lines[warning - 1].startswith("Scan roots:")
