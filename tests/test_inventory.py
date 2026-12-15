# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The stock-take: stub folders against development repos, read only.

Every folder name and note here is made up.
"""

from __future__ import annotations

import datetime
import io
import json

import pytest
from conftest import needs_sydney_zone, remove_tree
from fakes import FakeHttp
from stubhelp import dev_repo, git_stub

from kovac.cli.main import main
from kovac.core import inventory as inv
from kovac.core.git import GitRunner
from kovac.core.models import HistoryEntry, StubRecord
from kovac.core.registry import Registry

REMOTE = "https://github.com/Example-Org/exampletool.git"


def kovac_record(slug: str, version: str = "0.0.1", action: str = "adopt", public_text: str = "walled") -> StubRecord:
    return StubRecord(
        slug=slug, import_name=slug.replace("-", "_"), display_name="Example Tool", tier=4, origin="c",
        owner="shadowstrike", family=None, public_text=public_text, released_text=None, rules_version="6",
        version=version, github_org="Example-Org", repo=slug, github_url=f"https://github.com/Example-Org/{slug}",
        local_path=None, template_version=None, created_at="2026-12-01T10:00:00+00:00",
        updated_at="2026-12-01T10:00:00+00:00", last_tag=None,
        history=[HistoryEntry(action, "2026-12-01T10:00:00+00:00", version, [], None, None, "1.0.0")],
    )


@pytest.fixture
def disk(tmp_path, git_env):
    """A made-up stubs folder and scan root."""
    stubs, root = tmp_path / "stubs", tmp_path / "devroot"
    stubs.mkdir()
    root.mkdir()
    return stubs, root, git_env


def take(stubs, roots, env, records=(), notes=None):
    notes = notes or {}
    return inv.take(stubs, roots, list(records), inv.read_only_git(env),
                    note_for=lambda name: notes.get(name.casefold()))


def by_folder(result, folder):
    return next(row for row in result.rows if row.folder == folder)


def test_repo_name_from_url():
    for url in ("https://github.com/Example-Org/ExampleTool.git", "git@github.com:Example-Org/ExampleTool.git",
                "ssh://git@github.com/Example-Org/ExampleTool/", "C:\\made\\up\\ExampleTool.git", "ExampleTool"):
        assert inv.repo_name_from_url(url) == "ExampleTool"
    assert inv.repo_name_from_url(None) is None
    assert inv.repo_name_from_url("") is None


def test_in01_groups_in_order_and_sorted(disk):
    stubs, root, env = disk
    for slug in ("zetatool", "exampletool", "othertool"):
        git_stub(env, stubs / slug, slug=slug)
    dev_repo(env, root / "thirdtool")
    result = take(stubs, [root], env, records=[kovac_record("othertool")])
    assert [(r.group, r.folder) for r in result.rows] == [
        (inv.GROUP_BEFORE, "exampletool"), (inv.GROUP_BEFORE, "zetatool"),
        (inv.GROUP_KOVAC, "othertool"),
        (inv.GROUP_DEV, "thirdtool"),
    ]


def test_in02_engine_folder_is_a_dev_repo_with_no_stub(disk):
    stubs, root, env = disk
    git_stub(env, stubs / "exampletool")
    dev_repo(env, root / "exampletool_engine")
    result = take(stubs, [root], env)
    stub = by_folder(result, "exampletool")
    assert stub.development == inv.STUB_ONLY and stub.dev_repos == []
    engine = by_folder(result, "exampletool_engine")
    assert engine.group == inv.GROUP_DEV and engine.status == "no stub"


def test_in03_name_match_ignores_case(disk):
    stubs, root, env = disk
    git_stub(env, stubs / "exampletool")
    dev_repo(env, root / "ExampleTool")
    result = take(stubs, [root], env)
    assert by_folder(result, "exampletool").dev_repos == [str(root / "ExampleTool")]
    assert result.group(inv.GROUP_DEV) == []


def test_in04_local_when_the_matching_repo_has_no_remote(disk):
    stubs, root, env = disk
    git_stub(env, stubs / "exampletool", remote=REMOTE)
    dev_repo(env, root / "exampletool")
    assert by_folder(take(stubs, [root], env), "exampletool").development == inv.LOCAL


def test_in05_cloud_when_the_stub_carries_development(disk):
    stubs, root, env = disk
    git_stub(env, stubs / "exampletool", extra={"src/exampletool/core.py": "x = 1\n"})
    assert by_folder(take(stubs, [root], env), "exampletool").development == inv.CLOUD


def test_in06_cloud_when_the_matching_repo_has_the_same_github_repo(disk):
    stubs, root, env = disk
    git_stub(env, stubs / "exampletool", remote=REMOTE)
    dev_repo(env, root / "exampletool", remote="git@github.com:Example-Org/ExampleTool.git")
    row = by_folder(take(stubs, [root], env), "exampletool")
    assert row.development == inv.CLOUD
    assert row.github_repo == "exampletool"


def test_in07_local_and_cloud(disk, tmp_path):
    stubs, root, env = disk
    other = tmp_path / "devroot2"
    other.mkdir()
    git_stub(env, stubs / "exampletool", remote=REMOTE)
    dev_repo(env, root / "exampletool")
    dev_repo(env, other / "exampletool", remote=REMOTE)
    row = by_folder(take(stubs, [root, other], env), "exampletool")
    assert row.development == inv.BOTH
    assert row.dev_repos == [str(root / "exampletool"), str(other / "exampletool")]


def test_in08_a_match_on_another_github_repo_is_named_never_stub_only(disk):
    stubs, root, env = disk
    git_stub(env, stubs / "exampletool", remote=REMOTE)
    dev_repo(env, root / "exampletool", remote="https://github.com/Example-Org/othertool.git")
    row = by_folder(take(stubs, [root], env), "exampletool")
    assert row.development == inv.OTHER_REPO == "found, other GitHub repo"
    assert row.dev_repos == [str(root / "exampletool")]


def test_stub_only_means_no_development_repo_was_found(disk):
    stubs, root, env = disk
    git_stub(env, stubs / "exampletool", remote=REMOTE)
    row = by_folder(take(stubs, [root], env), "exampletool")
    assert (row.development, row.dev_repos) == (inv.STUB_ONLY, [])


def test_no_git_folder_with_nothing_found_is_none_found_never_stub_only(disk):
    stubs, root, env = disk
    (stubs / "othertool").mkdir()
    row = by_folder(take(stubs, [root], env), "othertool")
    assert (row.git, row.status) == (False, "no git")
    assert (row.development, row.dev_repos) == (inv.NONE_FOUND, []) and row.development == "none found"


def test_no_git_folder_whose_match_has_a_remote_is_found_not_compared(disk):
    stubs, root, env = disk
    (stubs / "othertool").mkdir()
    dev_repo(env, root / "othertool", remote="https://github.com/Example-Org/othertool.git")
    row = by_folder(take(stubs, [root], env), "othertool")
    assert row.development == inv.NOT_COMPARED == "found, not compared (no git)"
    assert row.dev_repos == [str(root / "othertool")]


def test_in09_no_scan_roots_is_not_checked(disk):
    stubs, _, env = disk
    git_stub(env, stubs / "exampletool", extra={"src/exampletool/core.py": "x = 1\n"})
    row = by_folder(take(stubs, [], env), "exampletool")
    assert row.development == inv.NOT_CHECKED
    assert row.development_shown == "not checked (no scan roots)"


def test_in10_no_git_folder_keeps_its_note_and_still_matches(disk):
    stubs, root, env = disk
    (stubs / "othertool").mkdir()
    (stubs / "othertool" / "README.md").write_text("made up\n", encoding="utf-8")
    dev_repo(env, root / "othertool")
    result = take(stubs, [root], env, notes={"othertool": "made-up note"})
    row = by_folder(result, "othertool")
    assert (row.git, row.status, row.note) == (False, "no git", "made-up note")
    assert row.status_shown == "no git — made-up note"
    assert row.head is None and row.github_repo is None and not row.made_by_kovac
    assert row.development == inv.LOCAL and row.dev_repos == [str(root / "othertool")]
    assert result.recordable() == []


def test_in10b_dev_repo_with_no_stub_shows_its_note(disk):
    stubs, root, env = disk
    dev_repo(env, root / "exampletool_engine")
    row = by_folder(take(stubs, [root], env, notes={"exampletool_engine": "made-up note"}), "exampletool_engine")
    assert row.status_shown == "no stub — made-up note"


@pytest.mark.parametrize(
    "file_version, record, expected",
    [
        ("0.0.1", None, "not adopted"),
        ("1.0.0", None, "not adopted; at 1.0.0: 0.1.0 or above needs a decision by whoever keeps your brand rules first"),
        ("0.0.1", kovac_record("exampletool"), "kovac can update it"),
        ("0.0.2", kovac_record("exampletool"), "versions differ (registry 0.0.1, pyproject.toml 0.0.2)"),
        ("1.0.0", kovac_record("exampletool", "1.0.0"), "at 1.0.0: 0.1.0 or above needs a decision by whoever keeps your brand rules first"),
        ("0.0.1", kovac_record("exampletool", public_text="released"), "released: kovac will not update it"),
        ("0.0.1", kovac_record("exampletool", action="update"), "not adopted"),
    ],
)
def test_in11_status_reasons(disk, file_version, record, expected):
    stubs, _, env = disk
    git_stub(env, stubs / "exampletool", version=file_version)
    result = take(stubs, [], env, records=[record] if record else [])
    assert by_folder(result, "exampletool").status == expected


def test_in11b_facts_read_from_git_and_pyproject(disk):
    stubs, _, env = disk
    git_stub(env, stubs / "exampletool", remote=REMOTE)
    (stubs / "exampletool" / "README.md").write_text("changed\n", encoding="utf-8")
    row = by_folder(take(stubs, [], env), "exampletool")
    head = GitRunner(env).run(["log", "-1", "--format=%h"], stubs / "exampletool").stdout.strip()
    assert (row.slug, row.version, row.head, row.commit_count, row.clean) == ("exampletool", "0.0.1", head, 1, False)
    assert row.head_date and row.head_date[:4].isdigit()


def test_in11c_slug_from_pyproject_not_the_folder_name(disk):
    stubs, root, env = disk
    git_stub(env, stubs / "Example-Folder", slug="exampletool")
    dev_repo(env, root / "exampletool")
    row = by_folder(take(stubs, [root], env), "Example-Folder")
    assert row.slug == "exampletool" and row.dev_repos == [str(root / "exampletool")]


def test_in11d_missing_folders_are_reported_not_raised(tmp_path, git_env):
    result = take(tmp_path / "nowhere", [tmp_path / "noroot"], git_env)
    assert not result.stubs_dir_found
    assert result.missing_roots == [tmp_path / "noroot"]
    assert result.rows == []


def test_in16_nothing_in_any_repo_changes(disk):
    stubs, root, env = disk
    stub = git_stub(env, stubs / "exampletool", remote=REMOTE)
    dev = dev_repo(env, root / "exampletool")
    (stub / "README.md").write_text("changed\n", encoding="utf-8")

    def state(folder):
        files = sorted(p for p in folder.rglob("*") if p.is_file())
        return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in files}

    before = {folder: state(folder) for folder in (stub, dev)}
    take(stubs, [root], env)
    assert {folder: state(folder) for folder in (stub, dev)} == before


def test_in17_every_git_call_runs_without_optional_locks(disk):
    stubs, root, env = disk
    git_stub(env, stubs / "exampletool")
    dev_repo(env, root / "exampletool")
    seen = []
    git = inv.read_only_git(env, observer=seen.append)
    assert git.env["GIT_OPTIONAL_LOCKS"] == "0"
    inv.take(stubs, [root], [], git)
    commands = {line.split()[1] for line in seen}
    assert commands <= {"remote", "log", "rev-list", "status", "ls-files"}


# --- the command ---------------------------------------------------------------------

CLOCK = datetime.datetime(2026, 12, 4, 1, 2, 3, tzinfo=datetime.UTC)  # 12:02:03 in Sydney


class NoNetwork(FakeHttp):
    def request(self, *args, **kwargs):
        raise AssertionError("inventory made a network call")


def run_cli(argv, env, clock=CLOCK):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, env=env, http=NoNetwork(), out=out, err=err, clock=lambda: clock)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def cli_disk(disk, tmp_path):
    """The made-up disk plus a kovac home with a config naming it, and no marker list."""
    stubs, root, env = disk
    home = tmp_path / "kovac_home"
    home.mkdir()
    env = {**env, "KOVAC_HOME": str(home), "KOVAC_HANDOVER_DIR": str(tmp_path / "handovers")}
    (home / "config.toml").write_text(
        f'stubs_dir = "{stubs.as_posix()}"\nscan_roots = ["{root.as_posix()}"]\n'
        '[folder_notes]\nothertool = "made-up note"\n', encoding="utf-8")
    git_stub(env, stubs / "exampletool", remote=REMOTE)
    git_stub(env, stubs / "zetatool", slug="zetatool", version="1.0.0")
    (stubs / "othertool").mkdir()
    dev_repo(env, root / "exampletool")
    dev_repo(env, root / "exampletool_engine")
    return stubs, root, env, home


def test_inventory_on_a_narrow_screen_shows_one_block_per_row(cli_disk):
    _, _, env, _ = cli_disk
    out, err = io.StringIO(), io.StringIO()
    assert main(["inventory"], env=env, http=NoNetwork(), out=out, err=err, clock=lambda: CLOCK, width=80) == 0
    lines = out.getvalue().split("\n")
    start = lines.index("  othertool")
    assert lines[start:start + 9] == [
        "  othertool",
        "    Git:          no git",
        "    GitHub repo:  -",
        "    Version:      -",
        "    HEAD:         -",
        "    Development:  none found",
        "    Dev repos:    -",
        "    Status:       no git — made-up note",
        "",
    ]
    assert not any(line.lstrip().startswith("SLUG ") for line in lines)


def test_no_git_row_on_screen_says_no_git_and_none_found(cli_disk):
    _, _, env, _ = cli_disk
    code, out, err = run_cli(["inventory"], env)
    assert code == 0, err
    [row] = [line.split() for line in out.split("\n") if line.strip().startswith("othertool")]
    assert row[:3] == ["othertool", "no", "git"]
    line = next(line for line in out.split("\n") if line.strip().startswith("othertool"))
    assert "  none found  " in line and "stub only" not in line


@needs_sydney_zone
def test_in12_table_on_screen_and_in_the_file(cli_disk, tmp_path):
    stubs, root, env, home = cli_disk
    code, out, err = run_cli(["inventory"], env)
    assert code == 0, err
    lines = out.split("\n")
    assert lines[0] == f"Stubs folder: {stubs.resolve()}"
    assert lines[1] == f"Scan roots: {root.resolve()}"
    assert [line for line in lines if line and not line.startswith(" ")][2:5] == [
        "Made before kovac (3)", "Made by kovac (0)", "Development repos with no stub (1)",
    ]
    assert any("exampletool" in line and "local" in line and "not adopted" in line for line in lines)
    assert any("othertool" in line and "no git — made-up note" in line for line in lines)
    assert any("zetatool" in line and "at 1.0.0: 0.1.0 or above needs a decision by whoever keeps your brand rules first" in line for line in lines)
    assert any(line.strip().startswith("exampletool_engine") and "no stub" in line for line in lines)
    assert 'To let kovac update a stub made before kovac, run "kovac adopt SLUG".' in lines
    files = sorted((tmp_path / "handovers").glob("inventory.*.md"))
    assert [f.name for f in files] == ["inventory.20261204-120203.md"]
    assert f"Inventory file: {files[0]}" in lines
    text = files[0].read_text(encoding="utf-8")
    assert text.startswith("# kovac inventory — 2026-12-04 12:02 Sydney time\n")
    assert "Internal only. Never commit this file." in text
    assert "| Slug | Git | GitHub repo | Version | HEAD | Development | Dev repos | Status |" in text
    assert "## Development repos with no stub (1)" in text
    assert "no git — made-up note" in text
    run_cli(["inventory"], env)
    assert len(list((tmp_path / "handovers").glob("inventory.*.md"))) == 2


def test_in12b_file_never_inside_a_repo(cli_disk):
    stubs, _, env, _ = cli_disk
    env = {**env, "KOVAC_HANDOVER_DIR": str(stubs / "exampletool" / "notes")}
    code, out, err = run_cli(["inventory"], env)
    assert code == 0
    assert f"The inventory file was not written: {stubs / 'exampletool' / 'notes'} is inside" in err
    assert not (stubs / "exampletool" / "notes").exists()
    assert "Inventory file:" not in out


def test_in09b_no_scan_roots_says_how_to_add_them(cli_disk, tmp_path):
    stubs, _, env, home = cli_disk
    (home / "config.toml").write_text(f'stubs_dir = "{stubs.as_posix()}"\n', encoding="utf-8")
    code, out, _ = run_cli(["inventory"], env)
    assert code == 0
    assert "Scan roots: none set, so development was not checked." in out
    assert f"  To compare with your development repos, add a line like scan_roots = ['<folder>'] to {home.resolve() / 'config.toml'}." in out
    assert "not checked (no scan roots)" in out
    assert "Development repos with no stub (0)" in out


def test_in09c_flags_replace_the_config_folders(cli_disk, tmp_path):
    stubs, root, env, _ = cli_disk
    empty = tmp_path / "empty"
    empty.mkdir()
    code, out, err = run_cli(["inventory", "--stubs-dir", str(empty), "--scan-root", str(root),
                              "--scan-root", str(tmp_path / "missing")], env)
    assert code == 0
    assert f"Stubs folder: {empty.resolve()}" in out
    assert "Made before kovac (0)" in out
    assert f"Scan root {(tmp_path / 'missing').resolve()} does not exist; it was skipped." in err
    assert "Development repos with no stub (2)" in out


def test_in09d_missing_stubs_folder_says_what_to_set(cli_disk, tmp_path):
    _, _, env, home = cli_disk
    code, out, _ = run_cli(["inventory", "--stubs-dir", str(tmp_path / "nowhere")], env)
    assert code == 0
    config = home.resolve() / "config.toml"
    assert (f"  This folder does not exist. To look in another one, add a line like stubs_dir = '<folder>' to "
            f"{config}, or pass --stubs-dir.") in out


def test_in13_json_rows(cli_disk):
    _, root, env, _ = cli_disk
    code, out, err = run_cli(["inventory", "--json"], env)
    assert code == 0
    rows = json.loads(out)
    assert [(r["group"], r["folder"]) for r in rows] == [
        ("Made before kovac", "exampletool"), ("Made before kovac", "othertool"),
        ("Made before kovac", "zetatool"), ("Development repos with no stub", "exampletool_engine"),
    ]
    first = rows[0]
    assert set(first) == {"group", "folder", "path", "slug", "git", "github_repo", "version", "head", "head_date",
                          "commit_count", "clean", "made_by_kovac", "development", "dev_repos", "status", "note"}
    assert (first["development"], first["dev_repos"]) == ("local", [str(root.resolve() / "exampletool")])
    assert rows[1]["note"] == "made-up note" and rows[1]["git"] is False
    assert "Stubs folder:" in err and "Inventory file:" in err


def test_in14_record_writes_only_the_inventory_section(cli_disk, tmp_path):
    _, _, env, home = cli_disk
    registry = Registry.at_home(home)
    code, out, _ = run_cli(["inventory", "--record"], env)
    assert code == 0
    rows = registry.inventory()
    assert [r["slug"] for r in rows] == ["exampletool", "zetatool"]  # never the folder with no git
    assert set(rows[0]) == {"slug", "path", "git", "github_repo", "version", "head", "head_date",
                            "commit_count", "development", "dev_repos", "recorded_at"}
    assert rows[0]["recorded_at"] == "2026-12-04T01:02:03+00:00"
    assert registry.all() == []
    assert f"Registry: inventory section replaced in {registry.path} (2 stub folders recorded)." in out
    remove_tree(tmp_path / "stubs" / "zetatool")
    run_cli(["inventory", "--record"], env)
    assert [r["slug"] for r in registry.inventory()] == ["exampletool"]


def test_in14b_report_only_writes_no_registry(cli_disk):
    _, _, env, home = cli_disk
    assert run_cli(["inventory"], env)[0] == 0
    assert not (home / "registry.json").exists()


def test_in15_unreadable_registry_or_config(cli_disk, tmp_path):
    _, _, env, home = cli_disk
    (home / "registry.json").write_text("{not json", encoding="utf-8")
    code, _, err = run_cli(["inventory", "--record"], env)
    assert code == 11 and "is not valid JSON" in err
    assert (home / "registry.json").read_text(encoding="utf-8") == "{not json"
    assert not (tmp_path / "handovers").exists()
    (home / "registry.json").unlink()
    (home / "config.toml").write_text("scan_roots = \n", encoding="utf-8")
    code, _, err = run_cli(["inventory"], env)
    assert code == 14 and "is not valid TOML" in err


def test_in18_needs_no_marker_list(cli_disk):
    _, _, env, home = cli_disk
    assert not (home / "internal_markers.txt").exists()
    code, out, err = run_cli(["inventory"], env)
    assert code == 0, err
    assert "Internal-marker list" not in out + err


@needs_sydney_zone
def test_fx_head_date_in_sydney_with_its_label(disk):
    stubs, _, env = disk
    env = {**env, "GIT_COMMITTER_DATE": "2026-12-01T23:30:00+00:00"}
    git_stub(env, stubs / "exampletool")
    row = by_folder(take(stubs, [], env), "exampletool")
    assert inv.cells(row)[4] == f"{row.head} 2026-12-02 Sydney"


def test_hc_first_run_with_no_config_says_what_to_set(tmp_path, git_env):
    home, here = tmp_path / "home", tmp_path / "terminal"
    here.mkdir()
    env = {**git_env, "KOVAC_HOME": str(home), "KOVAC_WORKSPACE": str(here)}
    code, out, _ = run_cli(["inventory"], env)
    assert code == 0
    config = home.resolve() / "config.toml"
    assert (f"  No stub folders here. If your stubs are in another folder, add a line like stubs_dir = '<folder>' "
            f"to {config}, or pass --stubs-dir.") in out
    assert (f"  {config} does not exist yet: create it as a plain text file. "
            "Write folder paths in single quotes; on Windows, \\ or / both work.") in out


@pytest.fixture
def nothing_set(tmp_path, git_env, monkeypatch):
    """A first run: an empty kovac home, no config, no workspace, and a current folder
    holding two folders that are not stubs."""
    home, here = tmp_path / "home", tmp_path / "terminal"
    for name in ("dev", "stubs"):
        (here / name).mkdir(parents=True)
        (here / name / "notes.txt").write_text("made-up\n", encoding="utf-8")
    monkeypatch.chdir(here)
    return home, here, {**git_env, "KOVAC_HOME": str(home)}


@pytest.mark.parametrize("flags", [[], ["--json"], ["--record"]])
def test_hc_no_stubs_folder_set_refuses_and_lists_nothing(nothing_set, flags):
    home, _, env = nothing_set
    code, out, err = run_cli(["inventory", *flags], env)
    assert code == 2
    assert out == ""
    assert err == ("kovac: error: No stubs folder is set. Add a line like stubs_dir = '<folder>' to "
                   f"{home.resolve() / 'config.toml'} (create the file, and its folder, if they do not exist), "
                   "or pass --stubs-dir. Nothing was listed.\n")
    assert not (home / "handovers").exists()
    assert not (home / "registry.json").exists()


def test_hc_an_empty_workspace_variable_does_not_count_as_set(nothing_set):
    home, _, env = nothing_set
    code, out, err = run_cli(["inventory"], {**env, "KOVAC_WORKSPACE": ""})
    assert (code, out) == (2, "")
    assert err.startswith("kovac: error: No stubs folder is set.")


def test_hc_workspace_in_config_still_counts_as_set(nothing_set):
    home, here, env = nothing_set
    home.mkdir()
    (home / "config.toml").write_text(f'workspace = "{(here / "stubs").as_posix()}"\n', encoding="utf-8")
    code, out, err = run_cli(["inventory"], env)
    assert code == 0, err
    assert out.split("\n")[0] == f"Stubs folder: {(here / 'stubs').resolve()}"


def test_hc_stubs_dir_flag_works_with_nothing_else_set(nothing_set):
    _, here, env = nothing_set
    code, out, err = run_cli(["inventory", "--stubs-dir", str(here / "stubs")], env)
    assert code == 0, err
    assert out.split("\n")[0] == f"Stubs folder: {(here / 'stubs').resolve()}"


def test_hc_folder_notes_tip_only_until_notes_exist(cli_disk):
    _, _, env, home = cli_disk
    tip = "To show a note on a folder's row, add these lines to"
    assert tip not in run_cli(["inventory"], env)[1]
    text = (home / "config.toml").read_text(encoding="utf-8").split("[folder_notes]")[0]
    (home / "config.toml").write_text(text, encoding="utf-8")
    out = run_cli(["inventory"], env)[1]
    assert f"{tip} {home.resolve() / 'config.toml'}:\n  [folder_notes]\n  folder-name = 'your note'\n" in out
    assert "does not exist yet" not in out
