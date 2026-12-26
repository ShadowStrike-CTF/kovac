# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Exit codes and error messages."""

from __future__ import annotations

import string

import pytest

from kovac.core.errors import ERROR_CLASSES, EXIT_NAMES, MESSAGES, ExitCode, KovacError, error

EXPECTED_CODES = {
    0: "ok",
    1: "internal",
    2: "usage",
    3: "invalid_input",
    4: "pypi_taken",
    5: "github_repo_exists",
    6: "github_auth",
    7: "network",
    8: "github_api",
    9: "git",
    10: "template",
    11: "registry",
    12: "stub_not_found",
    13: "local_conflict",
    14: "config",
    15: "stub_layout",
    16: "stub_state",
    130: "aborted",
}

# Every message key of the error table, with its exit code.
EXPECTED_KEYS = {
    "missing_field": 3, "invalid_field": 3, "pypi_taken": 4, "pypi_unknown": 7,
    "github_repo_exists": 5, "github_repo_renamed": 5, "declined_reuse": 5,
    "github_no_token": 6, "github_auth": 6, "github_forbidden": 6,
    "cannot_create_for_other_user": 6, "github_rate_limited": 7, "github_network": 7,
    "github_owner_not_found": 8, "github_server": 8, "github_unexpected": 8,
    "git_missing": 9, "git_too_old": 9, "git_identity": 9, "git_failed": 9,
    "template_not_found": 10, "template_invalid": 10, "template_leftover": 10,
    "template_internal_marker": 10, "registry_corrupt": 11, "registry_newer": 11,
    "registry_write": 11, "stub_not_found": 12, "target_exists": 13,
    "already_registered": 13, "journal_exists": 13, "no_journal": 13, "journal_corrupt": 13, "snapshot_exists": 13, "not_registered": 12, "record_not_registered": 12, "list_not_registered": 12, "adopt_no_folder": 12, "adopt_working_tool": 15, "adopt_no_git": 12, "stubs_dir_unset": 2, "dirty_tree": 13,
    "diverged": 13, "tag_conflict": 13, "config_parse": 14, "trailer_invalid": 14, "message_marker": 10, "markers_missing": 14,
    "layout_unrecognised": 15, "layout_disagree": 15, "handover_in_repo": 13,
    "aborted": 130, "done_no_terminal": 130, "public_no_terminal": 130, "internal": 1,
    # Messages the table leaves unwritten, worded for this build.
    "rules_invalid": 10, "template_drift": 10, "template_hash": 10,
    "template_unsafe_member": 10, "template_output": 10, "stub_state": 16,
    "rule_refused": 3,
    "setup_write": 14,
    "verify_network": 7, "verify_not_published": 12, "verify_no_tag": 16, "verify_no_tag_copy": 9,
    "verify_differs": 16, "verify_other_publisher": 16,
}


def test_every_exit_code_is_defined_once_with_its_name():
    assert {int(c): n for c, n in EXIT_NAMES.items()} == EXPECTED_CODES
    assert sorted(int(c) for c in ExitCode) == sorted(EXPECTED_CODES)


def test_every_error_code_has_one_error_class():
    for code in ExitCode:
        if code in (ExitCode.OK, ExitCode.USAGE):
            continue  # success, and argparse's own usage errors
        assert ERROR_CLASSES[code].exit_code == code


def test_message_table_keys_and_codes():
    assert {k: int(v.code) for k, v in MESSAGES.items()} == EXPECTED_KEYS


def _placeholders(text: str) -> set[str]:
    return {field for _, field, _, _ in string.Formatter().parse(text) if field}


@pytest.mark.parametrize("key", sorted(EXPECTED_KEYS))
def test_error_factory_builds_the_right_class(key):
    spec = MESSAGES[key]
    names = _placeholders(spec.text) | _placeholders(spec.hint or "")
    exc = error(key, **{n: f"<{n}>" for n in names})
    assert isinstance(exc, KovacError)
    assert exc.exit_code == spec.code
    assert exc.key == key


def test_exact_text_examples():
    exc = error("registry_corrupt", path="/x/registry.json", reason="Expecting value")
    assert exc.message == "Registry /x/registry.json is not valid JSON (Expecting value); it was not modified."
    assert exc.hint == "Fix or move the file, then re-run."
    exc = error("pypi_unknown", slug="canalis", reason="timed out")
    assert exc.message == 'Could not check PyPI for "canalis": timed out.'
    assert exc.exit_code == 7
    assert error("aborted").message == "Aborted — nothing further was changed."
    exc = error("stubs_dir_unset", config_path="/x/config.toml")
    assert exc.message == ("No stubs folder is set. Add a line like stubs_dir = '<folder>' to /x/config.toml "
                           "(create the file, and its folder, if they do not exist), or pass --stubs-dir. "
                           "Nothing was listed.")
    assert exc.hint is None
    assert exc.exit_code == 2


def test_the_trailer_hint_names_only_the_variable():
    exc = error("trailer_invalid", reason="it contains <, > or a line break")
    assert exc.hint == "Set KOVAC_TRAILER_MODEL to one plain line, or leave it unset for no trailer."


def test_values_are_not_reinterpreted():
    exc = error("invalid_field", field="Display name", error="{slug} {0}")
    assert exc.message == "Display name: {slug} {0}"
