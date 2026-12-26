# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Exit codes, error messages and the KovacError hierarchy.

Each error carries an exit code, a message key, the rendered message and an
optional hint. The CLI decides how to show them; this module never prints.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Any


class ExitCode(IntEnum):
    OK = 0
    INTERNAL = 1
    USAGE = 2
    INVALID_INPUT = 3
    PYPI_TAKEN = 4
    GITHUB_REPO_EXISTS = 5
    GITHUB_AUTH = 6
    NETWORK = 7
    GITHUB_API = 8
    GIT = 9
    TEMPLATE = 10
    REGISTRY = 11
    STUB_NOT_FOUND = 12
    LOCAL_CONFLICT = 13
    CONFIG = 14
    STUB_LAYOUT = 15
    STUB_STATE = 16
    ABORTED = 130


#: Short name of each exit code, as the command reference names them.
EXIT_NAMES: dict[ExitCode, str] = {
    ExitCode.OK: "ok",
    ExitCode.INTERNAL: "internal",
    ExitCode.USAGE: "usage",
    ExitCode.INVALID_INPUT: "invalid_input",
    ExitCode.PYPI_TAKEN: "pypi_taken",
    ExitCode.GITHUB_REPO_EXISTS: "github_repo_exists",
    ExitCode.GITHUB_AUTH: "github_auth",
    ExitCode.NETWORK: "network",
    ExitCode.GITHUB_API: "github_api",
    ExitCode.GIT: "git",
    ExitCode.TEMPLATE: "template",
    ExitCode.REGISTRY: "registry",
    ExitCode.STUB_NOT_FOUND: "stub_not_found",
    ExitCode.LOCAL_CONFLICT: "local_conflict",
    ExitCode.CONFIG: "config",
    ExitCode.STUB_LAYOUT: "stub_layout",
    ExitCode.STUB_STATE: "stub_state",
    ExitCode.ABORTED: "aborted",
}


@dataclass(frozen=True)
class MessageSpec:
    code: ExitCode
    text: str
    hint: str | None = None


#: Every error message kovac can raise, by key.
MESSAGES: dict[str, MessageSpec] = {
    "missing_field": MessageSpec(
        ExitCode.INVALID_INPUT,
        "{field} is required (missing flag {flag} and --no-input is set).",
    ),
    "invalid_field": MessageSpec(ExitCode.INVALID_INPUT, "{field}: {error}"),
    "rule_refused": MessageSpec(ExitCode.INVALID_INPUT, "{reason}"),
    "pypi_taken": MessageSpec(
        ExitCode.PYPI_TAKEN,
        '"{slug}" is already on PyPI — owners: {owners}; latest {version}, last upload {date}.',
        "Choose another name, or re-run with --force if this project is yours.",
    ),
    "pypi_unknown": MessageSpec(
        ExitCode.NETWORK,
        'Could not check PyPI for "{slug}": {reason}.',
        "Check your connection, or re-run with: kovac new {slug} --resume --force",
    ),
    "github_repo_exists": MessageSpec(
        ExitCode.GITHUB_REPO_EXISTS,
        "Repository {org}/{repo} already exists and is not empty.",
        'Pick another --repo, or use "kovac update" if this is an existing stub.',
    ),
    "github_repo_renamed": MessageSpec(
        ExitCode.GITHUB_REPO_EXISTS,
        "Repository {org}/{repo} redirects to another name.",
        "Pick another --repo.",
    ),
    "declined_reuse": MessageSpec(
        ExitCode.GITHUB_REPO_EXISTS, "Not using existing repository {org}/{repo}."
    ),
    "github_no_token": MessageSpec(
        ExitCode.GITHUB_AUTH,
        "GITHUB_TOKEN is not set.",
        "Create a fine-grained token for {org} with Administration read/write and Contents read "
        "(to check that a private repository is empty, kovac lists its commits). "
        "Pushes use git's own sign-in, not this token. Then set GITHUB_TOKEN.",
    ),
    "github_auth": MessageSpec(
        ExitCode.GITHUB_AUTH,
        "GitHub rejected the token (401).",
        "The token may be expired or mistyped.",
    ),
    "github_forbidden": MessageSpec(
        ExitCode.GITHUB_AUTH,
        "GitHub refused {action} on {org} (403): {gh_message}",
        "Check token permissions and, for an organisation, SSO authorisation of the token.",
    ),
    "cannot_create_for_other_user": MessageSpec(
        ExitCode.GITHUB_AUTH,
        "{org} is a user account and the token belongs to {login}; repositories can "
        "only be created for the token's own user.",
    ),
    "github_rate_limited": MessageSpec(
        ExitCode.NETWORK,
        "GitHub rate limit reached; resets at {local_time}.",
        "Wait, then re-run with --resume.",
    ),
    "github_network": MessageSpec(
        ExitCode.NETWORK,
        "Could not reach GitHub: {reason}.",
        "Re-run with --resume when the connection is back.",
    ),
    "github_owner_not_found": MessageSpec(
        ExitCode.GITHUB_API,
        'GitHub owner "{org}" not found.',
        "Check --org / KOVAC_GITHUB_ORG.",
    ),
    "github_server": MessageSpec(
        ExitCode.GITHUB_API,
        "GitHub server error ({status}) during {action}.",
        "Re-run with --resume.",
    ),
    "github_unexpected": MessageSpec(
        ExitCode.GITHUB_API,
        "Unexpected GitHub response {status} during {action}: {gh_message}",
    ),
    "git_missing": MessageSpec(
        ExitCode.GIT,
        "git was not found on PATH.",
        "Install Git (Windows: Git for Windows) and reopen the terminal.",
    ),
    "git_too_old": MessageSpec(
        ExitCode.GIT, "git {found} is too old; kovac needs 2.28 or newer."
    ),
    "git_identity": MessageSpec(
        ExitCode.GIT,
        "git user.name / user.email are not set.",
        'Run: git config --global user.name "…" and git config --global user.email "…"',
    ),
    "git_failed": MessageSpec(
        ExitCode.GIT, "git {subcommand} failed: {stderr_last_line}", "{step_hint}"
    ),
    "template_not_found": MessageSpec(
        ExitCode.TEMPLATE,
        "Template not found at {path}.",
        "Check --template / KOVAC_TEMPLATE_DIR.",
    ),
    "template_invalid": MessageSpec(
        ExitCode.TEMPLATE, "Template at {path} is missing {file}."
    ),
    "template_leftover": MessageSpec(
        ExitCode.TEMPLATE,
        "Placeholder {token} remains in {file} after substitution.",
        "The template contains a placeholder kovac does not know.",
    ),
    "template_internal_marker": MessageSpec(
        ExitCode.TEMPLATE,
        "{file} line {line} contains internal-only text that must not be published.",
    ),
    "template_drift": MessageSpec(
        ExitCode.TEMPLATE,
        "Template file {file} does not match the expected layout: {edit} matched "
        "{n} times (expected {m}).",
    ),
    "template_hash": MessageSpec(
        ExitCode.TEMPLATE, "Bundled template {name} failed its SHA-256 check."
    ),
    "template_unsafe_member": MessageSpec(
        ExitCode.TEMPLATE, "Template archive {path} has an unsafe member {name}."
    ),
    "template_output": MessageSpec(
        ExitCode.TEMPLATE, "Rendered stub check failed: {reason}."
    ),
    "rules_invalid": MessageSpec(
        ExitCode.TEMPLATE, "Brand rules file {path} is invalid: {reason}."
    ),
    "registry_corrupt": MessageSpec(
        ExitCode.REGISTRY,
        "Registry {path} is not valid JSON ({reason}); it was not modified.",
        "Fix or move the file, then re-run.",
    ),
    "registry_newer": MessageSpec(
        ExitCode.REGISTRY,
        "Registry {path} was written by a newer kovac (schema {n}).",
        "Upgrade kovac.",
    ),
    "registry_write": MessageSpec(
        ExitCode.REGISTRY,
        "Could not write registry {path}: {reason}.",
        "Add this entry manually:\n{entry}",
    ),
    "stub_not_found": MessageSpec(
        ExitCode.STUB_NOT_FOUND,
        'No stub "{slug}" found locally or at github.com/{org}/{repo}.',
        "Pass --path to a local clone, or --org if it lives elsewhere.",
    ),
    "not_registered": MessageSpec(
        ExitCode.STUB_NOT_FOUND,
        "\"{slug}\" is not in kovac's registry.",
        'A stub made before kovac must be adopted first: run "kovac adopt {slug}". '
        "kovac changes only name-holding stubs, never a working tool.",
    ),
    "list_not_registered": MessageSpec(
        ExitCode.STUB_NOT_FOUND,
        "\"{slug}\" is not in kovac's registry.",
        "Run kovac list to see the stubs recorded on this machine.",
    ),
    "record_not_registered": MessageSpec(
        ExitCode.STUB_NOT_FOUND,
        "\"{slug}\" is not in kovac's registry.",
        'A stub made before kovac must be adopted first: run "kovac adopt {slug}".',
    ),
    "adopt_no_folder": MessageSpec(
        ExitCode.STUB_NOT_FOUND,
        "No stub folder at {path}.",
        "Pass --path to the stub's folder, or add a line like stubs_dir = '<folder>' to {config_path}.",
    ),
    "message_marker": MessageSpec(
        ExitCode.TEMPLATE, "The commit message would contain internal-only text."
    ),
    "adopt_working_tool": MessageSpec(
        ExitCode.STUB_LAYOUT,
        "{slug} is at {version}, and its files are not a stub's. kovac handles only name-holding stubs.",
        "A working tool is released by its tag, without kovac. Do not change its files to fit.",
    ),
    "adopt_no_git": MessageSpec(
        ExitCode.STUB_NOT_FOUND,
        "{path} is not a git repository, so kovac cannot adopt it.",
        "kovac adopts only a stub folder that is under git.",
    ),
    "stubs_dir_unset": MessageSpec(
        ExitCode.USAGE,
        "No stubs folder is set. Add a line like stubs_dir = '<folder>' to {config_path} "
        "(create the file, and its folder, if they do not exist), or pass --stubs-dir. Nothing was listed.",
    ),
    "target_exists": MessageSpec(
        ExitCode.LOCAL_CONFLICT,
        "{path} already exists and was not created by kovac.",
        "Choose another --workspace or remove the folder.",
    ),
    "already_registered": MessageSpec(
        ExitCode.LOCAL_CONFLICT,
        '"{slug}" is already scaffolded (registry).',
        'Use "kovac update {slug}".',
    ),
    "journal_exists": MessageSpec(
        ExitCode.LOCAL_CONFLICT,
        'An unfinished "{command}" run for "{slug}" exists.',
        "Re-run with --resume, or delete {journal_path} to start over.",
    ),
    "no_journal": MessageSpec(
        ExitCode.LOCAL_CONFLICT, 'No unfinished run to resume for "{slug}".'
    ),
    "journal_corrupt": MessageSpec(
        ExitCode.LOCAL_CONFLICT,
        "The run journal {path} cannot be read ({reason}).",
        "Delete it to start the run again from the beginning.",
    ),
    "dirty_tree": MessageSpec(
        ExitCode.LOCAL_CONFLICT,
        "{path} has uncommitted changes.",
        "Commit or discard them first; kovac never stashes.",
    ),
    "diverged": MessageSpec(
        ExitCode.LOCAL_CONFLICT,
        "Local main and origin/main have diverged in {path}.",
        "Resolve manually; kovac never force-pushes.",
    ),
    "tag_conflict": MessageSpec(
        ExitCode.LOCAL_CONFLICT,
        "Tag {tag} already exists and points to a different commit.",
    ),
    "snapshot_exists": MessageSpec(
        ExitCode.LOCAL_CONFLICT,
        "The snapshot folder {path} already exists.",
        "Wait a second, then re-run with --resume; kovac never writes into an earlier snapshot.",
    ),
    "config_parse": MessageSpec(
        ExitCode.CONFIG, "Config file {path} is not valid TOML: {reason}."
    ),
    "trailer_invalid": MessageSpec(
        ExitCode.CONFIG,
        "The commit trailer model is not usable: {reason}.",
        "Set KOVAC_TRAILER_MODEL to one plain line, or leave it unset for no trailer.",
    ),
    "markers_missing": MessageSpec(
        ExitCode.CONFIG,
        "The internal-marker list {path} is missing or empty, so kovac cannot check "
        "what it would publish.",
        "Create it outside any repository, one string per line (a line starting with # is a "
        "comment), then re-run. kovac cannot tell you the strings; get them from whoever keeps "
        "your brand rules.",
    ),
    "setup_write": MessageSpec(ExitCode.CONFIG, "Could not write {path}: {reason}."),
    "verify_not_published": MessageSpec(
        ExitCode.STUB_NOT_FOUND,
        "{slug} {version} is not on PyPI, so there is nothing to compare yet.",
        "A new release can take a few minutes to show.",
    ),
    "verify_network": MessageSpec(
        ExitCode.NETWORK,
        "Could not read the release from PyPI: {reason}.",
        "Check your connection, then re-run.",
    ),
    "verify_no_tag": MessageSpec(
        ExitCode.STUB_STATE, "github.com/{repo} has no tag {tag}. Nothing was cleared."
    ),
    "verify_no_tag_copy": MessageSpec(ExitCode.GIT, "git could not read the tagged commit."),
    "verify_differs": MessageSpec(
        ExitCode.STUB_STATE,
        "{slug} {version} on PyPI is not what the tagged commit holds.",
        "Stop, and show these lines to whoever keeps your brand rules.",
    ),
    "verify_other_publisher": MessageSpec(
        ExitCode.STUB_STATE,
        "{slug} {version} was published by {publisher}, not by publish.yml in {repo}, "
        "environment pypi. Nothing was cleared.",
    ),
    "layout_unrecognised": MessageSpec(
        ExitCode.STUB_LAYOUT,
        "Cannot find {field} in {file} (expected exactly one line like: {pattern_example}).",
        "If this is a working tool, leave its files alone; it does not belong in kovac. "
        "If it is a stub edited by hand, check the lines shown here.",
    ),
    "layout_disagree": MessageSpec(
        ExitCode.STUB_LAYOUT,
        '{field} differs between files: {file_a} has "{a}", {file_b} has "{b}".',
    ),
    "handover_in_repo": MessageSpec(
        ExitCode.LOCAL_CONFLICT,
        "The handover folder {path} is inside the stub folder. Choose a folder outside it.",
        "--handover-dir PATH",
    ),
    "stub_state": MessageSpec(ExitCode.STUB_STATE, "{reason}"),
    "aborted": MessageSpec(
        ExitCode.ABORTED, "Aborted — nothing further was changed."
    ),
    "done_no_terminal": MessageSpec(
        ExitCode.ABORTED, "kovac done needs a person at the keyboard. Run it in a terminal."
    ),
    "public_no_terminal": MessageSpec(
        ExitCode.ABORTED, "The public steps need a person at the keyboard. Run it in a terminal."
    ),
    "internal": MessageSpec(
        ExitCode.INTERNAL,
        "Unexpected error: {exception_type}: {message}",
        "Please report this with the output of --verbose.",
    ),
}


class KovacError(Exception):
    """Base error. ``exit_code`` decides the process exit status."""

    exit_code: ExitCode = ExitCode.INTERNAL

    def __init__(self, key: str, message: str, hint: str | None = None, details: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.key = key
        self.message = message
        self.hint = hint
        #: Extra lines shown after the hint, for example every line that differs.
        self.details = tuple(details)


class UsageError(KovacError):
    """A command run without something it needs from the command line or the config."""

    exit_code = ExitCode.USAGE


class InvalidInputError(KovacError):
    exit_code = ExitCode.INVALID_INPUT


class PyPITakenError(KovacError):
    exit_code = ExitCode.PYPI_TAKEN


class GitHubRepoExistsError(KovacError):
    exit_code = ExitCode.GITHUB_REPO_EXISTS


class GitHubAuthError(KovacError):
    exit_code = ExitCode.GITHUB_AUTH


class NetworkError(KovacError):
    exit_code = ExitCode.NETWORK


class GitHubApiError(KovacError):
    exit_code = ExitCode.GITHUB_API


class GitError(KovacError):
    exit_code = ExitCode.GIT


class TemplateError(KovacError):
    exit_code = ExitCode.TEMPLATE


class RegistryError(KovacError):
    exit_code = ExitCode.REGISTRY


class StubNotFoundError(KovacError):
    exit_code = ExitCode.STUB_NOT_FOUND


class LocalConflictError(KovacError):
    exit_code = ExitCode.LOCAL_CONFLICT


class ConfigError(KovacError):
    exit_code = ExitCode.CONFIG


class StubLayoutError(KovacError):
    exit_code = ExitCode.STUB_LAYOUT


class StubStateError(KovacError):
    exit_code = ExitCode.STUB_STATE


class AbortedError(KovacError):
    exit_code = ExitCode.ABORTED


class InternalError(KovacError):
    exit_code = ExitCode.INTERNAL


ERROR_CLASSES: dict[ExitCode, type[KovacError]] = {
    cls.exit_code: cls
    for cls in (
        InternalError,
        UsageError,
        InvalidInputError,
        PyPITakenError,
        GitHubRepoExistsError,
        GitHubAuthError,
        NetworkError,
        GitHubApiError,
        GitError,
        TemplateError,
        RegistryError,
        StubNotFoundError,
        LocalConflictError,
        ConfigError,
        StubLayoutError,
        StubStateError,
        AbortedError,
    )
}


def error(key: str, *, details: tuple[str, ...] = (), **values: Any) -> KovacError:
    """Build the error for ``key`` with its message and hint filled in."""
    spec = MESSAGES[key]
    message = spec.text.format_map(values)
    hint = spec.hint.format_map(values) if spec.hint is not None else None
    return ERROR_CLASSES[spec.code](key, message, hint, details)
