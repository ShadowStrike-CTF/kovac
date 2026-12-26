# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""``kovac update`` end to end, on stubs made by ``kovac new`` in the same test."""

from __future__ import annotations

import dataclasses
import datetime
import hashlib
import io
from pathlib import Path

import pytest
from conftest import needs_sydney_zone, remove_tree
from fakes import MADE_UP_MARKER, FakeHttp
from stubhelp import CHANGED, earlier_note, git_commit_all, make_earlier
from test_new import CLOCK, FLAGS, _pypi_down, no_builder, pypi_free, run, stub_dir

from kovac.cli.main import build_parser
from kovac.core import handover
from kovac.core.git import GitRunner
from kovac.core.registry import Registry

LATER = CLOCK + datetime.timedelta(minutes=5)


def make_stub(env, mode="reserved", tier="2", origin="c", display="Example Tool"):
    answers = [True] if (origin in ("c", "m") and tier in ("1", "2")) else []
    code, _, err, _ = run(["new", "exampletool", "-d", display, "-t", tier, "-g", origin, "-x", mode, "-r", "exampletool", "-y"], env, answers=answers)
    assert code == 0, err
    return stub_dir(env)


def update(argv, env, answers=(), clock=LATER, **extras):
    return run(["update", "exampletool", *argv], env, FakeHttp(), answers=answers, clock=lambda: clock, **extras)


def registry(env):
    return Registry.at_home(Path(env["KOVAC_HOME"]))


def handover_files(env, pattern):
    folder = Path(env["KOVAC_HANDOVER_DIR"])
    return sorted(folder.glob(pattern)) if folder.is_dir() else []


def with_origin(env, tmp_path, stub):
    git = GitRunner(env)
    bare = tmp_path / "remote" / "exampletool.git"
    bare.parent.mkdir(exist_ok=True)
    git.run(["init", "-q", "--bare", "-b", "main", str(bare)])
    git.add_remote(stub, str(bare))
    git.push(stub, "main", set_upstream=True)
    return bare


def set_version(env, stub, registry_version, file_version):
    git = GitRunner(env)
    pyproject = stub / "pyproject.toml"
    pyproject.write_text(pyproject.read_text(encoding="utf-8").replace('version = "0.0.1"', f'version = "{file_version}"'), encoding="utf-8", newline="\n")
    git.add_paths(stub, ["pyproject.toml"])
    git.commit(stub, f"test: version {file_version}")
    reg = registry(env)
    record = reg.get("exampletool")
    record.version = registry_version
    reg.upsert(record)


# --- refusals before anything is touched --------------------------------------------

def test_not_registered_exit_12(env):
    code, out, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 12 and out == "Internal-marker list: 1 string loaded.\n"
    assert err == (
        'kovac: error: "exampletool" is not in kovac\'s registry.\n'
        '  hint: A stub made before kovac must be adopted first: run "kovac adopt exampletool". '
        "kovac changes only name-holding stubs, never a working tool.\n"
    )


def test_up06_released_tool_exit_16_nothing_read_or_written(env):
    stub = make_stub(env)
    reg = registry(env)
    record = reg.get("exampletool")
    record.public_text, record.released_text = "released", "Example sentence. by Strategos."
    reg.upsert(record)
    (stub / "README.md").unlink()  # nothing may read it
    before = sorted(p.name for p in Path(env["KOVAC_HANDOVER_DIR"]).iterdir())
    code, out, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 16 and out == "Internal-marker list: 1 string loaded.\n"
    assert err == "kovac: error: Example Tool is released. Its versions and text come from its own release, not from kovac.\n"
    assert sorted(p.name for p in Path(env["KOVAC_HANDOVER_DIR"]).iterdir()) == before


@pytest.mark.parametrize(("in_registry", "in_file", "shown"), [("1.0.0", "1.0.0", "1.0.0"), ("0.1.2", "0.1.2", "0.1.2")])
def test_up07_above_0_0_x_exit_16(env, in_registry, in_file, shown):
    stub = make_stub(env)
    set_version(env, stub, in_registry, in_file)
    head = GitRunner(env).head(stub)
    before = sorted(p.name for p in Path(env["KOVAC_HANDOVER_DIR"]).iterdir())
    code, _, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 16
    assert err == f"kovac: error: exampletool is at {shown}. A stub at 0.1.0 or above needs a decision by whoever keeps your brand rules first; kovac will not choose its next version.\n"
    assert GitRunner(env).head(stub) == head
    assert sorted(p.name for p in Path(env["KOVAC_HANDOVER_DIR"]).iterdir()) == before


def test_up07_registry_and_file_disagree_exit_16(env):
    stub = make_stub(env)
    set_version(env, stub, "0.0.2", "0.0.3")
    before = sorted(p.name for p in Path(env["KOVAC_HANDOVER_DIR"]).iterdir())
    code, _, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 16
    assert err.startswith("kovac: error: exampletool is at 0.0.2 in the registry and 0.0.3 in pyproject.toml.")
    assert sorted(p.name for p in Path(env["KOVAC_HANDOVER_DIR"]).iterdir()) == before


def test_mk_missing_marker_list_exit_14(env):
    make_stub(env)
    (Path(env["KOVAC_HOME"]) / "internal_markers.txt").write_text("# nothing\n", encoding="utf-8")
    code, _, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 14 and "internal-marker list" in err


def test_dirty_tree_exit_13(env):
    stub = make_stub(env)
    (stub / "LICENSE").write_text("changed\n", encoding="utf-8")
    code, _, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 13 and err.startswith(f"kovac: error: {stub} has uncommitted changes.")


def test_diverged_exit_13(env, tmp_path):
    stub = make_stub(env)
    bare = with_origin(env, tmp_path, stub)
    git = GitRunner(env)
    other = tmp_path / "other"
    git.clone(str(bare), other)
    (other / "NOTES").write_text("x\n", encoding="utf-8")
    git.add_paths(other, ["NOTES"])
    git.commit(other, "elsewhere")
    git.push(other, "main")
    (stub / "MORE").write_text("y\n", encoding="utf-8")
    git.add_paths(stub, ["MORE"])
    git.commit(stub, "here")
    code, _, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 13 and err.startswith(f"kovac: error: Local main and origin/main have diverged in {stub}.")


def test_stub_not_found_exit_12(env):
    make_stub(env)
    code, _, err, _ = update(["-x", "walled", "-y", "-p", str(Path(env["KOVAC_WORKSPACE"]) / "nowhere")], env)
    assert code == 12
    assert err.startswith('kovac: error: No stub "exampletool" found locally or at github.com/ShadowStrike-CTF/exampletool.')


def test_update_carries_unchecked_pypi_name(env):
    code, _, err, _ = run(FLAGS + ["--force"], env, _pypi_down(), answers=[True])
    assert code == 0, err
    code, out, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 0, err
    assert registry(env).get("exampletool").pending == [
        "pypi_name_check", "github_repo", "pypi_environment", "push", "trusted_publisher", "tag",
    ]


# --- BR-12: the one text move, and the display name ---------------------------------

@needs_sydney_zone
def test_br12_reserved_to_walled_prepared(env):
    stub = make_stub(env)
    git = GitRunner(env)
    first = git.head(stub)
    originals = {name: (stub / name).read_bytes() for name in ("README.md", "pyproject.toml", "src/exampletool/__init__.py")}
    code, out, err, prompter = update(["-x", "walled", "-y"], env)
    assert code == 0, err
    assert (stub / "README.md").read_text(encoding="utf-8").split("\n")[2] == "Strategos tool. Coming soon."
    assert 'description = "Strategos tool. Coming soon."' in (stub / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "0.0.2"' in (stub / "pyproject.toml").read_text(encoding="utf-8")
    assert (stub / "src/exampletool/__init__.py").read_text(encoding="utf-8").split("\n")[0] == "# Example Tool — Strategos tool. Coming soon."
    assert git.run(["log", "-1", "--format=%B"], stub).stdout.split("\n")[0] == "chore: update stub — Example Tool"
    assert git.run(["rev-parse", "HEAD^"], stub).stdout.strip() == first
    assert git.tag_target(stub, "v0.0.2") == git.head(stub)
    assert git.changed_files(stub) == []

    record = registry(env).get("exampletool")
    assert (record.public_text, record.version, record.pending, record.last_tag) == ("walled", "0.0.2", ["github_repo", "pypi_environment", "push", "trusted_publisher", "tag"], None)
    assert [h.action for h in record.history] == ["new", "update"]
    assert record.history[-1].changed == ["public_text", "version"] and record.history[-1].commit == git.head(stub)

    assert "kovac — exampletool updated locally: public text, version; commit " in out
    [snapshot] = handover_files(env, "exampletool.snapshot.*")
    assert snapshot.name == "exampletool.snapshot.20261203-120703"
    sums = (snapshot / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
    assert sums == [f"{hashlib.sha256(data).hexdigest()}  {name}" for name, data in originals.items()]
    for name, data in originals.items():
        assert (snapshot / name).read_bytes() == data
    [report] = handover_files(env, "exampletool.update-report.*.md")
    text = report.read_text(encoding="utf-8")
    assert text.split("\n")[:11] == [
        "# Update report — Example Tool (exampletool)",
        "Run: 2026-12-03 12:07 Sydney · kovac 1.0.0 · status PREPARED",
        "Tier 2 · owner strategos · origin c · rules_version 6",
        "Version: 0.0.1 → 0.0.2 (0.0.x step)",
        "Tag v0.0.2: not pushed",
        f"Commit: {git.head(stub)} (new commit on {first}; nothing amended)",
        f"Tag: v0.0.2 → {git.head(stub)}",
        "Released per kovac registry: no. The release record was not consulted.",
        "Version at PyPI: not checked by kovac (check old and new before typing the tag)",
        "Pushes after this run: not recorded here; compare the commit and tag above with GitHub",
        f"Snapshot: {snapshot} (local only; never attach to a chat)",
    ]
    assert "| README.md | 3 | Reserved name — Example Tool. by Strategos. | Strategos tool. Coming soon. |" in text
    assert f"| pyproject.toml | {hashlib.sha256(originals['pyproject.toml']).hexdigest()} | {hashlib.sha256((stub / 'pyproject.toml').read_bytes()).hexdigest()} |" in text
    guide = handover_files(env, "exampletool.update.*.md")[-1].read_text(encoding="utf-8")
    assert guide.startswith("# Example Tool stub — handover (update, PREPARED)")
    assert "never attach it to a chat or relay" in guide
    assert not (Path(env["KOVAC_HOME"]) / "runs" / "exampletool.update.json").exists()


def test_br12_reserved_display_change_rewrites_four_lines(env):
    stub = make_stub(env)
    code, out, err, _ = update(["-d", "Example Tool Two", "-y"], env)
    assert code == 0, err
    readme = (stub / "README.md").read_text(encoding="utf-8").split("\n")
    assert readme[0] == "# Example Tool Two" and readme[2] == "Reserved name — Example Tool Two. by Strategos."
    assert 'description = "Reserved name — Example Tool Two. by Strategos."' in (stub / "pyproject.toml").read_text(encoding="utf-8")
    assert (stub / "src/exampletool/__init__.py").read_text(encoding="utf-8").startswith("# Example Tool Two — Reserved name.")
    assert "@@ line 1 @@\n-# Example Tool\n+# Example Tool Two" in out
    record = registry(env).get("exampletool")
    assert (record.display_name, record.version, record.history[-1].changed) == ("Example Tool Two", "0.0.2", ["display_name", "version"])


def test_br12_walled_to_reserved_exit_3(env):
    make_stub(env, mode="walled")
    code, _, err, _ = update(["-x", "reserved", "-y"], env)
    assert code == 3
    assert err == "kovac: error: Example Tool is walled; kovac cannot change it to reserved. That change needs a brand-rules decision first.\n"


def test_br12_hand_edited_stub_exit_15_nothing_written(env):
    stub = make_stub(env)
    git = GitRunner(env)
    readme = stub / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8").replace("Reserved name — Example Tool. by Strategos.", "Hand-written line."), encoding="utf-8")
    git.add_paths(stub, ["README.md"])
    head = git.commit(stub, "hand edit")
    before = readme.read_bytes()
    code, _, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 15
    assert err.startswith("kovac: error: Cannot find the public line in README.md (expected exactly one line like: Reserved name — Example Tool. by Strategos.).")
    assert "Hand-written line." not in err
    assert readme.read_bytes() == before and git.head(stub) == head
    assert handover_files(env, "exampletool.snapshot.*") == []


# --- UP-02, UP-02a, UP-03: versions and history -------------------------------------

def test_up02_no_change_nothing_to_do(env):
    stub = make_stub(env, mode="walled")
    head = GitRunner(env).head(stub)
    code, out, _, _ = update(["-x", "walled", "-y"], env)
    assert (code, out.split("\n")[-2]) == (0, "No changes requested for exampletool.")
    assert GitRunner(env).head(stub) == head
    assert handover_files(env, "exampletool.update*") == []


def test_up02_bump_minor_exit_2(env):
    make_stub(env)
    code, _, err, _ = update(["-b", "minor"], env)
    assert code == 2 and "argument -b/--bump-version: invalid choice: 'minor'" in err


def test_up02_bump_and_set_version_together_exit_2(env):
    make_stub(env)
    assert update(["-b", "--set-version", "0.0.3"], env)[0] == 2


@pytest.mark.parametrize(
    ("value", "message"),
    [("0.1.0", "A stub steps up within 0.0.x. 1.0.0 is the first real release, made by the tool's own build, not kovac."),
     ("1.0.0", "A stub steps up within 0.0.x. 1.0.0 is the first real release, made by the tool's own build, not kovac."),
     ("0.0.1", "New version must be greater than the current version 0.0.1."),
     ("0.0.2rc1", "A stub version is 0.0.N with digits only (no a/b/rc/dev suffixes).")],
)
def test_up02_set_version_refused_exit_3(env, value, message):
    make_stub(env)
    code, _, err, _ = update(["--set-version", value, "--no-input", "-y"], env)
    assert code == 3 and err == f"kovac: error: Version: {message}\n"


def test_up02_version_only(env):
    stub = make_stub(env)
    code, _, err, _ = update(["--set-version", "0.0.5", "-y"], env)
    assert code == 0, err
    assert 'version = "0.0.5"' in (stub / "pyproject.toml").read_text(encoding="utf-8")
    assert registry(env).get("exampletool").history[-1].changed == ["version"]


def test_up02a_numeric_compare(env):
    stub = make_stub(env)
    set_version(env, stub, "0.0.9", "0.0.9")
    code, _, err, _ = update(["-b", "-y"], env)
    assert code == 0, err
    assert registry(env).get("exampletool").version == "0.0.10"
    code, _, err, _ = update(["--set-version", "0.0.9", "--no-input", "-y"], env, clock=LATER + datetime.timedelta(minutes=1))
    assert code == 3 and "greater than the current version 0.0.10" in err


def test_up03_two_updates_two_new_commits_two_tags(env):
    stub = make_stub(env)
    git = GitRunner(env)
    first = git.head(stub)
    assert update(["-x", "walled", "-y"], env)[0] == 0
    second = git.head(stub)
    assert update(["-d", "Example Tool Two", "-y"], env, clock=LATER + datetime.timedelta(minutes=1))[0] == 0
    third = git.head(stub)
    assert git.run(["rev-list", "--first-parent", "HEAD"], stub).stdout.split() == [third, second, first]
    assert (git.tag_target(stub, "v0.0.2"), git.tag_target(stub, "v0.0.3")) == (second, third)
    assert len(handover_files(env, "exampletool.snapshot.*")) == 2
    assert len(handover_files(env, "exampletool.update-report.*")) == 2


def test_up01_snapshot_folder_exists_exit_13(env):
    stub = make_stub(env)
    # The stamp from kovac's own time function, so the name matches in any time zone.
    folder = Path(env["KOVAC_HANDOVER_DIR"]) / f"exampletool.snapshot.{handover.sydney_time(LATER).stamp}"
    folder.mkdir(parents=True)
    code, _, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 13
    assert err.startswith(f"kovac: error: The snapshot folder {folder} already exists.")
    assert "Reserved name — Example Tool." in (stub / "README.md").read_text(encoding="utf-8")


# --- the questions ------------------------------------------------------------------

def test_wizard_menu_and_prompts(env):
    make_stub(env)
    answers = ["4", "1,2", True, "Example Tool Two", "", False]
    code, out, err, prompter = update([], env, answers=answers)
    assert code == 130  # "no" at C2
    assert prompter.prompts[:6] == [
        "What do you want to change? (comma-separated, e.g. 1,3)\n  1) public text (reserved → walled)\n  2) display name\n  3) version\nChoose: ",
        "What do you want to change? (comma-separated, e.g. 1,3)\n  1) public text (reserved → walled)\n  2) display name\n  3) version\nChoose: ",
        "Change Example Tool to walled? A concept now exists behind this name. [y/N]: ",
        "New display name [Example Tool]: ",
        "Version: 0.0.1 → 0.0.2 (a stub steps within 0.0.x). Press Enter to accept, or type 0.0.N: ",
        "Commit these changes? [y/N]: ",
    ]
    assert out.startswith(
        "Internal-marker list: 1 string loaded.\n"
        "Current values for exampletool:\n  Display name : Example Tool\n  Public text  : reserved\n"
        "  Released text: (none)\n  Version      : 0.0.1\n  ✘ Enter one or more of 1, 2, 3 separated by commas.\n"
    )


def test_wizard_text_move_on_walled_stub_returns_to_the_menu(env):
    make_stub(env, mode="walled")
    code, out, _, prompter = update([], env, answers=["1", "3", "", True])
    assert code == 0
    assert "Example Tool is walled; kovac can only move a reserved stub to walled." in out
    assert prompter.prompts.count(prompter.prompts[0]) == 2


def test_no_input_without_change_flags_exit_3(env):
    make_stub(env)
    code, _, err, _ = update(["--no-input"], env)
    assert code == 3
    assert err == "kovac: error: A change is required (missing flag --display, --text, --bump-version or --set-version and --no-input is set).\n"


def test_c2_declined_nothing_written(env):
    stub = make_stub(env)
    head = GitRunner(env).head(stub)
    code, _, _, prompter = update(["-x", "walled"], env, answers=[False])
    assert code == 130 and prompter.prompts == ["Commit these changes? [y/N]: "]
    assert GitRunner(env).head(stub) == head and handover_files(env, "exampletool.snapshot.*") == []


def test_dry_run_shows_the_diff_and_writes_nothing(env):
    stub = make_stub(env)
    before = sorted(p.name for p in Path(env["KOVAC_HANDOVER_DIR"]).iterdir())
    code, out, _, _ = update(["-x", "walled", "-n"], env)
    assert code == 0
    assert "--- a/README.md\n+++ b/README.md\n@@ line 3 @@\n-Reserved name — Example Tool. by Strategos.\n+Strategos tool. Coming soon." in out
    assert out.rstrip("\n").split("\n")[-1] == "Dry run: nothing was written."
    assert "Reserved name" in (stub / "README.md").read_text(encoding="utf-8")
    assert sorted(p.name for p in Path(env["KOVAC_HANDOVER_DIR"]).iterdir()) == before


def test_untracked_files_are_named_in_the_guide(env):
    stub = make_stub(env)
    (stub / "notes.txt").write_text("mine\n", encoding="utf-8")
    assert update(["-x", "walled", "-y"], env)[0] == 0
    guide = handover_files(env, "exampletool.update.*.md")[-1].read_text(encoding="utf-8")
    assert "- Untracked files in the stub folder: notes.txt — not committed by kovac; they will not reach GitHub." in guide
    assert "notes.txt" not in GitRunner(env).ls_files(stub)


def test_no_tag_makes_no_tag(env):
    stub = make_stub(env)
    assert update(["-x", "walled", "-y", "--no-tag"], env)[0] == 0
    assert GitRunner(env).tag_target(stub, "v0.0.2") is None
    report = handover_files(env, "exampletool.update-report.*.md")[0].read_text(encoding="utf-8")
    assert "Tag: v0.0.2 not made (--no-tag)" in report


def test_clone_when_there_is_no_local_copy(env, tmp_path):
    stub = make_stub(env)
    bare = with_origin(env, tmp_path, stub)
    reg = registry(env)
    record = reg.get("exampletool")
    record.local_path = str(tmp_path / "moved-away")
    reg.upsert(record)
    remove_tree(stub)
    code, _, err, _ = update(["-x", "walled", "-y"], env, clone_url=lambda org, repo: str(bare))
    assert code == 0, err
    assert (stub / ".git").exists()
    assert registry(env).get("exampletool").local_path == str(stub)


def _moved_away(env, tmp_path):
    """A stub whose registry path and default folder no longer hold it: update must clone."""
    stub = make_stub(env)
    bare = with_origin(env, tmp_path, stub)
    reg = registry(env)
    record = reg.get("exampletool")
    record.local_path = str(tmp_path / "moved-away")
    reg.upsert(record)
    remove_tree(stub)
    return stub, bare


def _local_line(out: str) -> str:
    return next(line for line in out.split("\n") if line.startswith("  Local:    "))


def test_clone_goes_to_the_stubs_dir_new_and_inventory_use(env, tmp_path):
    stub, bare = _moved_away(env, tmp_path)
    stubs = tmp_path / "made_up_stubs"
    config = Path(env["KOVAC_HOME"]) / "config.toml"
    config.write_text(f"stubs_dir = '{stubs.as_posix()}'\n", encoding="utf-8")
    code, out, err, _ = update(["-x", "walled", "-y"], env, clone_url=lambda org, repo: str(bare))
    assert code == 0, err
    cloned = stubs.resolve() / "exampletool"
    assert (cloned / ".git").exists() and not stub.exists()
    assert registry(env).get("exampletool").local_path == str(cloned)
    assert _local_line(out) == f"  Local:    {cloned} (from stubs_dir in {config.resolve()})"


def test_clone_goes_to_the_workspace_flag_and_the_summary_says_so(env, tmp_path):
    stub, bare = _moved_away(env, tmp_path)
    chosen = tmp_path / "chosen"
    code, out, err, _ = update(["-x", "walled", "-y", "-w", str(chosen)], env, clone_url=lambda org, repo: str(bare))
    assert code == 0, err
    assert (chosen / "exampletool" / ".git").exists() and not stub.exists()
    assert _local_line(out) == f"  Local:    {chosen.resolve() / 'exampletool'} (from --workspace)"


def test_a_stub_found_at_its_recorded_path_shows_no_source(env):
    stub = make_stub(env)
    code, out, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 0, err
    assert _local_line(out) == f"  Local:    {stub}"


def test_update_workspace_help_names_the_folder_order():
    out = io.StringIO()
    with pytest.raises(SystemExit):
        build_parser(out=out).parse_args(["update", "--help"])
    text = " ".join(out.getvalue().split())
    assert (
        "Where to clone if there is no local copy (default: stubs_dir in your config, then KOVAC_WORKSPACE, "
        "then workspace in your config, then the current folder)."
    ) in text


# --- UP-04: --full, the push and the typed tag --------------------------------------

def _full_update(env, tmp_path, typed, extra=("-y",)):
    stub = make_stub(env)
    bare = with_origin(env, tmp_path, stub)
    code, out, err, prompter = update(["-x", "walled", "--full", *extra], env, answers=[typed])
    return stub, bare, code, out, err, prompter


@pytest.mark.parametrize("typed", ["", "v0.0.3", "0.0.2"])
def test_up04_tag_not_typed_is_partial(env, tmp_path, typed):
    stub, bare, code, out, err, prompter = _full_update(env, tmp_path, typed)
    git = GitRunner(env)
    assert code == 0, err
    assert git.ls_remote(str(bare), "refs/heads/main") == git.head(stub)
    assert git.ls_remote(str(bare), "refs/tags/v0.0.2") is None
    assert prompter.prompts == [
        "Pushing tag v0.0.2 publishes exampletool 0.0.2 to PyPI. PyPI never takes a version twice: check that "
        "exampletool 0.0.2 is not already on PyPI. Type the tag to publish it, or press Enter to stop: "
    ]
    assert "kovac — exampletool updated: public text, version; tag v0.0.2 not pushed" in out
    report = handover_files(env, "exampletool.update-report.*.md")[0].read_text(encoding="utf-8")
    assert "status PARTIAL" in report and "Tag v0.0.2: not pushed" in report
    assert registry(env).get("exampletool").pending == ["pypi_environment", "trusted_publisher", "tag"]


@needs_sydney_zone
def test_up04_typed_tag_is_pushed_complete(env, tmp_path):
    stub, bare, code, out, err, _ = _full_update(env, tmp_path, "v0.0.2")
    git = GitRunner(env)
    assert code == 0, err
    assert git.ls_remote(str(bare), "refs/tags/v0.0.2") == git.head(stub)
    assert "kovac — exampletool updated: public text, version; tagged v0.0.2 — publish runs via GitHub Actions" in out
    report = handover_files(env, "exampletool.update-report.*.md")[0].read_text(encoding="utf-8")
    assert "status COMPLETE" in report
    assert "Tag v0.0.2: pushed by kovac after the tag was typed at 2026-12-03 12:07 Sydney" in report
    record = registry(env).get("exampletool")
    assert (record.last_tag, record.pending, record.history[-1].tag) == ("v0.0.2", ["pypi_environment"], "v0.0.2")


NOT_DONE = "  Not done yet, and the release needs it first: "


@pytest.mark.parametrize(("pending", "named"), [
    (["pypi_environment", "trusted_publisher", "tag"], "create the pypi environment, add the trusted publisher on PyPI"),
    (["pypi_name_check", "sdist_check", "tag"], "check the name on PyPI"),
    (["pypi_name_choice", "tag"], "choose a name PyPI does not show as taken"),
    (["sdist_check", "github_repo", "push", "tag"], None),
], ids=["both", "name check", "name choice", "none the release waits for"])
def test_the_steps_a_release_needs_are_named_before_the_tag_question(env, tmp_path, pending, named):
    with_origin(env, tmp_path, make_stub(env))
    record = registry(env).get("exampletool")
    record.pending = pending
    registry(env).upsert(record)
    code, out, err, prompter = update(["-x", "walled", "--full", "-y"], env, answers=[""])
    assert code == 0, err
    assert len(prompter.prompts) == 1
    assert [line for line in out.split("\n") if line.startswith(NOT_DONE)] == ([NOT_DONE + named] if named else [])


def test_nothing_is_named_when_the_tag_question_is_not_asked(env, tmp_path):
    _, _, code, out, _, prompter = _full_update(env, tmp_path, None, extra=("-y", "--no-input"))
    assert code == 0 and prompter.prompts == [] and NOT_DONE not in out


def test_the_guide_keeps_the_environment_step_until_it_is_done(env, tmp_path):
    _, _, code, _, err, _ = _full_update(env, tmp_path, "v0.0.2")
    assert code == 0, err
    title = 'Create the "pypi" environment'
    assert registry(env).get("exampletool").pending == ["pypi_environment"]
    assert _titles(handover_files(env, "exampletool.update.*.md")[-1].read_text(encoding="utf-8"))[0] == title
    record = registry(env).get("exampletool")
    record.pending = []
    registry(env).upsert(record)
    assert title not in _update_guide_again(env)


def _update_guide_again(env) -> list[str]:
    """The titles of the next update's guide."""
    code, _, err, _ = update(["-b", "-y"], env, clock=LATER + datetime.timedelta(minutes=1))
    assert code == 0, err
    return _titles(handover_files(env, "exampletool.update.*.md")[-1].read_text(encoding="utf-8"))


def test_a_snapshot_folder_that_is_there_says_how_to_go_on(env):
    stub = make_stub(env)
    code, _, err, _ = update(["-x", "walled", "-y"], env, clock=LATER)
    assert code == 0, err
    record = registry(env).get("exampletool")
    before = GitRunner(env).head(stub)
    code, _, err, _ = update(["-b", "-y"], env, clock=LATER)
    assert code == 13 and record.version == "0.0.2"
    assert "  hint: Wait a second, then re-run with --resume; kovac never writes into an earlier snapshot.\n" in err
    assert GitRunner(env).head(stub) == before
    code, _, err, _ = update(["--resume"], env, clock=LATER + datetime.timedelta(seconds=1))
    assert code == 0, err


def test_resume_with_dry_run_is_refused_in_either_order(env):
    make_stub(env)
    before = registry(env).path.read_bytes()
    for argv, words in ((["--resume", "-n"], "argument -n/--dry-run: not allowed with argument --resume"),
                        (["-n", "--resume"], "argument --resume: not allowed with argument -n/--dry-run")):
        code, out, err, prompter = update(argv, env)
        assert (code, out, prompter.prompts) == (2, "", []) and words in err
    assert registry(env).path.read_bytes() == before


def test_up04_full_c2_prompt_names_the_push(env, tmp_path):
    stub = make_stub(env)
    with_origin(env, tmp_path, stub)
    code, _, _, prompter = update(["-x", "walled", "--full"], env, answers=[True, ""])
    assert code == 0
    assert prompter.prompts[0] == "Commit and push these changes? [y/N]: "


def test_up04_no_input_leaves_the_tag_pending(env, tmp_path):
    stub, bare, code, out, err, prompter = _full_update(env, tmp_path, None, extra=("-y", "--no-input"))
    assert code == 0 and prompter.prompts == []
    assert GitRunner(env).ls_remote(str(bare), "refs/tags/v0.0.2") is None


def test_up04_partial_then_resume_pushes_the_typed_tag(env, tmp_path):
    stub, bare, code, _, _, _ = _full_update(env, tmp_path, "")
    assert code == 0
    assert (Path(env["KOVAC_HOME"]) / "runs" / "exampletool.update.json").exists()
    code, out, err, _ = update(["--resume"], env, answers=["v0.0.2"], clock=LATER + datetime.timedelta(minutes=1))
    assert code == 0, err
    assert "  ↷ Commit (already done)" in out and "  ↷ Push to main (already done)" in out
    assert GitRunner(env).ls_remote(str(bare), "refs/tags/v0.0.2") == GitRunner(env).head(stub)
    assert [h.action for h in registry(env).get("exampletool").history] == ["new", "update"]


def test_up04_push_without_origin_fails_with_resume(env):
    make_stub(env)
    code, _, err, _ = update(["-x", "walled", "--full", "-y"], env, answers=[""])
    assert code == 9
    assert "kovac: error: git push failed: this stub has no origin remote" in err
    assert "Resume with:  kovac update exampletool --resume" in err


def test_report_and_guide_never_hold_the_marker_or_token(env, tmp_path):
    make_stub(env)
    env["GITHUB_TOKEN"] = "made-up-token-0a1b2c"
    assert update(["-x", "walled", "-y"], env)[0] == 0
    for path in handover_files(env, "exampletool.update*.md"):
        text = path.read_text(encoding="utf-8")
        assert "made-up-token-0a1b2c" not in text and MADE_UP_MARKER.casefold() not in text.casefold()


def test_dataclass_records_unchanged_fields(env):
    make_stub(env)
    before = registry(env).get("exampletool")
    assert update(["-x", "walled", "-y"], env)[0] == 0
    after = registry(env).get("exampletool")
    same = ("slug", "import_name", "tier", "origin", "owner", "family", "github_org", "repo", "github_url", "template_version", "created_at")
    assert {k: getattr(after, k) for k in same} == {k: getattr(before, k) for k in same}
    assert dataclasses.is_dataclass(after)


def test_a_stub_kovac_made_with_no_template_version_still_shows_unknown(env):
    make_stub(env)
    record = registry(env).get("exampletool")
    record.template_version = None  # as a template whose name carries no version leaves it
    registry(env).upsert(record)
    assert update(["-x", "walled", "-y"], env)[0] == 0
    header = handover_files(env, "exampletool.update.*.md")[-1].read_text(encoding="utf-8").split("\n")[1]
    assert " · template unknown · kovac " in header
    assert "adopted" not in header


def test_never_pushed_stub_guide_starts_with_the_repository(env):
    make_stub(env)
    assert update(["-x", "walled", "-y"], env)[0] == 0
    guide = handover_files(env, "exampletool.update.*.md")[-1].read_text(encoding="utf-8")
    titles = [line.split(". ", 1)[1] for line in guide.split("\n") if line.startswith("### ")]
    assert titles == [
        "Create the GitHub repository", 'Create the "pypi" environment', "Push the commits",
        "Check the new version is free on PyPI", "Add the pending publisher on PyPI", "Push tag v0.0.2 to publish",
        "Check the release from outside the repository",
    ]
    assert "git remote add origin https://github.com/ShadowStrike-CTF/exampletool.git\ngit push -u origin main" in guide


def _titles(guide: str) -> list[str]:
    return [line.split(". ", 1)[1] for line in guide.split("\n") if line.startswith("### ")]


def _update_guide(env) -> str:
    assert update(["-x", "walled", "-y"], env)[0] == 0
    return handover_files(env, "exampletool.update.*.md")[-1].read_text(encoding="utf-8")


def _set_pending(env, *keys: str) -> None:
    record = registry(env).get("exampletool")
    record.pending = [*keys, *record.pending]
    registry(env).upsert(record)


def test_guide_explains_the_carried_sdist_and_name_steps_first(env):
    stub = make_stub(env)
    _set_pending(env, "pypi_name_check", "pypi_name_choice", "sdist_check")
    guide = _update_guide(env)
    titles = _titles(guide)
    assert titles[:5] == [
        "Check the name on PyPI", "Build and list the sdist", "Create the GitHub repository",
        'Create the "pypi" environment', "Push the commits",
    ]
    assert titles.count("Check the name on PyPI") == 1
    assert "Open https://pypi.org/project/exampletool/. It must show 404 Not Found. Screenshot it. If it shows a project, stop." in guide
    assert f"python -m build --sdist --outdir 'exampletool_sdist' '{stub}'\n" in guide
    assert "\npython -m tarfile -l 'exampletool_sdist/exampletool-0.0.2.tar.gz'\n" in guide


@pytest.mark.parametrize(("key", "title"), [
    ("pypi_name_check", "Check the name on PyPI"),
    ("pypi_name_choice", "Check the name on PyPI"),
    ("sdist_check", "Build and list the sdist"),
])
def test_guide_explains_one_carried_step(env, key, title):
    make_stub(env)
    _set_pending(env, key)
    titles = _titles(_update_guide(env))
    assert titles[:2] == [title, "Create the GitHub repository"]
    both = {"Check the name on PyPI", "Build and list the sdist"}
    assert [t for t in titles if t in both] == [title]


def test_carried_steps_use_the_words_new_uses(env):
    code, _, err, _ = run(FLAGS + ["--force"], env, _pypi_down(), answers=[True], sdist_builder=no_builder)
    assert code == 0, err
    new_guide = handover_files(env, "exampletool.new.*.md")[-1].read_text(encoding="utf-8")
    update_guide = _update_guide(env)

    def step(text: str, title: str) -> str:
        return text.split(f". {title}\n", 1)[1].split("\n### ", 1)[0].rstrip("\n")

    assert step(update_guide, "Check the name on PyPI") == step(new_guide, "Check the name on PyPI")
    assert step(update_guide, "Build and list the sdist") == step(new_guide, "Build and list the sdist").replace("0.0.1", "0.0.2")


def test_guides_name_the_sdist_file_with_underscores(env):
    # The build writes example_tool-0.0.1.tar.gz for example-tool. The folder is named by kovac's own command.
    argv = ["new", "example-tool", "-d", "Example Tool", "-t", "2", "-g", "c", "-x", "reserved", "-r", "example-tool", "-y"]
    code, _, err, _ = run(argv, env, pypi_free("example-tool"), answers=[True], sdist_builder=no_builder)
    assert code == 0, err
    code, _, err, _ = run(["update", "example-tool", "-x", "walled", "-y"], env, FakeHttp(), clock=lambda: LATER)
    assert code == 0, err
    for command, version in (("new", "0.0.1"), ("update", "0.0.2")):
        [guide] = handover_files(env, f"example-tool.{command}.*.md")
        text = guide.read_text(encoding="utf-8")
        assert "python -m build --sdist --outdir 'example-tool_sdist' " in text
        assert f"\npython -m tarfile -l 'example-tool_sdist/example_tool-{version}.tar.gz'\n" in text


def test_guide_has_no_carried_step_when_none_is_pending(env):
    make_stub(env)
    titles = _titles(_update_guide(env))
    assert "Check the name on PyPI" not in titles and "Build and list the sdist" not in titles


def test_sync_is_shown_as_skipped_never_done_when_the_stub_has_no_remote(env):
    make_stub(env)
    code, out, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 0, err
    assert "  ↷ Sync with origin (skipped: this stub has no origin remote yet)" in out.split("\n")
    assert "✔ Sync with origin" not in out
    guide = handover_files(env, "exampletool.update.*.md")[-1].read_text(encoding="utf-8")
    assert "| Sync with origin |" not in guide
    assert "\n## Not run in this run\n- Sync with origin — skipped: this stub has no origin remote yet\n" in guide


def test_sync_with_a_remote_is_done_and_nothing_is_listed_as_not_run(env, tmp_path):
    stub = make_stub(env)
    with_origin(env, tmp_path, stub)
    code, out, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 0, err
    assert "  ✔ Sync with origin" in out.split("\n")
    guide = handover_files(env, "exampletool.update.*.md")[-1].read_text(encoding="utf-8")
    assert "| Sync with origin | git status clean; main up to date at " in guide
    assert "## Not run in this run" not in guide


def test_diff_and_report_lines_in_line_order(env):
    make_stub(env)
    code, out, _, _ = update(["-x", "walled", "-y"], env)
    assert code == 0
    assert out.index("@@ line 10 @@") < out.index("@@ line 11 @@")
    report = handover_files(env, "exampletool.update-report.*.md")[0].read_text(encoding="utf-8")
    assert report.index("| pyproject.toml | 10 |") < report.index("| pyproject.toml | 11 |")


# --- the commit names a model only when told for that run ---------------------------

def _update_message(env, value) -> tuple[str, str]:
    """The last commit message and stderr after an update, with the variable set to ``value``."""
    stub = make_stub(env)
    env.pop("KOVAC_TRAILER_MODEL", None)
    if value is not None:
        env["KOVAC_TRAILER_MODEL"] = value
    code, _, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 0, err
    return GitRunner(env).run(["log", "-1", "--format=%B"], stub).stdout.rstrip("\n"), err


@pytest.mark.parametrize("value", [None, "", "  "], ids=["unset", "empty", "blank"])
def test_update_writes_no_trailer_when_no_model_is_set(env, value):
    assert _update_message(env, value) == ("chore: update stub — Example Tool", "")


def test_update_writes_one_trailer_when_a_model_is_set_for_the_run(env):
    message, err = _update_message(env, "Example Model 2")
    assert err == ""
    assert message.startswith("chore: update stub — Example Tool\n\nCo-Authored-By: ")
    assert message.count("Co-Authored-By:") == 1 and "(Example Model 2)" in message


def test_update_ignores_a_model_in_the_config_file_and_warns_once(env):
    path = Path(env["KOVAC_HOME"]) / "config.toml"
    path.write_text("trailer_model = 'Example Model 1'\n", encoding="utf-8")
    message, err = _update_message(env, None)
    assert message == "chore: update stub — Example Tool"
    assert err == (
        f"kovac: warning: trailer_model in {path} is not used any more. A commit names a model only when "
        "KOVAC_TRAILER_MODEL is set for that run.\n"
    )


# --- a stub made from the earlier template ----------------------------------------------

@pytest.mark.parametrize("older", [(2,), (4,), (0, 3), (0, 1, 2, 3, 4)], ids=["one", "one-pyproject", "two", "all"])
def test_update_leaves_older_lines_alone_and_says_how_many(env, older):
    stub = make_stub(env)
    make_earlier(stub, older)
    git_commit_all(env, stub, "test: the earlier template's lines")
    git = GitRunner(env)
    workflow, pyproject = ".github/workflows/publish.yml", "pyproject.toml"
    before = {name: (stub / name).read_bytes() for name in (workflow, pyproject)}

    code, out, err, _ = update(["-b", "-n"], env)
    assert code == 0, err
    lines = out.rstrip("\n").split("\n")
    assert lines[-3:] == ['+version = "0.0.2"', earlier_note(len(older)), "Dry run: nothing was written."]
    assert (out + err).count("earlier template") == 1
    assert {name: (stub / name).read_bytes() for name in before} == before

    code, out, err, _ = update(["-b", "-y"], env)
    assert code == 0, err
    lines = out.split("\n")
    assert lines[lines.index(earlier_note(len(older))) - 1] == '+version = "0.0.2"'
    assert (out + err).count("earlier template") == 1
    wanted = {workflow: before[workflow],
              pyproject: before[pyproject].replace(b'version = "0.0.1"', b'version = "0.0.2"')}
    assert {name: (stub / name).read_bytes() for name in wanted} == wanted
    for name, data in wanted.items():
        assert git.run(["show", f"HEAD:{name}"], stub).stdout.encode("utf-8") == data
    assert git.run(["diff", "--name-only", "HEAD^", "HEAD"], stub).stdout.split() == [pyproject]
    held = [then for name, _, then in CHANGED if then in wanted[name].decode("utf-8").split("\n")]
    assert held == [CHANGED[index][2] for index in older]


def test_update_says_nothing_extra_for_a_stub_from_the_bundled_template(env):
    make_stub(env)
    for argv in (["-b", "-n"], ["-b", "-y"]):
        code, out, err, _ = update(argv, env)
        assert code == 0, err
        assert "earlier template" not in out + err
