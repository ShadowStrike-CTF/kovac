# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""``kovac adopt``: a stub made before kovac goes into the registry, and nothing else changes.

Every folder name here is made up.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fakes import MADE_UP_MARKER, FakeHttp
from stubhelp import CHANGED, dev_repo, earlier_note, git_commit_all, git_stub, make_earlier
from test_new import run
from test_update import _titles

from kovac.core.registry import Registry
from kovac.core.stubfile import line_sha256

WALLED = "ShadowStrike tool. Coming soon."
PUBLIC_STEPS = ["github_repo", "pypi_environment", "push", "trusted_publisher", "tag"]
BY_HAND = (
    "  hint: If this is a working tool, leave its files alone; it does not belong in kovac. "
    "If it is a stub edited by hand, check the lines shown here.\n"
)


class NoNetwork(FakeHttp):
    def request(self, *args, **kwargs):
        raise AssertionError("adopt made a network call")


def adopt(argv, env, answers=()):
    code, out, err, prompter = run(["adopt", "exampletool", *argv], env, NoNetwork(), answers=answers)
    return code, out, err, prompter


def stub(env, **kwargs) -> Path:
    return git_stub(env, Path(env["KOVAC_WORKSPACE"]) / "exampletool", **kwargs)


def registry(env) -> Registry:
    return Registry.at_home(Path(env["KOVAC_HOME"]))


def tree_state(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


FLAGS = ["-t", "4", "-g", "c", "-x", "walled", "-y"]


def test_ad01_adopts_a_matching_stub_and_update_then_works(env):
    folder = stub(env)
    code, out, err, _ = adopt(FLAGS, env)
    assert code == 0, err
    assert "Adopt exampletool: every stub file matches what kovac would write." in out
    assert "  Tier        : Tier 4 (ShadowStrike), origin c" in out
    assert "  GitHub      : github.com/ShadowStrike-CTF/exampletool (no origin remote yet)" in out
    assert "kovac — adopted Example Tool (exampletool). No file was changed." in out
    assert '  Next: "kovac update exampletool" can now change it.' in out
    record = registry(env).get("exampletool")
    assert (record.adopted, record.template_version, record.version, record.public_text) == (True, None, "0.0.1", "walled")
    assert (record.tier, record.origin, record.owner, record.display_name) == (4, "c", "shadowstrike", "Example Tool")
    assert record.local_path == str(folder.resolve()) and record.pending == PUBLIC_STEPS
    assert record.development == "not checked" and record.dev_repos == []
    assert [h.action for h in record.history] == ["adopt"]
    assert record.history[0].commit and len(record.history[0].commit) == 40
    data = json.loads(registry(env).path.read_text(encoding="utf-8"))
    assert data["schema_version"] == 3 and data["tools"][0]["adopted"] is True

    code, out, err, _ = run(["update", "exampletool", "-b", "-y"], env, FakeHttp())
    assert code == 0, err
    assert "updated locally" in out
    assert registry(env).get("exampletool").version == "0.0.2"


ADOPTED_TEMPLATE_LINE = "template unknown (adopted: kovac did not make this stub, so it has no template version)"


def guide_header(env, pattern: str) -> str:
    [guide] = sorted(Path(env["KOVAC_HANDOVER_DIR"]).glob(pattern))
    return guide.read_text(encoding="utf-8").split("\n")[1]


def test_hc_update_guide_says_why_an_adopted_stub_has_no_template_version(env):
    stub(env)
    assert adopt(FLAGS, env)[0] == 0
    code, _, err, _ = run(["update", "exampletool", "-b", "-y"], env, FakeHttp())
    assert code == 0, err
    header = guide_header(env, "exampletool.update.*.md")
    assert header.startswith(f"exampletool · version 0.0.2 · {ADOPTED_TEMPLATE_LINE} · kovac ")


def test_hc_record_text_guide_says_why_an_adopted_stub_has_no_template_version(env):
    stub(env)
    assert adopt(FLAGS, env)[0] == 0
    code, _, err, _ = run(["record-text", "exampletool", "-s", "Example sentence for testing only. by ShadowStrike.",
                           "--confirm-released", "-y"], env, NoNetwork())
    assert code == 0, err
    header = guide_header(env, "exampletool.record-text.*.md")
    assert header.startswith(f"exampletool · version 0.0.1 · {ADOPTED_TEMPLATE_LINE} · kovac ")


def test_ad01b_wizard_asks_as_new_does(env):
    stub(env)
    code, out, err, prompter = adopt([], env, answers=["4", "c", "1", True])
    assert code == 0, err
    assert prompter.prompts[0].startswith("Tier:\n  1) Suite")
    assert "Answer as exampletool was made: kovac checks its files against these answers and changes nothing." in out
    assert prompter.prompts[1].startswith("Origin:\n  1) d")
    assert prompter.prompts[2].startswith("Public text:\n  1) walled")
    assert prompter.prompts[3] == "Record Example Tool (exampletool) in the registry? kovac will not change any file. [y/N]: "


def test_ad01c_ip_question_as_new_asks_it(env):
    stub(env, tier=2)
    code, _, err, prompter = adopt(["-t", "2", "-g", "c", "-x", "walled", "-y"], env, answers=[False])
    assert code == 3
    assert prompter.prompts[0].startswith("Example Tool has origin c, but Tier 2 is Strategos Pty Ltd.")
    assert not registry(env).path.exists()


def test_ad01d_org_from_the_origin_remote_and_development_facts(env, tmp_path):
    root = tmp_path / "devroot"
    dev_repo(env, root / "exampletool")
    home = Path(env["KOVAC_HOME"])
    (home / "config.toml").write_text(f'scan_roots = ["{root.as_posix()}"]\n', encoding="utf-8")
    stub(env, org="Example-Org", remote="https://github.com/Example-Org/exampletool.git")
    code, out, err, _ = adopt(FLAGS, env)
    assert code == 0, err
    record = registry(env).get("exampletool")
    assert (record.github_org, record.repo) == ("Example-Org", "exampletool")
    assert record.github_url == "https://github.com/Example-Org/exampletool"
    assert record.pending == []
    assert (record.development, record.dev_repos) == ("local", [str((root / "exampletool").resolve())])


def test_ad02_a_changed_line_is_refused_and_masked(env):
    folder = stub(env)
    readme = folder / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8").replace(WALLED, "Made-up hand-written text."), encoding="utf-8")
    git_commit_all(env, folder, "test: hand edit")
    code, out, err, _ = adopt(FLAGS, env)
    assert code == 15
    assert ("kovac: error: Cannot find line 3 as kovac would write it in README.md "
            f"(expected exactly one line like: {WALLED}).") in err
    assert "1 line(s) differ from what kovac would write for these answers:" in err
    assert f"  README.md line 3: kovac would write: {WALLED}" in err
    assert f"found: [masked] sha256:{line_sha256('Made-up hand-written text.'.encode())}" in err
    assert "Made-up hand-written" not in out + err
    assert "Nothing was written." in err
    assert ("kovac took the GitHub owner and repository ShadowStrike-CTF/exampletool from the github_org setting "
            "and the name (no origin remote).") in err
    assert not registry(env).path.exists()


def test_ad02b_kovac_own_rendering_is_shown_wrong_answer_named(env):
    stub(env, mode="reserved")
    code, _, err, _ = adopt(FLAGS, env)  # says walled; the stub is reserved
    assert code == 15
    assert "  README.md line 3: kovac would write: ShadowStrike tool. Coming soon." in err
    assert "found: Reserved name — Example Tool. by ShadowStrike." in err
    assert "If an answer was wrong (tier, origin or public text), run kovac adopt again with the right one." in err
    assert adopt(["-t", "4", "-g", "c", "-x", "reserved", "-y"], env)[0] == 0


def test_ad02c_missing_file_and_extra_line(env):
    folder = stub(env)
    (folder / "LICENSE").unlink()
    with (folder / ".gitignore").open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("made-up-extra\n")
    code, _, err, _ = adopt(FLAGS, env)
    assert code == 15
    assert "  LICENSE: missing" in err
    assert "kovac would write: (no line)" in err


def test_ad03_above_0_0_x_is_adopted_with_a_warning_and_update_refuses(env):
    stub(env, version="1.0.0")
    code, out, err, _ = adopt(FLAGS, env)
    assert code == 0, err
    assert ('kovac: warning: exampletool is at 1.0.0. A stub at 0.1.0 or above needs a decision by whoever keeps your brand rules first; kovac will '
            'not choose its next version. It is adopted and recorded, and "kovac update" will refuse it.') in err
    assert '  "kovac update exampletool" will refuse it: it is at 1.0.0.' in out
    assert registry(env).get("exampletool").version == "1.0.0"
    code, _, err, _ = run(["update", "exampletool", "-b", "-y"], env, FakeHttp())
    assert code == 16


def test_ad04_already_registered_exit_13(env):
    stub(env)
    assert adopt(FLAGS, env)[0] == 0
    code, _, err, _ = adopt(FLAGS, env)
    assert code == 13
    assert 'kovac: error: "exampletool" is already scaffolded (registry).' in err


def test_ad05_no_marker_list_exit_14(env):
    stub(env)
    (Path(env["KOVAC_HOME"]) / "internal_markers.txt").unlink()
    code, _, err, _ = adopt(FLAGS, env)
    assert code == 14
    assert "kovac: error: The internal-marker list" in err
    assert not registry(env).path.exists()


def test_ad06_no_folder_and_no_git(env):
    code, _, err, _ = adopt(FLAGS, env)
    folder = Path(env["KOVAC_WORKSPACE"]) / "exampletool"
    assert code == 12
    assert f"kovac: error: No stub folder at {folder.resolve()}." in err
    config = Path(env["KOVAC_HOME"]).resolve() / "config.toml"
    assert f"  hint: Pass --path to the stub's folder, or add a line like stubs_dir = '<folder>' to {config}.\n" in err
    folder.mkdir(parents=True)
    code, _, err, _ = adopt(FLAGS, env)
    assert code == 12
    assert f"kovac: error: {folder.resolve()} is not a git repository, so kovac cannot adopt it." in err


def test_ad06b_path_flag(env, tmp_path):
    other = git_stub(env, tmp_path / "elsewhere" / "Example-Folder")
    code, _, err, _ = adopt(["-p", str(other), *FLAGS], env)
    assert code == 0, err
    assert registry(env).get("exampletool").local_path == str(other.resolve())


def test_ad07_dry_run_writes_nothing(env):
    stub(env)
    code, out, _, _ = adopt([*FLAGS, "-n"], env)
    assert code == 0
    assert "Dry run: nothing was written." in out
    assert not registry(env).path.exists()


def test_ad08_no_input_with_a_missing_answer_exit_3(env):
    stub(env)
    code, _, err, _ = adopt(["-g", "c", "--no-input", "-y"], env)
    assert code == 3
    assert "Tier is required (missing flag --tier and --no-input is set)." in err


def test_ad08b_no_input_without_yes_is_aborted(env):
    stub(env)
    code, _, _, _ = adopt(["-t", "4", "-g", "c", "--no-input"], env)
    assert code == 130
    assert not registry(env).path.exists()


def test_ad09_crlf_copy_is_adopted(env):
    folder = stub(env)
    for path in folder.rglob("*"):
        if path.is_file() and ".git" not in path.relative_to(folder).parts:
            path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    code, _, err, _ = adopt(FLAGS, env)
    assert code == 0, err


def test_ad10_nothing_in_the_stub_changes(env):
    folder = stub(env)
    before = tree_state(folder)
    assert adopt(FLAGS, env)[0] == 0
    assert tree_state(folder) == before


def test_ad11_internal_text_in_a_stub_is_never_shown(env):
    folder = stub(env)
    readme = folder / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8").replace(WALLED, MADE_UP_MARKER.upper()), encoding="utf-8")
    code, out, err, _ = adopt(FLAGS, env)
    assert code == 15
    assert MADE_UP_MARKER.casefold() not in (out + err).casefold()
    assert "[masked] sha256:" in err


def test_ad11b_internal_text_in_the_display_name_stops_before_anything_is_shown(env):
    folder = stub(env, display="Example Tool")
    readme = folder / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8").replace("# Example Tool", f"# {MADE_UP_MARKER}"), encoding="utf-8")
    code, out, err, _ = adopt(FLAGS, env)
    assert code == 10
    assert MADE_UP_MARKER.casefold() not in (out + err).casefold()


def test_ad11c_internal_display_name_is_refused_before_any_prompt(env):
    folder = stub(env)
    readme = folder / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8").replace("# Example Tool", f"# {MADE_UP_MARKER}"), encoding="utf-8")
    code, out, err, prompter = adopt([], env, answers=["4", "c", "1", True])
    assert code == 10 and prompter.prompts == []
    assert "kovac: error: README.md line 1 contains internal-only text that must not be published." in err
    assert MADE_UP_MARKER.casefold() not in (out + err).casefold()


# --- a working tool, and a long list ----------------------------------------------------

WORKING = {"src/exampletool/core.py": "MADE_UP = 1\n", "src/exampletool/cli.py": "MADE_UP = 2\n"}


def refused_as_working_tool(env, folder: Path, version: str) -> None:
    before, config = tree_state(folder), registry(env).path
    code, out, err, prompter = adopt([], env, answers=["4", "c", "1", True])
    assert code == 15
    assert err == (
        f"kovac: error: exampletool is at {version}, and its files are not a stub's. "
        "kovac handles only name-holding stubs.\n"
        "  hint: A working tool is released by its tag, without kovac. Do not change its files to fit.\n"
    )
    assert out == "Internal-marker list: 1 string loaded.\n" and prompter.prompts == []
    assert tree_state(folder) == before and not config.exists()


@pytest.mark.parametrize("version", ["0.1.0", "1.2.0", "2026.1"])
def test_a_working_tool_is_refused_with_its_own_message(env, version):
    refused_as_working_tool(env, stub(env, version=version, extra=WORKING), version)


def test_a_working_tool_with_no_title_line_gets_the_same_message(env):
    refused_as_working_tool(env, stub(env, version="1.2.0", extra={**WORKING, "README.md": "made up\n"}), "1.2.0")


def test_a_working_tool_with_one_test_file_gets_the_same_message(env):
    refused_as_working_tool(env, stub(env, version="1.2.0", extra={"tests/test_made_up.py": "\n"}), "1.2.0")


def test_a_refused_working_tool_leaves_the_registry_as_it_was(env):
    git_stub(env, Path(env["KOVAC_WORKSPACE"]) / "othertool", slug="othertool", display="Other Tool")
    assert run(["adopt", "othertool", *FLAGS], env, NoNetwork())[0] == 0
    before = registry(env).path.read_bytes()
    stub(env, version="1.2.0", extra=WORKING)
    assert adopt(FLAGS, env)[0] == 15
    assert registry(env).path.read_bytes() == before


def test_a_python_file_git_does_not_track_does_not_make_a_working_tool(env):
    folder = stub(env, version="1.0.0")
    (folder / "scratch.py").write_text("MADE_UP = 1\n", encoding="utf-8")
    code, _, err, _ = adopt(FLAGS, env)
    assert code == 0 and "It is adopted and recorded" in err


def test_a_stub_below_the_limit_with_another_python_file_is_adopted_as_before(env):
    stub(env, version="0.0.9", extra=WORKING)
    code, _, err, _ = adopt(FLAGS, env)
    assert (code, err) == (0, "")


@pytest.mark.parametrize(("added", "ending"), [(9, None), (10, "  … and 1 more."), (24, "  … and 15 more.")])
def test_a_long_list_stops_at_ten_differences(env, added, ending):
    folder = stub(env)
    with (folder / ".gitignore").open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("made-up-extra\n" * added)
    code, _, err, _ = adopt(FLAGS, env)
    assert code == 15 and BY_HAND in err
    lines = err.split("\n")
    assert f"{added + 1} line(s) differ from what kovac would write for these answers:" in lines
    assert err.count("kovac would write: ") == 10
    after = lines[lines.index(next(line for line in lines if line.startswith("Nothing was written."))) - 1]
    assert after == ending if ending else after.startswith("  ") and "more." not in err


def test_the_guide_of_an_adopted_stub_that_was_never_pushed_holds_every_public_step(env):
    stub(env)
    assert adopt(FLAGS, env)[0] == 0
    listed = [line for line in run(["list", "exampletool"], env)[1].split("\n") if line.endswith(")")]
    assert [line.rsplit("(", 1)[1][:-1] for line in listed] == PUBLIC_STEPS
    code, _, err, _ = run(["update", "exampletool", "-b", "-y"], env, FakeHttp())
    assert code == 0, err
    assert registry(env).get("exampletool").pending == PUBLIC_STEPS
    [guide] = Path(env["KOVAC_HANDOVER_DIR"]).glob("exampletool.update.*.md")
    text = guide.read_text(encoding="utf-8")
    assert _titles(text) == [
        "Create the GitHub repository", 'Create the "pypi" environment', "Push the commits",
        "Check the new version is free on PyPI", "Add the pending publisher on PyPI", "Push tag v0.0.2 to publish",
        "Check the release from outside the repository",
    ]


# --- the marker count, on every writing command ----------------------------------------

@pytest.mark.parametrize(
    "argv",
    [
        ["new", "exampletool", "--no-input"],
        ["update", "exampletool", "-b", "-y"],
        ["record-text", "exampletool", "-s", "x", "--confirm-released", "-y"],
        ["adopt", "exampletool", *FLAGS],
    ],
)
def test_mk13_writing_commands_print_the_count_only(env, argv):
    (Path(env["KOVAC_HOME"]) / "internal_markers.txt").write_text(
        f"# made up\n{MADE_UP_MARKER}\nsecond made-up string\n", encoding="utf-8")
    code, out, err, _ = run(argv, env, NoNetwork())
    assert code != 0  # each stops early here; the count comes first
    assert out.startswith("Internal-marker list: 2 strings loaded.\n")
    assert MADE_UP_MARKER.casefold() not in (out + err).casefold()
    assert "second made-up" not in out + err


@pytest.mark.parametrize("argv", [["list"], ["inventory"], ["version"]])
def test_mk14_reading_commands_print_no_count(env, argv):
    code, out, err, _ = run(argv, env, NoNetwork())
    assert code == 0, err
    assert "Internal-marker list" not in out + err


def test_hc_never_pushed_stub_shows_as_not_created_in_list(env):
    stub(env)
    assert adopt(FLAGS, env)[0] == 0
    code, out, _, _ = run(["list"], env, NoNetwork())
    assert code == 0
    assert "ShadowStrike-CTF/exampletool (not created yet)  5" in out


def test_hc_flags_given_no_intro_line(env):
    stub(env)
    assert "Answer as" not in adopt(FLAGS, env)[1]


# --- a stub made from the earlier template ----------------------------------------------

ALL_OLDER = (0, 1, 2, 3, 4)


def earlier_stub(env, older=ALL_OLDER, **kwargs) -> Path:
    folder = stub(env, **kwargs)
    make_earlier(folder, older)
    git_commit_all(env, folder, "test: the earlier template's lines")
    return folder


@pytest.mark.parametrize("older", [(0,), (4,), (1, 2), (0, 2, 4), ALL_OLDER], ids=["one", "one-pyproject", "two", "three", "all"])
def test_adopt_takes_older_lines_and_says_how_many(env, older):
    folder = earlier_stub(env, older)
    before = tree_state(folder)
    code, out, err, _ = adopt(FLAGS, env)
    assert code == 0, err
    lines = out.split("\n")
    assert (out + err).count("earlier template") == 1
    assert "Adopt exampletool: every stub file matches this template or an earlier one." in lines
    assert "what kovac would write" not in out
    place = lines.index(earlier_note(len(older)))
    assert lines[place - 1].startswith("  Development : ")
    assert lines[place + 1] == "kovac — adopted Example Tool (exampletool). No file was changed."
    assert tree_state(folder) == before
    assert registry(env).get("exampletool").adopted is True


def test_adopt_takes_older_lines_in_a_crlf_copy(env):
    folder = earlier_stub(env, (1, 4))
    for path in folder.rglob("*"):
        if path.is_file() and ".git" not in path.relative_to(folder).parts:
            path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    code, out, err, _ = adopt(FLAGS, env)
    assert code == 0, err
    assert out.split("\n").count(earlier_note(2)) == 1


def test_adopt_names_older_lines_before_the_question_and_in_a_practice_run(env):
    earlier_stub(env)
    code, out, _, prompter = adopt(FLAGS[:-1], env, answers=[False])
    assert code == 130
    assert prompter.prompts == ["Record Example Tool (exampletool) in the registry? kovac will not change any file. [y/N]: "]
    assert out.split("\n").count(earlier_note(5)) == 1
    code, out, err, _ = adopt([*FLAGS, "-n"], env)
    assert code == 0, err
    lines = out.rstrip("\n").split("\n")
    assert lines[-2:] == [earlier_note(5), "Dry run: nothing was written."]
    assert not registry(env).path.exists()


@pytest.mark.parametrize("older", [(3,), ALL_OLDER], ids=["one", "all"])
def test_adopt_with_a_wrong_answer_lists_only_the_real_differences(env, older):
    earlier_stub(env, older, mode="reserved")
    code, out, err, _ = adopt(FLAGS, env)  # says walled; the stub is reserved
    assert code == 15
    assert "3 line(s) differ from what kovac would write for these answers:" in err
    assert "earlier template" not in out + err
    for _, now, then in CHANGED:
        assert now not in err and then not in err
    assert ".github/workflows/publish.yml" not in err
    assert not registry(env).path.exists()


def test_adopt_refuses_a_hand_edited_line_beside_older_lines(env):
    folder = earlier_stub(env)
    readme = folder / "README.md"
    readme.write_bytes(readme.read_bytes().replace(WALLED.encode(), b"Made-up hand-written text."))
    code, out, err, _ = adopt(FLAGS, env)
    assert code == 15
    assert "1 line(s) differ from what kovac would write for these answers:" in err
    assert f"  README.md line 3: kovac would write: {WALLED}" in err
    assert "earlier template" not in out + err


def test_adopt_refuses_a_changed_line_that_neither_template_wrote(env):
    folder = earlier_stub(env)
    name, now, then = CHANGED[0]
    path = folder / name
    edited = "        uses: actions/checkout@v3"
    path.write_bytes(path.read_bytes().replace(then.encode(), edited.encode()))
    code, out, err, _ = adopt(FLAGS, env)
    assert code == 15
    assert "1 line(s) differ from what kovac would write for these answers:" in err
    assert f"  {name} line 18: kovac would write: {now}" in err
    assert f"found: [masked] sha256:{line_sha256(edited.encode())}" in err
    assert "earlier template" not in out + err


def test_adopt_refuses_moved_lines_and_lists_them(env):
    folder = earlier_stub(env)
    name, now, then = CHANGED[0]
    path = folder / name
    path.write_bytes(path.read_bytes().replace(then.encode(), b"# made-up extra line\n" + then.encode()))
    code, out, err, _ = adopt(FLAGS, env)
    assert code == 15
    assert f"  {name} line 18: kovac would write: {then}" in err
    assert f"found: {then}" in err
    [count] = [int(line.split(" ")[0]) for line in err.split("\n") if "line(s) differ from what" in line]
    assert err.count("kovac would write: ") == 10 and f"\n  … and {count - 10} more.\n" in err
    assert now not in err
    assert "earlier template" not in out + err


def test_adopt_says_nothing_extra_for_a_stub_from_the_bundled_template(env):
    stub(env)
    code, out, err, _ = adopt(FLAGS, env)
    assert code == 0, err
    assert "earlier template" not in out + err
