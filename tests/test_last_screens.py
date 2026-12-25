# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The last screens of ``new`` and ``update``: short commit ids, and what is still pending."""

from __future__ import annotations

from test_new import FLAGS, git, guides, run, stub_dir
from test_update import _full_update, handover_files, make_stub, registry, update, with_origin

PENDING = (
    "  Pending:  create the GitHub repository, create the pypi environment, push to GitHub, "
    "add the trusted publisher on PyPI, push the tag"
)


def test_new_shows_a_short_commit_id_and_the_guide_keeps_the_full_one(env):
    code, out, err, _ = run(FLAGS, env, answers=[True])
    assert code == 0, err
    head = git(env).head(stub_dir(env))
    assert f"  Commit:   {head[:7]}" in out.split("\n")
    assert head[:8] not in out
    assert f"commit {head}" in guides(env)[-1].read_text(encoding="utf-8")


def test_update_shows_a_short_commit_id_and_the_guide_keeps_the_full_one(env):
    stub = make_stub(env)
    code, out, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 0, err
    head = git(env).head(stub)
    assert (
        f"kovac — exampletool updated locally: public text, version; commit {head[:7]}, "
        "tag v0.0.2 made locally; nothing pushed"
    ) in out.split("\n")
    assert head[:8] not in out
    assert f"commit {head}" in handover_files(env, "exampletool.update.*.md")[-1].read_text(encoding="utf-8")


def test_update_lists_what_is_still_pending_as_its_last_own_line(env):
    make_stub(env)
    code, out, err, _ = update(["-x", "walled", "-y"], env)
    assert code == 0, err
    lines = out.rstrip("\n").split("\n")
    assert lines[-3].startswith("  Report:   ")
    assert lines[-2] == PENDING
    assert lines[-1].startswith("  Handover: ")


def test_a_full_update_lists_only_what_that_run_left(env, tmp_path):
    out = _full_update(env, tmp_path, "")[3]
    assert "  Pending:  create the pypi environment, add the trusted publisher on PyPI, push the tag" in out.split("\n")


def test_update_leaves_the_line_out_when_nothing_is_pending(env, tmp_path):
    stub = make_stub(env)
    with_origin(env, tmp_path, stub)
    record = registry(env).get("exampletool")
    record.pending = ["trusted_publisher", "tag"]
    registry(env).upsert(record)
    code, out, err, _ = update(["-x", "walled", "--full", "-y"], env, answers=["v0.0.2"])
    assert code == 0, err
    assert registry(env).get("exampletool").pending == []
    assert "tagged v0.0.2" in out and "Pending:" not in out
