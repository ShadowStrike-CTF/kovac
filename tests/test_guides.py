# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""What the guides of ``new`` and ``update`` share: approval first, links, the form's own
fields, one order, and what to do when a publish run fails."""

from __future__ import annotations

import datetime

import pytest
from test_new import CLOCK, FLAGS, STAMP, _full_env, _full_http, _taken, guides, run
from test_update import _full_update, _titles, handover_files, make_stub, registry, update

from kovac.core import handover

BOX = (
    "Internal only. Never commit this file.\n"
    "\n"
    "## Before anything public\n"
    "Get the approval your brand rules need, from whoever keeps them, before the first public step. "
    "Creating the GitHub repository already counts as public.\n"
    "\n"
    "## Done and verified\n"
)
HEADING = "## Before anything public"
#: The words of ``kovac list`` for each step, by the title the step has in a guide.
LISTED = {
    "Create the GitHub repository": "github_repo",
    'Create the "pypi" environment': "pypi_environment",
    "Push the initial commit": "push",
    "Push the commits": "push",
    "Add the pending publisher on PyPI": "trusted_publisher",
    "Tag v0.0.1 to publish": "tag",
    "Push tag v0.0.2 to publish": "tag",
}


def prepared(env, command: str) -> tuple[str, str]:
    """The guide of a prepare run of ``command``, and the version it prepares."""
    if command == "new":
        code, _, err, _ = run([*FLAGS, "--org", "Example-Org"], env, answers=[True])
        assert code == 0, err
        return guides(env)[-1].read_text(encoding="utf-8"), "0.0.1"
    make_stub(env)
    record = registry(env).get("exampletool")
    record.github_org = "Example-Org"
    registry(env).upsert(record)
    code, _, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 0, err
    return handover_files(env, "exampletool.update.*.md")[-1].read_text(encoding="utf-8"), "0.0.2"


both = pytest.mark.parametrize("command", ["new", "update"])


@both
def test_a_prepared_guide_starts_with_the_approval(env, command):
    text, _ = prepared(env, command)
    assert text.count(BOX) == 1


@both
def test_the_steps_follow_the_order_of_the_list(env, command):
    text, _ = prepared(env, command)
    assert [LISTED[title] for title in _titles(text) if title in LISTED] == registry(env).get("exampletool").pending


@both
def test_the_publisher_step_gives_the_link_and_the_fields_of_the_form(env, command):
    text, _ = prepared(env, command)
    assert (
        "# Open https://pypi.org/manage/account/publishing/ and add a pending publisher for GitHub:\n"
        "# PyPI Project Name: exampletool\n"
        "# Owner: Example-Org\n"
        "# Repository name: exampletool\n"
        "# Workflow name: publish.yml\n"
        "# Environment name: pypi\n"
        "```\n"
    ) in text


@both
def test_the_environment_step_gives_the_link(env, command):
    text, _ = prepared(env, command)
    assert (
        "\n# Open https://github.com/Example-Org/exampletool/settings/environments "
        "and add an environment named pypi\n"
    ) in text


@both
def test_the_tag_step_says_that_it_is_final(env, command):
    text, version = prepared(env, command)
    assert (
        f"\nPushing the tag publishes exampletool {version} to PyPI. This is final: the version can never be "
        "used again and its public text cannot be edited.\n"
    ) in text


@both
def test_a_failed_publish_run_has_its_own_stop_condition(env, command):
    text, _ = prepared(env, command)
    assert (
        "- A push is rejected → stop; never force-push.\n"
        "- The publish run fails → do not move, delete or push the tag again. Read the error at "
        "https://github.com/Example-Org/exampletool/actions, fix the setting and re-run the failed job. "
        "If the fix needs a new commit, or PyPI already shows a file for this version, stop.\n"
        "- Any `kovac: error:` line → stop and report it with this guide.\n"
    ) in text


# --- when the approval heading shows ------------------------------------------------

def test_a_run_stopped_before_the_tag_still_shows_the_approval(env, tmp_path):
    bare = _full_env(env, tmp_path)
    code, _, err, _ = run([*FLAGS, "--full"], env, _full_http(bare), answers=[True])
    assert code == 0, err
    assert BOX in guides(env)[-1].read_text(encoding="utf-8")


def test_an_update_stopped_before_the_tag_still_shows_the_approval(env, tmp_path):
    assert _full_update(env, tmp_path, "")[2] == 0
    assert BOX in handover_files(env, "exampletool.update.*.md")[-1].read_text(encoding="utf-8")


def test_a_practice_guide_shows_no_approval(env):
    assert run([*FLAGS, "--dry-run"], env, answers=[True])[0] == 0
    text = guides(env)[-1].read_text(encoding="utf-8")
    assert "(new, DRY-RUN)" in text and HEADING not in text


def test_a_failed_guide_shows_no_approval(env):
    assert run(FLAGS, env, _taken(), answers=[True])[0] != 0
    text = guides(env)[-1].read_text(encoding="utf-8")
    assert "Fix the error, then resume" in text and HEADING not in text


def test_a_completed_guide_shows_no_approval(env, tmp_path):
    assert _full_update(env, tmp_path, "v0.0.2")[2] == 0
    text = handover_files(env, "exampletool.update.*.md")[-1].read_text(encoding="utf-8")
    assert "(update, COMPLETE)" in text and HEADING not in text


# --- the practice guide has its own file name ---------------------------------------

def _new_run(env, *extra: str, minutes: int, http=None) -> int:
    clock = CLOCK + datetime.timedelta(minutes=minutes)
    return run([*FLAGS, *extra], env, http, answers=[True], clock=lambda: clock)[0]


@pytest.mark.parametrize("practice_at", [0, 10], ids=["practice-first", "practice-last"])
def test_the_list_names_the_real_guide_whichever_is_newer(env, practice_at):
    # A practice run of a name that is recorded already is refused, so its guide is written
    # first and then given the later time in its name.
    assert _new_run(env, "--dry-run", minutes=0) == 0
    [practice] = guides(env)
    assert practice.name == f"exampletool.dry-run.{STAMP}.md"
    if practice_at:
        later = handover.sydney_time(CLOCK + datetime.timedelta(minutes=practice_at)).stamp
        practice = practice.rename(practice.with_name(practice.name.replace(STAMP, later)))
    assert _new_run(env, minutes=5) == 0
    [real] = [path for path in guides(env) if path != practice]
    assert real.name.startswith("exampletool.new.")
    code, out, err, _ = run(["list", "exampletool"], env)
    assert code == 0, err
    assert out.endswith(f"The handover guide {real.name} in {real.parent} says how to do each one.\n")


def test_a_failed_practice_run_uses_the_practice_name_too(env):
    assert _new_run(env, "--dry-run", minutes=0, http=_taken()) != 0
    assert [path.name for path in guides(env)] == [f"exampletool.dry-run.{STAMP}.md"]
