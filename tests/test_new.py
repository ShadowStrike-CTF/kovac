# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""``kovac new`` end to end: real git, fake HTTP, a made-up internal-marker list."""

from __future__ import annotations

import datetime
import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest
from conftest import TEST_GIT_EMAIL, TEST_GIT_NAME, needs_sydney_zone, sealed_git_env
from fakes import MADE_UP_MARKER, FakeHttp, ScriptedPrompter, response
from test_template import EARLIER, REAL_STUBS

from kovac.cli.main import main
from kovac.core import handover
from kovac.core import template as tpl
from kovac.core.git import GitRunner
from kovac.core.http import TransportError
from kovac.core.new import SUBJECT
from kovac.core.registry import Registry

PYPI = "https://pypi.org/pypi/{}/json"
GH = "https://api.github.com"
CLOCK = datetime.datetime(2026, 12, 3, 1, 2, 3, tzinfo=datetime.UTC)
#: The guide's file-name stamp for CLOCK, from kovac's own time function: Sydney time
#: where the zone data exists, otherwise this machine's local time.
STAMP = handover.sydney_time(CLOCK).stamp
MODEL = "Example Model 1"
TOKEN = "made-up-token-5f2c9a"
SIX = [
    ".github/workflows/publish.yml", ".gitignore", "LICENSE", "README.md", "pyproject.toml",
    "src/exampletool/__init__.py",
]


# --- set-up --------------------------------------------------------------------------

def fake_builder(stub: Path, outdir: Path) -> Path:
    """Builds an sdist-shaped archive of the stub's files (without .git)."""
    name = outdir / "stub-0.0.1.tar.gz"
    with tarfile.open(name, "w:gz") as tar:
        for path in sorted(stub.rglob("*")):
            rel = path.relative_to(stub)
            if rel.parts[0] == ".git" or not path.is_file():
                continue
            tar.add(path, arcname=f"stub-0.0.1/{rel.as_posix()}")
    return name


def no_builder(stub: Path, outdir: Path) -> None:
    return None


def run(argv, env, http=None, answers=(), **extras):
    out, err = io.StringIO(), io.StringIO()
    prompter = ScriptedPrompter(list(answers))
    extras.setdefault("sdist_builder", fake_builder)
    extras.setdefault("clock", lambda: CLOCK)
    code = main(argv, env=env, http=http or pypi_free(), out=out, err=err, prompter=prompter, **extras)
    return code, out.getvalue(), err.getvalue(), prompter


def pypi_free(slug="exampletool", http=None):
    return (http or FakeHttp()).add("GET", PYPI.format(slug), response(404))


FLAGS = ["new", "exampletool", "-d", "Example Tool", "-t", "2", "-g", "c", "-x", "reserved", "-r", "exampletool", "-y"]


def stub_dir(env, repo="exampletool") -> Path:
    return Path(env["KOVAC_WORKSPACE"]) / repo


def guides(env) -> list[Path]:
    folder = Path(env["KOVAC_HANDOVER_DIR"])
    return sorted(folder.glob("*.md")) if folder.is_dir() else []


def git(env) -> GitRunner:
    return GitRunner(env)


# --- a prepared run (the default) ----------------------------------------------------

@needs_sydney_zone
def test_hg01_prepare_run_end_to_end(env):
    http = pypi_free()
    code, out, err, prompter = run(FLAGS, env, http, answers=[True])
    assert code == 0, err
    stub = stub_dir(env)
    runner = git(env)
    assert runner.ls_files(stub) == SIX
    assert (stub / ".git" / "kovac-stub").read_text(encoding="utf-8") == "exampletool\n"
    message = runner.run(["log", "-1", "--format=%B"], stub).stdout
    assert message == f"chore: initial stub — Example Tool namespace secured\n\nCo-Authored-By: Digger ({MODEL}) <noreply@anthropic.com>\n\n"
    assert runner.run(["log", "-1", "--format=%an <%ae>"], stub).stdout.strip() == f"{TEST_GIT_NAME} <{TEST_GIT_EMAIL}>"
    assert runner.tag_target(stub, "v0.0.1") is None
    assert runner.remote_url(stub) is None

    # Only PyPI was asked; no token, so no GitHub call at all.
    assert [c.url for c in http.calls] == [PYPI.format("exampletool")]

    record = Registry.at_home(Path(env["KOVAC_HOME"])).get("exampletool")
    assert (record.display_name, record.tier, record.origin, record.owner, record.public_text) == (
        "Example Tool", 2, "c", "strategos", "reserved")
    assert record.version == "0.0.1" and record.last_tag is None
    assert record.local_path == str(stub)
    assert record.pending == ["github_repo", "pypi_environment", "push", "trusted_publisher", "tag"]
    assert record.history[-1].action == "new" and record.history[-1].commit == runner.head(stub)
    assert record.created_at == "2026-12-03T01:02:03Z"
    assert not (Path(env["KOVAC_HOME"]) / "runs" / "exampletool.new.json").exists()

    lines = out.rstrip("\n").split("\n")
    assert "  ✔ Initial commit" in lines and "  ✔ Record in registry" in lines
    assert lines[-8] == "kovac — scaffold PREPARED: Example Tool (pending: create the GitHub repository, create the pypi environment, push to GitHub, add the trusted publisher on PyPI, push the tag)"
    [guide] = guides(env)
    assert guide.name == "exampletool.new.20261203-120203.md"
    assert lines[-1] == f"  Handover: {guide}"

    text = guide.read_text(encoding="utf-8")
    assert text.startswith(
        "# Example Tool stub — handover (new, PREPARED)\n"
        "exampletool · version 0.0.1 · template 1.0.16 · kovac 1.0.0 · 2026-12-03 12:02 Sydney time\n"
        "Internal only. Never commit this file.\n"
    )
    for rel in SIX:
        digest = hashlib.sha256((stub / rel).read_bytes()).hexdigest()
        assert f"| {rel} | {digest} |" in text
    assert ".git/" not in text.split("## Files")[1].split("## Checks run")[0]
    order = [text.index(f"### {n}. ") for n in range(1, 8)]
    assert order == sorted(order)
    titles = [line.split(". ", 1)[1] for line in text.split("\n") if line.startswith("### ")]
    assert titles == [
        "Create the GitHub repository", 'Create the "pypi" environment', "Push the initial commit",
        "Check the name on PyPI", "Add the pending publisher on PyPI", "Tag v0.0.1 to publish",
        "Check the release from outside the repository",
    ]
    assert "It must show 404 Not Found. Screenshot it. If it shows a project, stop." in text
    assert "python -m pip download exampletool==0.0.1 --no-deps -d exampletool_check" in text
    assert f"cd '{stub}'\ngit -c tag.gpgSign=false tag v0.0.1\ngit push origin v0.0.1\n" in text
    assert "\ngit tag v0.0.1\n" not in text
    assert f"| Initial commit | commit {runner.head(stub)}; git ls-files lists exactly the 6 rendered files |" in text
    assert "- Placeholder check: `git grep -n -w -E \"PACKAGENAME|DISPLAYNAME|REPONAME|ONELINER|YEAR\"` → none" in text
    assert text.endswith("\n") and "\r\n" not in text


def test_c2_is_asked_even_with_yes(env):
    code, _, _, prompter = run(FLAGS, env, answers=[True])
    assert code == 0
    assert prompter.prompts == [
        "Example Tool has origin c, but Tier 2 is Strategos Pty Ltd. Has the IP been assigned to "
        "Strategos Pty Ltd in writing? [y/N]: "
    ]


def test_c2_no_exit_3_nothing_written(env):
    code, out, err, _ = run(FLAGS, env, answers=[False])
    assert code == 3
    assert err.startswith("kovac: error: Example Tool has origin c; a Tier 2 stub needs the IP assigned to Strategos Pty Ltd in writing first.")
    assert not stub_dir(env).exists() and guides(env) == []


def test_wizard_order_and_exact_prompts(env):
    answers = ["exampletool", "Example Tool", "3", "4", "", "", True]
    code, out, err, prompter = run(["new"], env, answers=answers)
    assert code == 0, err
    assert prompter.prompts == [
        "PyPI package name (lowercase, hyphens allowed): ",
        "Display name (e.g. Canalis): ",
        "Tier:\n  1) Suite\n  2) SA Tools\n  3) CTF Line\n  4) Personal\nChoose 1-4: ",
        "Origin:\n  1) d\n  2) sa\n  3) m\n  4) c\n  5) infra  — patch-wide infrastructure\nChoose 1-5: ",
        'Public text:\n  1) walled   — "ShadowStrike tool. Coming soon."\n  2) reserved — "Reserved name — Example Tool. by ShadowStrike." (a name with no concept yet)\nChoose 1-2 [1]: ',
        "GitHub repository name [exampletool]: ",
        "Proceed? [y/N]: ",
    ]
    assert out.split("\n")[:11] == [
        "Internal-marker list: 1 string loaded.",
        "About to scaffold:",
        "  Package   : exampletool  (import exampletool)",
        "  Display   : Example Tool",
        "  Version   : v0.0.1",
        "  Tier      : Tier 3 (ShadowStrike), origin c",
        "  Public    : ShadowStrike tool. Coming soon.",
        "  GitHub    : github.com/ShadowStrike-CTF/exampletool",
        f"  Local     : {stub_dir(env)} (from the KOVAC_WORKSPACE variable)",
        "  PyPI      : available — not found on PyPI",
        "  Repo      : not checked (GITHUB_TOKEN not set)",
    ]
    record = Registry.at_home(Path(env["KOVAC_HOME"])).get("exampletool")
    assert (record.public_text, record.owner) == ("walled", "shadowstrike")


def test_wizard_reasks_after_each_error(env):
    answers = ["Bad_Name", "exampletool", "", "Example Tool", "5", "2", "9", "c", True, "oneliner", "1", "-bad-", "", True]
    code, out, err, prompter = run(["new"], env, answers=answers)
    assert code == 0, err
    errors = [line for line in out.split("\n") if line.startswith("  ✘ ")]
    assert errors == [
        "  ✘ Use lowercase letters, digits and single hyphens; start with a letter (e.g. canalis, kovac-tools).",
        "  ✘ Display name is required.",
        "  ✘ Tier 5 (Community) does not use this template.",
        "  ✘ Choose 1–5.",
        "  ✘ kovac never writes a one-liner. Make the stub walled; when the tool is released, its own release sets the sentence and kovac record-text records it.",
        "  ✘ Use lowercase letters, digits and hyphens; no leading/trailing hyphen.",
    ]


def test_invalid_flag_is_reasked_in_wizard_mode(env):
    code, out, _, prompter = run(["new", "exampletool", "-d", "Bad|Name", "-t", "4", "-g", "m", "-y"], env, answers=["Example Tool", "", ""])
    assert code == 0
    assert out.startswith("Internal-marker list: 1 string loaded.\n  ✘ Display name may contain letters")
    assert prompter.prompts[0] == "Display name (e.g. Canalis): "


PROMPT_REPO = "GitHub repository name [exampletool]: "
#: The four answers that, given together as flags, leave only the repository name.
FOUR_FLAGS = {"-d": "Example Tool", "-t": "2", "-g": "c", "-x": "reserved"}


def test_the_repository_name_is_not_asked_when_the_other_answers_are_flags(env):
    argv = ["new", "exampletool", *(part for pair in FOUR_FLAGS.items() for part in pair)]
    code, out, err, prompter = run(argv, env, answers=[True, True])
    assert code == 0, err
    assert PROMPT_REPO not in prompter.prompts and prompter.prompts[-1] == "Proceed? [y/N]: "
    assert "  GitHub    : github.com/ShadowStrike-CTF/exampletool" in out.split("\n")
    assert Registry.at_home(Path(env["KOVAC_HOME"])).get("exampletool").repo == "exampletool"


@pytest.mark.parametrize(("missing", "typed"), [("-d", "Example Tool"), ("-t", "2"), ("-g", "4"), ("-x", "2")])
def test_the_repository_name_is_still_asked_when_one_flag_is_missing(env, missing, typed):
    argv = ["new", "exampletool", "-y", *(part for pair in FOUR_FLAGS.items() if pair[0] != missing for part in pair)]
    answers = [True, typed, "other-repo"] if missing == "-x" else [typed, True, "other-repo"]
    code, _, err, prompter = run(argv, env, answers=answers)
    assert code == 0, err
    assert prompter.prompts[-1] == PROMPT_REPO
    assert Registry.at_home(Path(env["KOVAC_HOME"])).get("exampletool").repo == "other-repo"


def test_stdlib_name_warns_and_asks(env):
    http = pypi_free("json")
    code, out, _, prompter = run(["new", "json", "-d", "Example Tool", "-t", "4", "-g", "m", "-x", "walled", "-r", "json"], env, http, answers=[True, True])
    assert code == 0
    assert '⚠ "json" shadows a Python standard-library module.' in out
    assert prompter.prompts[0] == "Continue with this name? [y/N]: "


# --- where the stub is made: the same folder inventory reads -------------------------

def _folder_env(env, tmp_path, monkeypatch, config: dict[str, Path] | None = None, workspace_var: bool = False):
    """``env`` with the stubs-folder settings chosen by the test, run from a made-up
    current folder. Returns the env and the current folder."""
    here = tmp_path / "terminal"
    here.mkdir()
    monkeypatch.chdir(here)
    env = dict(env)
    if not workspace_var:
        del env["KOVAC_WORKSPACE"]
    lines = [f"{key} = '{value.as_posix()}'" for key, value in (config or {}).items()]
    (Path(env["KOVAC_HOME"]) / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return env, here


def _local_line(out: str) -> str:
    lines = out.split("\n")
    assert not any(line.startswith("  Folder") for line in lines)
    return next(line for line in lines if line.startswith("  Local     : "))


def test_new_makes_the_stub_in_stubs_dir_and_inventory_lists_it(env, tmp_path, monkeypatch):
    stubs = tmp_path / "made_up_stubs"
    stubs.mkdir()
    env, here = _folder_env(env, tmp_path, monkeypatch, {"stubs_dir": stubs})
    code, out, err, _ = run(FLAGS, env, answers=[True])
    assert code == 0, err
    config = Path(env["KOVAC_HOME"]).resolve() / "config.toml"
    assert _local_line(out) == f"  Local     : {stubs.resolve() / 'exampletool'} (from stubs_dir in {config})"
    assert (stubs / "exampletool" / ".git" / "kovac-stub").is_file()
    assert not (here / "exampletool").exists()
    listed = io.StringIO()
    assert main(["inventory"], env=env, http=FakeHttp(), out=listed, err=io.StringIO(), clock=lambda: CLOCK) == 0
    lines = listed.getvalue().split("\n")
    made = lines.index("Made by kovac (1)")
    assert lines[made + 2].startswith("  exampletool ")


def test_new_prefers_stubs_dir_to_the_workspace_variable(env, tmp_path, monkeypatch):
    stubs = tmp_path / "made_up_stubs"
    env, _ = _folder_env(env, tmp_path, monkeypatch, {"stubs_dir": stubs}, workspace_var=True)
    code, out, err, _ = run(FLAGS, env, answers=[True])
    assert code == 0, err
    assert (stubs / "exampletool").is_dir()
    assert not stub_dir(env).exists()


def test_new_workspace_flag_wins_over_stubs_dir(env, tmp_path, monkeypatch):
    stubs, chosen = tmp_path / "made_up_stubs", tmp_path / "chosen"
    env, _ = _folder_env(env, tmp_path, monkeypatch, {"stubs_dir": stubs})
    code, out, err, _ = run(FLAGS + ["--workspace", str(chosen)], env, answers=[True])
    assert code == 0, err
    assert _local_line(out) == f"  Local     : {chosen.resolve() / 'exampletool'} (from --workspace)"
    assert (chosen / "exampletool").is_dir() and not (stubs / "exampletool").exists()


def test_new_names_the_workspace_variable(env, tmp_path, monkeypatch):
    env, _ = _folder_env(env, tmp_path, monkeypatch, workspace_var=True)
    code, out, err, _ = run(FLAGS, env, answers=[True])
    assert code == 0, err
    workspace = Path(env["KOVAC_WORKSPACE"]).resolve()
    assert _local_line(out) == f"  Local     : {workspace / 'exampletool'} (from the KOVAC_WORKSPACE variable)"
    assert stub_dir(env).is_dir()


def test_new_names_the_workspace_setting(env, tmp_path, monkeypatch):
    workspace = tmp_path / "made_up_workspace"
    env, _ = _folder_env(env, tmp_path, monkeypatch, {"workspace": workspace})
    code, out, err, _ = run(FLAGS, env, answers=[True])
    assert code == 0, err
    config = Path(env["KOVAC_HOME"]).resolve() / "config.toml"
    assert _local_line(out) == f"  Local     : {workspace.resolve() / 'exampletool'} (from workspace in {config})"
    assert (workspace / "exampletool").is_dir()


def test_new_with_no_folder_set_says_it_uses_the_current_folder(env, tmp_path, monkeypatch):
    env, here = _folder_env(env, tmp_path, monkeypatch)
    code, out, err, _ = run(FLAGS, env, answers=[True])
    assert code == 0, err
    assert _local_line(out) == f"  Local     : {here.resolve() / 'exampletool'} (the current folder: no stubs_dir or workspace is set)"
    assert (here / "exampletool").is_dir()


# --- --no-input, --yes and refusals before anything is written -----------------------

def test_no_input_missing_field_exit_3(env):
    code, out, err, _ = run(["new", "exampletool", "--no-input"], env)
    assert code == 3
    assert err == "kovac: error: Display name is required (missing flag --display and --no-input is set).\n"
    assert not stub_dir(env).exists()


def test_no_input_invalid_flag_exit_3(env):
    code, _, err, _ = run(["new", "exampletool", "-d", "Example Tool", "-t", "5", "-g", "m", "--no-input", "-y"], env)
    assert code == 3
    assert err == "kovac: error: Tier: Tier 5 (Community) does not use this template.\n"


def test_no_input_without_yes_is_aborted_130(env):
    code, out, err, _ = run(["new", "exampletool", "-d", "Example Tool", "-t", "4", "-g", "m", "--no-input"], env)
    assert code == 130
    assert err == "kovac: error: Aborted — nothing further was changed.\n"
    assert not stub_dir(env).exists() and guides(env) == []


def test_no_input_c2_exit_3(env):
    code, _, err, _ = run(FLAGS + ["--no-input"], env)
    assert code == 3 and "in writing first." in err


def test_proceed_declined_130(env):
    code, _, _, _ = run(["new", "exampletool", "-d", "Example Tool", "-t", "4", "-g", "m", "-x", "walled", "-r", "exampletool"], env, answers=[False])
    assert code == 130 and not stub_dir(env).exists()


def test_ctrl_c_in_the_wizard_130(env):
    code, _, err, _ = run(["new"], env, answers=["exampletool", KeyboardInterrupt()])
    assert code == 130 and err == "kovac: error: Aborted — nothing further was changed.\n"
    assert not stub_dir(env).exists()


@pytest.mark.parametrize(("origin", "tier"), [("d", "3"), ("sa", "4"), ("infra", "3")])
def test_br07_origin_and_tier_refused_exit_3(env, origin, tier):
    code, _, err, _ = run(["new", "exampletool", "-d", "Example Tool", "-t", tier, "-g", origin, "-y"], env)
    assert code == 3
    assert err == (
        f"kovac: error: A {origin} tool is Strategos by the origin rule, so Tier {tier} (ShadowStrike) "
        "is not allowed. Use Tier 1 or 2, or have the brand rules changed first.\n"
    )
    assert not stub_dir(env).exists()


def test_unknown_origin_flag_exit_2(env):
    code, _, err, _ = run(["new", "exampletool", "-g", "zz"], env)
    assert code == 2 and "argument --origin/-g: invalid choice: 'zz' (choose from c, m, d, sa, infra)" in err


def test_full_and_prepare_only_together_exit_2(env):
    code, _, err, _ = run(["new", "exampletool", "--full", "--prepare-only"], env)
    assert code == 2 and "not allowed with argument" in err


def test_resume_needs_a_slug_exit_2(env):
    assert run(["new", "--resume"], env)[0] == 2


def test_resume_without_journal_exit_13(env):
    code, _, err, _ = run(["new", "exampletool", "--resume"], env)
    assert code == 13 and err == 'kovac: error: No unfinished run to resume for "exampletool".\n'


@pytest.mark.parametrize("command", [["new", "exampletool"]])
def test_mk_missing_marker_list_exit_14_before_anything(env, command):
    (Path(env["KOVAC_HOME"]) / "internal_markers.txt").unlink()
    http = FakeHttp()
    code, out, err, _ = run(command, env, http)
    assert code == 14 and out == ""
    assert err.startswith(f"kovac: error: The internal-marker list {Path(env['KOVAC_HOME']) / 'internal_markers.txt'} is missing or empty")
    assert http.calls == []


def _last_message(env) -> str:
    return git(env).run(["log", "-1", "--format=%B"], stub_dir(env)).stdout


def _set_trailer_variable(env, value) -> None:
    env.pop("KOVAC_TRAILER_MODEL", None)
    if value is not None:
        env["KOVAC_TRAILER_MODEL"] = value


@pytest.mark.parametrize("value", [None, "", "  "], ids=["unset", "empty", "blank"])
def test_no_trailer_is_written_when_no_model_is_set(env, value):
    _set_trailer_variable(env, value)
    code, _, err, _ = run(FLAGS, env, answers=[True])
    assert (code, err) == (0, "")
    assert _last_message(env).rstrip("\n") == "chore: initial stub — Example Tool namespace secured"


def test_one_trailer_is_written_when_a_model_is_set_for_the_run(env):
    _set_trailer_variable(env, " Example Model 2 ")
    code, _, err, _ = run(FLAGS, env, answers=[True])
    assert (code, err) == (0, "")
    assert _last_message(env).count("Co-Authored-By:") == 1
    assert "(Example Model 2)" in _last_message(env)


def test_a_model_in_the_config_file_writes_no_trailer_and_warns_once(env):
    _set_trailer_variable(env, None)
    path = Path(env["KOVAC_HOME"]) / "config.toml"
    path.write_text("trailer_model = 'Example Model 1'\n", encoding="utf-8")
    code, _, err, _ = run(FLAGS, env, answers=[True])
    assert (code, err) == (0, (
        f"kovac: warning: trailer_model in {path} is not used any more. A commit names a model only when "
        "KOVAC_TRAILER_MODEL is set for that run.\n"
    ))
    assert "Co-Authored-By" not in _last_message(env)


@pytest.mark.parametrize(
    ("model", "reason"),
    [("Model <x>", "it contains <, > or a line break"),
     (f"Model {MADE_UP_MARKER.upper()}", "it contains internal-only text"),
     ("Model " + MADE_UP_MARKER.replace(" ", "  "), "it contains internal-only text")],
)
def test_mk_trailer_model_refused_exit_14(env, model, reason):
    env["KOVAC_TRAILER_MODEL"] = model
    code, _, err, _ = run(FLAGS, env)
    assert code == 14
    assert err.split("\n")[0] == f"kovac: error: The commit trailer model is not usable: {reason}."
    assert MADE_UP_MARKER.casefold() not in err.casefold()


def test_git_identity_missing_exit_9(env, tmp_path):
    env.update(sealed_git_env(tmp_path / "no_identity", identity=False))
    code, _, err, _ = run(FLAGS, env)
    assert code == 9 and err.startswith("kovac: error: git user.name / user.email are not set.")


def test_already_registered_exit_13(env):
    assert run(FLAGS, env, answers=[True])[0] == 0
    code, _, err, _ = run(FLAGS, env, answers=[True])
    assert code == 13
    assert err.split("\n")[:2] == [
        'kovac: error: "exampletool" is already scaffolded (registry).',
        '  hint: Use "kovac update exampletool".',
    ]


def test_mk_display_with_internal_text_exit_10(env):
    display = MADE_UP_MARKER.lower()
    code, out, err, _ = run(["new", "exampletool", "-d", display, "-t", "4", "-g", "m", "-y"], env, answers=["", ""])
    assert code == 10
    assert err.split("\n")[0] == "kovac: error: README.md line 1 contains internal-only text that must not be published."
    assert MADE_UP_MARKER.casefold() not in err.casefold()
    assert not stub_dir(env).exists()
    [guide] = guides(env)
    assert MADE_UP_MARKER.casefold() not in guide.read_text(encoding="utf-8").casefold()


# --- the checks before generating ----------------------------------------------------

def _taken():
    return FakeHttp().add("GET", PYPI.format("exampletool"), response(200, {
        "info": {"version": "0.0.3"},
        "ownership": {"roles": [{"role": "Owner", "user": "someone-else"}]},
        "releases": {"0.0.3": [{"upload_time_iso_8601": "2026-03-01T00:00:09.000000Z"}]},
    }))


def test_pypi_taken_exit_4_with_progress_and_failed_guide(env):
    code, out, err, _ = run(FLAGS, env, _taken(), answers=[True])
    assert code == 4
    lines = err.rstrip("\n").split("\n")
    assert lines[0] == 'kovac: error: "exampletool" is already on PyPI — owners: someone-else (Owner); latest 0.0.3, last upload 2026-03-01.'
    assert lines[2:] == [
        "Progress for exampletool (new):",
        "  ✘ PyPI check",
        "  · GitHub check (not started)",
        "  · Generate stub (not started)",
        "  · Sdist check (not started)",
        "  · Initial commit (not started)",
        "  · Record in registry (not started)",
        "Resume with:  kovac new exampletool --resume",
        f"  Handover: {guides(env)[0]}",
    ]
    assert "  PyPI      : taken — owners: someone-else (Owner); latest 0.0.3, last upload 2026-03-01" in out
    text = guides(env)[0].read_text(encoding="utf-8")
    assert text.startswith("# Example Tool stub — handover (new, FAILED)")
    assert "### 1. Fix the error, then resume" in text and "kovac new exampletool --resume" in text
    assert (Path(env["KOVAC_HOME"]) / "runs" / "exampletool.new.json").exists()
    assert not stub_dir(env).exists()


def test_pypi_taken_with_force_warns_and_continues(env):
    code, out, err, _ = run(FLAGS + ["--force"], env, _taken(), answers=[True])
    assert code == 0
    assert 'kovac: warning: Continuing although PyPI reports "exampletool" as taken (--force). Publishing will fail unless you own this project.' in err


def test_pypi_unknown_exit_7(env):
    http = FakeHttp().add("GET", PYPI.format("exampletool"), TransportError("timed out"))
    code, _, err, _ = run(FLAGS, env, http, answers=[True])
    assert code == 7
    assert err.startswith('kovac: error: Could not check PyPI for "exampletool": timed out.')


def _pypi_down():
    return FakeHttp().add("GET", PYPI.format("exampletool"), TransportError("timed out"))


def _journal(env) -> dict:
    path = Path(env["KOVAC_HOME"]) / "runs" / "exampletool.new.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_pypi_unknown_hint_says_how_to_resume_with_force(env):
    code, _, err, _ = run(FLAGS, env, _pypi_down(), answers=[True])
    assert code == 7
    assert err.split("\n")[1] == "  hint: Check your connection, or re-run with: kovac new exampletool --resume --force"


def test_pypi_unknown_in_a_dry_run_keeps_the_plain_hint(env):
    code, _, err, _ = run(FLAGS + ["-n"], env, _pypi_down(), answers=[True])
    assert code == 7
    assert err.split("\n")[1] == "  hint: Check your connection, or re-run with --force to skip the check."
    assert not (Path(env["KOVAC_HOME"]) / "runs" / "exampletool.new.json").exists()


UNREACHED_WARNING = (
    "kovac: warning: Continuing without a check (--force): PyPI could not be reached, "
    'so "exampletool" may be taken.'
)


def test_resume_with_force_goes_past_an_unknown_pypi_answer(env):
    assert run(FLAGS, env, _pypi_down(), answers=[True])[0] == 7
    code, out, err, _ = run(["new", "exampletool", "--resume", "--force"], env, _pypi_down())
    assert code == 0, err
    assert UNREACHED_WARNING in err.split("\n")
    assert (stub_dir(env) / ".git").is_dir()
    assert Registry.at_home(Path(env["KOVAC_HOME"])).get("exampletool") is not None


def test_resume_with_force_is_kept_for_the_next_resume(env):
    assert run(FLAGS, env, _pypi_down(), answers=[True])[0] == 7
    assert _journal(env)["inputs"]["force"] is False
    blocker = stub_dir(env) / "made-up-file.txt"
    blocker.parent.mkdir(parents=True)
    blocker.write_text("in the way\n", encoding="utf-8")
    code, _, err, _ = run(["new", "exampletool", "--resume", "--force"], env, _pypi_down())
    assert code == 13, err
    assert _journal(env)["inputs"]["force"] is True
    blocker.unlink()
    code, _, err, _ = run(["new", "exampletool", "--resume"], env, _pypi_down())
    assert code == 0, err


def _resume_line(err: str) -> str:
    [line] = [text for text in err.split("\n") if text.startswith("Resume with:  ")]
    return line


def test_pypi_unknown_resume_line_adds_force(env):
    code, _, err, _ = run(FLAGS, env, _pypi_down(), answers=[True])
    assert code == 7
    assert _resume_line(err) == "Resume with:  kovac new exampletool --resume --force"


def test_pypi_unknown_guide_resume_step_adds_force(env):
    assert run(FLAGS, env, _pypi_down(), answers=[True])[0] == 7
    text = guides(env)[0].read_text(encoding="utf-8")
    step = text.split("### 1. Fix the error, then resume", 1)[1].split("\n### ", 1)[0]
    assert "kovac new exampletool --resume --force" in step


def test_resume_line_after_pypi_unknown_gets_past_the_stop(env):
    code, _, err, _ = run(FLAGS, env, _pypi_down(), answers=[True])
    assert code == 7
    argv = _resume_line(err).removeprefix("Resume with:  ").split()[1:]
    code, _, err, _ = run(argv, env, _pypi_down())
    assert code == 0, err
    assert Registry.at_home(Path(env["KOVAC_HOME"])).get("exampletool") is not None


UNKNOWN_NOT_RUN = "  ↷ PyPI check (not run: PyPI could not be reached; --force)"
TAKEN_NOT_RUN = "  ↷ PyPI check (not run: PyPI shows the name as taken; --force)"


def test_forced_unknown_pypi_answer_is_shown_as_not_run(env):
    code, out, err, _ = run(FLAGS + ["--force"], env, _pypi_down(), answers=[True])
    assert code == 0, err
    assert UNKNOWN_NOT_RUN in out.split("\n")
    assert "✔ PyPI check" not in out
    assert UNREACHED_WARNING in err.split("\n")
    [guide] = guides(env)
    text = guide.read_text(encoding="utf-8")
    assert "- PyPI check — not run: PyPI could not be reached; --force\n" in text
    assert "| PyPI check |" not in text


def test_forced_taken_pypi_answer_is_shown_as_not_run(env):
    code, out, err, _ = run(FLAGS + ["--force"], env, _taken(), answers=[True])
    assert code == 0, err
    assert TAKEN_NOT_RUN in out.split("\n")
    assert "✔ PyPI check" not in out


def test_forced_unknown_pypi_answer_in_a_dry_run_is_shown_as_not_run(env):
    code, out, err, _ = run(FLAGS + ["--force", "-n"], env, _pypi_down(), answers=[True])
    assert code == 0, err
    assert UNKNOWN_NOT_RUN in out.split("\n")
    assert "✔ PyPI check" not in out


def test_resumed_forced_pypi_check_is_shown_as_not_run(env):
    assert run(FLAGS, env, _pypi_down(), answers=[True])[0] == 7
    code, out, err, _ = run(["new", "exampletool", "--resume", "--force"], env, _pypi_down())
    assert code == 0, err
    assert UNKNOWN_NOT_RUN in out.split("\n")
    assert "✔ PyPI check" not in out


# --- the pending list after a forced PyPI check --------------------------------------

PREPARED_KEYS = ["github_repo", "pypi_environment", "push", "trusted_publisher", "tag"]
PREPARED_WORDS = (
    "create the GitHub repository, create the pypi environment, push to GitHub, "
    "add the trusted publisher on PyPI, push the tag"
)


def _pending(env) -> list[str]:
    return Registry.at_home(Path(env["KOVAC_HOME"])).get("exampletool").pending


def _assert_listed_first(env, key: str, words: str) -> None:
    code, out, err, _ = run(["list", "exampletool"], env)
    assert (code, err) == (0, "")
    assert out.split("\n")[:3] == [
        "Example Tool (exampletool): 6 steps still to do.",
        f"  1. {words} ({key})",
        "  2. create the GitHub repository (github_repo)",
    ]
    code, out, err, _ = run(["list", "--json"], env)
    assert (code, err) == (0, "")
    assert json.loads(out)[0]["pending"][0] == key


def test_pending_lists_unchecked_pypi_name(env):
    code, out, err, _ = run(FLAGS + ["--force"], env, _pypi_down(), answers=[True])
    assert code == 0, err
    assert f"kovac — scaffold PREPARED: Example Tool (pending: check the name on PyPI, {PREPARED_WORDS})" in out.split("\n")
    assert _pending(env) == ["pypi_name_check", *PREPARED_KEYS]
    _assert_listed_first(env, "pypi_name_check", "check the name on PyPI")


def test_pending_lists_taken_pypi_name(env):
    code, out, err, _ = run(FLAGS + ["--force"], env, _taken(), answers=[True])
    assert code == 0, err
    assert (
        "kovac — scaffold PREPARED: Example Tool (pending: choose a name PyPI does not show as taken, "
        f"{PREPARED_WORDS})"
    ) in out.split("\n")
    assert _pending(env) == ["pypi_name_choice", *PREPARED_KEYS]
    _assert_listed_first(env, "pypi_name_choice", "choose a name PyPI does not show as taken")


def test_pending_puts_unchecked_pypi_name_before_the_sdist_check(env):
    code, _, err, _ = run(FLAGS + ["--force"], env, _pypi_down(), answers=[True], sdist_builder=no_builder)
    assert code == 0, err
    assert _pending(env)[:2] == ["pypi_name_check", "sdist_check"]


def _guide_titles(env) -> list[str]:
    text = guides(env)[-1].read_text(encoding="utf-8")
    return [line.split(". ", 1)[1] for line in text.split("\n") if line.startswith("### ")]


REMOTE_TITLES = [
    "Create the GitHub repository", 'Create the "pypi" environment', "Push the initial commit",
    "Add the pending publisher on PyPI", "Tag v0.0.1 to publish", "Check the release from outside the repository",
]


@pytest.mark.parametrize("answer", ["unknown", "taken"])
def test_guide_puts_the_name_step_first_after_a_forced_run(env, answer):
    http = _pypi_down() if answer == "unknown" else _taken()
    code, _, err, _ = run(FLAGS + ["--force"], env, http, answers=[True])
    assert code == 0, err
    assert _guide_titles(env) == ["Check the name on PyPI", *REMOTE_TITLES]


@pytest.mark.parametrize("answer", ["unknown", "taken"])
def test_guide_puts_the_name_step_before_the_sdist_step_after_a_forced_run(env, answer):
    http = _pypi_down() if answer == "unknown" else _taken()
    code, _, err, _ = run(FLAGS + ["--force"], env, http, answers=[True], sdist_builder=no_builder)
    assert code == 0, err
    assert _guide_titles(env) == ["Check the name on PyPI", "Build and list the sdist", *REMOTE_TITLES]


def test_guide_keeps_the_name_step_before_the_publisher_when_not_forced(env):
    code, _, err, _ = run(FLAGS, env, answers=[True], sdist_builder=no_builder)
    assert code == 0, err
    assert _guide_titles(env) == [
        "Build and list the sdist", *REMOTE_TITLES[:3], "Check the name on PyPI", *REMOTE_TITLES[3:],
    ]


def test_resumed_run_keeps_unchecked_pypi_name_pending(env):
    assert run(FLAGS, env, _pypi_down(), answers=[True])[0] == 7
    blocker = stub_dir(env) / "made-up-file.txt"
    blocker.parent.mkdir(parents=True)
    blocker.write_text("in the way\n", encoding="utf-8")
    assert run(["new", "exampletool", "--resume", "--force"], env, _pypi_down())[0] == 13
    blocker.unlink()
    # The PyPI step is already recorded: this run reads its data from the journal.
    code, out, err, _ = run(["new", "exampletool", "--resume"], env, _pypi_down())
    assert code == 0, err
    assert "(pending: check the name on PyPI, " in out
    assert _pending(env)[0] == "pypi_name_check"


def test_unforced_run_has_no_pypi_name_step(env):
    code, _, err, _ = run(FLAGS, env, answers=[True])
    assert code == 0, err
    assert _pending(env) == PREPARED_KEYS


def test_github_repo_exists_exit_5(env):
    env["GITHUB_TOKEN"] = TOKEN
    http = pypi_free()
    http.add("GET", f"{GH}/users/ShadowStrike-CTF", response(200, {"type": "Organization"}))
    http.add("GET", f"{GH}/repos/ShadowStrike-CTF/exampletool", response(200, {"html_url": "https://github.com/ShadowStrike-CTF/exampletool"}))
    http.add("GET", f"{GH}/repos/ShadowStrike-CTF/exampletool/commits?per_page=1", response(200, [{}]))
    code, out, err, _ = run(FLAGS, env, http, answers=[True])
    assert code == 5
    assert err.startswith("kovac: error: Repository ShadowStrike-CTF/exampletool already exists and is not empty.")
    assert TOKEN not in out + err
    assert TOKEN not in guides(env)[0].read_text(encoding="utf-8")


def test_target_folder_exists_exit_13(env):
    target = stub_dir(env)
    target.mkdir(parents=True)
    (target / "mine.txt").write_text("not kovac's\n", encoding="utf-8")
    code, _, err, _ = run(FLAGS, env, answers=[True])
    assert code == 13
    assert err.startswith(f"kovac: error: {target} already exists and was not created by kovac.")
    assert sorted(p.name for p in target.iterdir()) == ["mine.txt"]


# --- the sdist check -----------------------------------------------------------------

def test_sdist_not_run_is_left_for_the_person(env):
    code, out, _, _ = run(FLAGS, env, answers=[True], sdist_builder=no_builder)
    assert code == 0
    record = Registry.at_home(Path(env["KOVAC_HOME"])).get("exampletool")
    assert record.pending[0] == "sdist_check"
    text = guides(env)[0].read_text(encoding="utf-8")
    assert "- sdist build-and-list: NOT RUN — build module not installed" in text
    assert "### 1. Build and list the sdist" in text


def test_guide_lists_the_sdist_with_the_whole_path_quoted(env):
    # PowerShell passes 'a'/b as two arguments, so the path is quoted as one.
    assert run(FLAGS, env, answers=[True], sdist_builder=no_builder)[0] == 0
    text = guides(env)[0].read_text(encoding="utf-8")
    assert "\npython -m tarfile -l 'exampletool_sdist/exampletool-0.0.1.tar.gz'\n" in text


def test_sdist_not_built_is_never_ticked(env):
    code, out, _, _ = run(FLAGS, env, answers=[True], sdist_builder=no_builder)
    assert code == 0
    lines = out.split("\n")
    assert "  ✔ Sdist check" not in lines
    assert "  ↷ Sdist check (not run: the build module is not installed. To install it: python -m pip install build)" in lines
    record = Registry.at_home(Path(env["KOVAC_HOME"])).get("exampletool")
    assert record.pending[0] == "sdist_check"
    text = guides(env)[0].read_text(encoding="utf-8")
    assert "| Sdist check |" not in text
    not_run = text.split("## Not run in this run\n", 1)[1].split("\n\n", 1)[0].split("\n")
    assert "- Sdist check — not run: the build module is not installed. To install it: python -m pip install build" in not_run


def test_the_tag_question_and_the_last_screen_name_the_page_and_its_fields(env, tmp_path):
    bare = _full_env(env, tmp_path)
    no_yes = [arg for arg in FLAGS if arg != "-y"]
    code, out, err, prompter = run(no_yes + ["--full"], env, _full_http(bare), answers=[True, True, True, False])
    assert code == 0, err
    assert (
        "Before tagging: the tag v0.0.1 will start the PyPI publish workflow.\n"
        "It only succeeds if PyPI trusts this repository:\n"
        "  https://pypi.org/manage/account/publishing/ → add a pending publisher for GitHub\n"
        "  PyPI Project Name: exampletool · Owner: Example-Org · Repository name: exampletool · "
        "Workflow name: publish.yml · Environment name: pypi\n"
        "Is the trusted publisher configured? [y/N]: "
    ) in prompter.prompts
    assert (
        "\n  Trusted publisher: check it at https://pypi.org/manage/account/publishing/\n"
        "            Owner Example-Org · Repository name exampletool · Workflow name publish.yml · Environment name pypi\n"
    ) in out


def test_internal_text_in_the_commit_message_has_its_own_error(env):
    """The made-up string is in the subject of the commit and in no file of the stub."""
    subject = SUBJECT.format(display="Example Tool")
    (Path(env["KOVAC_HOME"]) / "internal_markers.txt").write_text(f"{subject}\n", encoding="utf-8")
    code, out, err, _ = run(FLAGS, env, answers=[True])
    assert code == 10
    assert "kovac: error: The commit message would contain internal-only text.\n" in err
    assert "trailer model" not in err and subject not in out + err


def test_sdist_built_is_ticked(env):
    code, out, _, _ = run(FLAGS, env, answers=[True])
    assert code == 0
    assert "  ✔ Sdist check" in out.split("\n")


def test_sdist_with_forbidden_member_exit_10(env):
    def bad_builder(stub, outdir):
        name = outdir / "x.tar.gz"
        with tarfile.open(name, "w:gz") as tar:
            info = tarfile.TarInfo("exampletool-0.0.1/CLAUDE.md")
            tar.addfile(info, io.BytesIO(b""))
        return name

    code, _, err, _ = run(FLAGS, env, answers=[True], sdist_builder=bad_builder)
    assert code == 10
    assert err.startswith("kovac: error: Rendered stub check failed: the sdist contains CLAUDE.md, which must never be published.")


def test_sdist_pending_member_is_one_plain_line(env):
    code, out, err, _ = run(FLAGS, env, answers=[True])
    assert code == 0
    line = ("  The sdist includes .github/workflows/publish.yml, which the brand rules list as pending. "
            "Nothing to do now.")
    assert out.split("\n").count(line) == 1
    assert "pending list" not in err and "kovac: warning:" not in err


# --- the handover guide --------------------------------------------------------------

def test_hg04_handover_inside_the_stub_exit_13_nothing_written(env):
    env["KOVAC_HANDOVER_DIR"] = str(stub_dir(env) / "notes")
    code, _, err, _ = run(FLAGS, env, answers=[True])
    assert code == 13
    assert err.split("\n")[0] == f"kovac: error: The handover folder {stub_dir(env) / 'notes'} is inside the stub folder. Choose a folder outside it."
    assert not stub_dir(env).exists()
    assert not (Path(env["KOVAC_HOME"]) / "registry.json").exists()


def test_hg05_unwritable_handover_folder_prints_the_guide(env):
    blocker = Path(env["KOVAC_HANDOVER_DIR"])
    blocker.parent.mkdir(parents=True, exist_ok=True)
    blocker.write_text("a file where the folder should be\n", encoding="utf-8")
    code, out, err, _ = run(FLAGS, env, answers=[True])
    assert code == 0
    assert "kovac: warning: Could not write the handover guide (" in err
    assert "It is printed below — save it before closing this window." in err
    assert "# Example Tool stub — handover (new, PREPARED)" in out
    assert "  Handover:" not in out


def test_hg06_token_never_in_the_guide(env):
    env["GITHUB_TOKEN"] = TOKEN
    http = pypi_free()
    http.add("GET", f"{GH}/users/ShadowStrike-CTF", response(200, {"type": "Organization"}))
    http.add("GET", f"{GH}/repos/ShadowStrike-CTF/exampletool", response(404))
    code, out, err, _ = run(FLAGS, env, http, answers=[True])
    assert code == 0
    text = guides(env)[0].read_text(encoding="utf-8")
    assert TOKEN not in text and TOKEN not in out + err
    assert "| GitHub check | GET https://api.github.com/repos/ShadowStrike-CTF/exampletool → name free |" in text


def test_hg07_no_handover_file_in_the_stub_or_sdist(env):
    seen = {}

    def spy_builder(stub, outdir):
        archive = fake_builder(stub, outdir)
        with tarfile.open(archive) as tar:
            seen["members"] = tar.getnames()
        return archive

    assert run(FLAGS, env, answers=[True], sdist_builder=spy_builder)[0] == 0
    assert not any(name.endswith(".md") and "handover" in name for name in git(env).ls_files(stub_dir(env)))
    assert not any("handover" in name or name.endswith(f".new.{STAMP}.md") for name in seen["members"])


def test_hg08_dry_run_writes_only_the_guide(env):
    code, out, err, prompter = run(FLAGS + ["-n"], env, answers=[True])
    assert code == 0, err
    assert not Path(env["KOVAC_WORKSPACE"]).exists()
    assert not (Path(env["KOVAC_HOME"]) / "registry.json").exists()
    assert not (Path(env["KOVAC_HOME"]) / "runs").exists()
    assert "Proceed? [y/N]: " not in prompter.prompts
    assert "Planned steps:\n  · Generate stub (planned)\n  · Sdist check (planned)\n  · Initial commit (planned)\n  · Record in registry (planned)\n" in out
    [guide] = guides(env)
    text = guide.read_text(encoding="utf-8")
    assert text.startswith("# Example Tool stub — handover (new, DRY-RUN)")
    titles = [line.split(". ", 1)[1] for line in text.split("\n") if line.startswith("### ")]
    assert titles == ["Generate stub (planned)", "Sdist check (planned)", "Initial commit (planned)", "Record in registry (planned)"]


def test_github_check_without_a_token_is_shown_as_not_checked_never_done(env):
    assert "GITHUB_TOKEN" not in env
    http = pypi_free()
    code, out, err, _ = run(FLAGS, env, http, answers=[True])
    assert code == 0, err
    assert "  ↷ GitHub check (not checked: GITHUB_TOKEN is not set)" in out.split("\n")
    assert "✔ GitHub check" not in out
    assert [c.url for c in http.calls] == [PYPI.format("exampletool")]
    [guide] = guides(env)
    text = guide.read_text(encoding="utf-8")
    assert "| GitHub check |" not in text
    assert "\n## Not run in this run\n- GitHub check — not checked: GITHUB_TOKEN is not set\n" in text


def test_dry_run_github_check_without_a_token_is_shown_as_not_checked(env):
    http = pypi_free()
    code, out, err, _ = run(FLAGS + ["-n"], env, http, answers=[True])
    assert code == 0, err
    assert "  ↷ GitHub check (not checked: GITHUB_TOKEN is not set)" in out.split("\n")
    assert "✔ GitHub check" not in out and "  ✔ PyPI check" in out.split("\n")
    assert [c.url for c in http.calls] == [PYPI.format("exampletool")]
    [guide] = guides(env)
    assert "| GitHub check |" not in guide.read_text(encoding="utf-8")


# --- BR-01 through the command -------------------------------------------------------

@pytest.mark.parametrize(("key", "expected"), list(REAL_STUBS.items()), ids=["jobboard", "serenus"])
def test_br01_real_stubs_byte_for_byte_through_new(env, key, expected):
    slug, display, mode = key
    http = pypi_free(slug)
    code, _, err, _ = run(["new", slug, "-d", display, "-t", "4", "-g", "m", "-x", str(mode), "-r", slug, "-y"], env, http)
    assert code == 0, err
    stub = stub_dir(env, slug)
    earlier = tpl.as_earlier({rel: (stub / rel).read_bytes() for rel in expected}, EARLIER)
    for rel, digest in expected.items():
        assert hashlib.sha256(earlier[rel]).hexdigest() == digest, rel


# --- a --full run, against a fake GitHub and a local bare repository -----------------

def _full_http(bare: Path) -> FakeHttp:
    http = pypi_free()
    http.add("GET", f"{GH}/users/Example-Org", response(200, {"type": "Organization"}))
    http.add("GET", f"{GH}/repos/Example-Org/exampletool", response(404))
    http.add("POST", f"{GH}/orgs/Example-Org/repos", response(201, {"html_url": "https://github.com/Example-Org/exampletool", "clone_url": str(bare)}))
    http.add("PUT", f"{GH}/repos/Example-Org/exampletool/environments/pypi", response(200, {"name": "pypi"}))
    return http


def _full_env(env, tmp_path):
    env["GITHUB_TOKEN"] = TOKEN
    env["KOVAC_GITHUB_ORG"] = "Example-Org"
    bare = tmp_path / "remote" / "exampletool.git"
    bare.parent.mkdir()
    GitRunner(env).run(["init", "-q", "--bare", "-b", "main", str(bare)])
    return bare


def test_existing_empty_repository_is_used_without_trying_to_create_it(env, tmp_path):
    bare = _full_env(env, tmp_path)
    http = pypi_free()
    http.add("GET", f"{GH}/users/Example-Org", response(200, {"type": "User"}))
    http.add("GET", f"{GH}/repos/Example-Org/exampletool",
             response(200, {"html_url": "https://github.com/Example-Org/exampletool"}))
    http.add("GET", f"{GH}/repos/Example-Org/exampletool/commits?per_page=1",
             response(409, {"message": "Git Repository is empty."}))
    http.add("PUT", f"{GH}/repos/Example-Org/exampletool/environments/pypi", response(200, {"name": "pypi"}))
    no_yes = [arg for arg in FLAGS if arg != "-y"]
    code, out, err, prompter = run(no_yes + ["--full", "--no-tag"], env, http,
                                   answers=[True, True, True, True], remote_url=lambda org, repo: str(bare))
    assert code == 0, err
    assert "Use this existing empty repository? [y/N]: " in prompter.prompts
    assert [c for c in http.calls if c.method == "POST"] == []
    lines = out.split("\n")
    assert "  ↷ Create GitHub repository (not created: the existing empty repository was used)" in lines
    assert "  ✔ Create GitHub repository" not in lines
    stub, runner = stub_dir(env), git(env)
    assert runner.ls_remote(str(bare), "refs/heads/main") == runner.head(stub)
    text = guides(env)[0].read_text(encoding="utf-8")
    assert "| Create GitHub repository |" not in text
    assert "- Create GitHub repository — not created: the existing empty repository was used" in _not_run_lines(text)
    assert "### 1. Create the GitHub repository" not in text


def _not_run_lines(guide_text):
    return guide_text.split("## Not run in this run\n", 1)[1].split("\n\n", 1)[0].split("\n")


def test_no_tag_never_says_the_trusted_publisher_was_checked(env, tmp_path):
    bare = _full_env(env, tmp_path)
    code, out, err, _ = run(FLAGS + ["--full", "--no-tag"], env, _full_http(bare), answers=[True])
    assert code == 0, err
    lines = out.split("\n")
    assert "  ↷ Trusted-publisher check (not run: --no-tag)" in lines
    assert "  ✔ Trusted-publisher check" not in lines
    assert git(env).ls_remote(str(bare), "refs/tags/v0.0.1") is None
    text = guides(env)[0].read_text(encoding="utf-8")
    assert "confirmed configured" not in text
    assert "| Trusted-publisher check |" not in text
    assert "- Trusted-publisher check — not run: --no-tag" in _not_run_lines(text)


def test_w7_is_asked_and_no_means_nothing_written(env, tmp_path):
    bare = _full_env(env, tmp_path)
    code, _, err, prompter = run(FLAGS[:-1] + ["--full"], env, _full_http(bare), answers=[True, True, False])
    assert code == 130
    assert ("kovac: warning: Creating a GitHub repository has not passed its contract test yet. "
            "--full creates the repo, pushes and tags, and the tag publishes to PyPI.\n") in err
    assert prompter.prompts[-1] == "Run the GitHub and PyPI steps now? [y/N]: "
    assert not stub_dir(env).exists()


def test_hg02_gate_declined_partial_then_resume_completes(env, tmp_path):
    bare = _full_env(env, tmp_path)
    http = _full_http(bare)
    no_yes = [arg for arg in FLAGS if arg != "-y"]
    code, out, err, prompter = run(no_yes + ["--full"], env, http, answers=[True, True, True, False])
    assert code == 0, err
    assert prompter.prompts[-1].startswith("Before tagging: the tag v0.0.1 will start the PyPI publish workflow.")
    stub = stub_dir(env)
    runner = git(env)
    assert runner.ls_remote(str(bare), "refs/heads/main") == runner.head(stub)
    assert runner.ls_remote(str(bare), "refs/tags/v0.0.1") is None
    assert out.split("\n")[out.split("\n").index("Tag not pushed. When the trusted publisher is configured, run:") + 1] == "  kovac new exampletool --resume"
    assert "kovac — scaffold PARTIAL: Example Tool (pending: add the trusted publisher on PyPI, push the tag)" in out
    first = guides(env)[0].read_text(encoding="utf-8")
    assert first.startswith("# Example Tool stub — handover (new, PARTIAL)")
    assert "Tag v0.0.1 to publish" in first.split("## Left for you, in order")[1]
    assert (Path(env["KOVAC_HOME"]) / "runs" / "exampletool.new.json").exists()
    posts = [c for c in http.calls if c.method == "POST"]
    assert len(posts) == 1 and posts[0].json()["description"] == "Reserved name — Example Tool. by Strategos."

    code, out, err, _ = run(["new", "exampletool", "--resume"], env, http, answers=[True])
    assert code == 0, err
    assert "  ↷ Initial commit (already done)" in out and "  ↷ Push to main (already done)" in out
    assert "  ✔ Tag v0.0.1" in out
    assert runner.ls_remote(str(bare), "refs/tags/v0.0.1") == runner.head(stub)
    assert "kovac — scaffold complete: Example Tool" in out
    record = Registry.at_home(Path(env["KOVAC_HOME"])).get("exampletool")
    assert record.last_tag == "v0.0.1" and record.pending == []
    assert [h.action for h in record.history] == ["new"]
    assert not (Path(env["KOVAC_HOME"]) / "runs" / "exampletool.new.json").exists()
    second = Path(env["KOVAC_HANDOVER_DIR"]) / f"exampletool.new.{STAMP}-2.md"
    assert second.read_text(encoding="utf-8").startswith("# Example Tool stub — handover (new, COMPLETE)")
    assert len(guides(env)) == 2


def _gate_rows(guide_text):
    return [line for line in guide_text.split("\n") if line.startswith("| Trusted-publisher check |")]


def test_guide_says_the_trusted_publisher_was_not_confirmed_when_the_answer_was_no(env, tmp_path):
    bare = _full_env(env, tmp_path)
    no_yes = [arg for arg in FLAGS if arg != "-y"]
    code, _, err, _ = run(no_yes + ["--full"], env, _full_http(bare), answers=[True, True, True, False])
    assert code == 0, err
    text = guides(env)[0].read_text(encoding="utf-8")
    assert _gate_rows(text) == ["| Trusted-publisher check | trusted publisher not confirmed (the answer was no) |"]
    assert "confirmed configured" not in text


def test_guide_says_the_trusted_publisher_was_not_asked_with_no_input(env, tmp_path):
    bare = _full_env(env, tmp_path)
    http = _full_http(bare)
    no_yes = [arg for arg in FLAGS if arg != "-y"]
    assert run(no_yes + ["--full"], env, http, answers=[True, True, True, False])[0] == 0
    code, _, err, _ = run(["new", "exampletool", "--resume", "--no-input"], env, http)
    assert code == 0, err
    resumed = (Path(env["KOVAC_HANDOVER_DIR"]) / f"exampletool.new.{STAMP}-2.md").read_text(encoding="utf-8")
    assert _gate_rows(resumed) == ["| Trusted-publisher check | not asked (--no-input) |"]
    assert "confirmed configured" not in resumed


def test_yes_alone_never_pushes_the_tag(env, tmp_path):
    bare = _full_env(env, tmp_path)
    code, out, err, prompter = run(FLAGS + ["--full"], env, _full_http(bare), answers=[True])
    assert code == 0, err
    assert not any(p.startswith("Before tagging:") for p in prompter.prompts)
    assert git(env).ls_remote(str(bare), "refs/tags/v0.0.1") is None
    assert "  ✔ Tag v0.0.1" not in out.split("\n")
    assert "Tag not pushed. When the trusted publisher is configured, run:" in out
    assert "kovac — scaffold PARTIAL: Example Tool (pending: add the trusted publisher on PyPI, push the tag)" in out
    record = Registry.at_home(Path(env["KOVAC_HOME"])).get("exampletool")
    assert record.last_tag is None and record.pending[-2:] == ["trusted_publisher", "tag"]


def test_guide_says_the_trusted_publisher_was_not_asked_with_no_input_and_yes(env, tmp_path):
    bare = _full_env(env, tmp_path)
    flags = ["new", "exampletool", "-d", "Example Tool", "-t", "4", "-g", "c", "-x", "reserved",
             "-r", "exampletool", "-y", "--no-input", "--full"]
    code, _, err, prompter = run(flags, env, _full_http(bare))
    assert code == 0, err
    assert prompter.prompts == []
    text = guides(env)[0].read_text(encoding="utf-8")
    assert _gate_rows(text) == ["| Trusted-publisher check | not asked (--yes) |"]
    assert "confirmed configured" not in text


def test_guide_says_the_trusted_publisher_was_confirmed_when_the_answer_was_yes(env, tmp_path):
    bare = _full_env(env, tmp_path)
    no_yes = [arg for arg in FLAGS if arg != "-y"]
    code, _, err, _ = run(no_yes + ["--full"], env, _full_http(bare), answers=[True, True, True, True])
    assert code == 0, err
    text = guides(env)[0].read_text(encoding="utf-8")
    assert _gate_rows(text) == ["| Trusted-publisher check | trusted publisher confirmed configured |"]


def test_hg03_push_failure_failed_guide(env, tmp_path):
    _full_env(env, tmp_path)
    http = _full_http(tmp_path / "remote" / "missing.git")
    code, out, err, _ = run(FLAGS + ["--full"], env, http, answers=[True])
    assert code == 9
    lines = err.rstrip("\n").split("\n")
    first = next(n for n, line in enumerate(lines) if line.startswith("kovac: error:"))
    lines = lines[first:]
    assert lines[0].startswith("kovac: error: git push failed: ")
    assert lines[1] == "  hint: Check that your git credentials can push to this repository, then re-run with --resume."
    assert "  ✔ Initial commit" in lines and "  ✘ Push to main" in lines and "  · Tag v0.0.1 (not started)" in lines
    text = guides(env)[0].read_text(encoding="utf-8")
    assert text.startswith("# Example Tool stub — handover (new, FAILED)")
    assert "| Create GitHub repository | https://github.com/Example-Org/exampletool → 201 Created |" in text
    assert "| Initial commit | commit " in text
    assert "The run stopped with: git push failed: " in text
    assert TOKEN not in text


def test_environment_failure_is_a_warning_and_pending(env, tmp_path):
    bare = _full_env(env, tmp_path)
    http = _full_http(bare)
    http.add("PUT", f"{GH}/repos/Example-Org/exampletool/environments/pypi", response(422, {"message": "nope"}))
    code, out, err, _ = run(FLAGS + ["--full"], env, http, answers=[True])
    assert code == 0, err
    assert 'kovac: warning: Could not create the "pypi" environment (HTTP 422: nope). Create it manually:' in err
    assert ("kovac — scaffold PARTIAL: Example Tool (pending: create the pypi environment, "
            "add the trusted publisher on PyPI, push the tag)") in out
    record = Registry.at_home(Path(env["KOVAC_HOME"])).get("exampletool")
    assert record.pending == ["pypi_environment", "trusted_publisher", "tag"] and record.last_tag is None


def test_full_without_token_exit_6(env):
    code, _, err, _ = run(FLAGS + ["--full"], env, answers=[True])
    assert code == 6 and err.startswith("kovac: error: GITHUB_TOKEN is not set.")


def test_full_without_token_names_the_permissions_and_git_sign_in(env):
    http = FakeHttp()
    code, out, err, _ = run(FLAGS + ["--full", "--org", "Example-Org"], env, http, answers=[True])
    assert code == 6
    assert err.split("\n")[:2] == [
        "kovac: error: GITHUB_TOKEN is not set.",
        "  hint: Create a fine-grained token for Example-Org with Administration read/write and Contents read "
        "(to check that a private repository is empty, kovac lists its commits). "
        "Pushes use git's own sign-in, not this token. Then set GITHUB_TOKEN.",
    ]
    assert http.calls == [] and not stub_dir(env).exists()


def test_journal_holds_no_token(env, tmp_path):
    _full_env(env, tmp_path)
    http = _full_http(tmp_path / "remote" / "missing.git")
    run(FLAGS + ["--full"], env, http, answers=[True])
    journal = (Path(env["KOVAC_HOME"]) / "runs" / "exampletool.new.json").read_text(encoding="utf-8")
    assert TOKEN not in journal
    assert json.loads(journal)["failed"]["step"] == "push"
