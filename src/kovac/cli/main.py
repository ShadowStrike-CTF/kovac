# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Command line: argument parsing, dispatch and exit codes.

Not built yet: the commands that write a stub (new, update, record-text).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import TextIO

from kovac import __version__
from kovac.cli.render import (
    Terminal,
    check_json,
    colour_enabled,
    github_line,
    list_rows,
    pypi_lines,
    table,
)
from kovac.core import validate
from kovac.core.config import load_config
from kovac.core.errors import ExitCode, KovacError, error
from kovac.core.github import GitHubClient
from kovac.core.http import HttpClient, UrllibClient
from kovac.core.models import GitHubState, GitHubStatus, PyPIState
from kovac.core.pypi import PyPIClient
from kovac.core.registry import Registry, record_to_dict
from kovac.core.rules import load_rules

USER_AGENT = f"kovac/{__version__}"


def _add_global_options(parser: argparse.ArgumentParser, top_level: bool) -> None:
    # On sub-commands the defaults are suppressed, so a global option given
    # before the sub-command is not reset by the sub-command's own parser.
    default = None if top_level else argparse.SUPPRESS
    parser.add_argument(
        "-V", "--version", action="version", version=f"kovac {__version__}",
        help="Print the kovac version and exit.",
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", default=False if top_level else default,
        help="Also print each HTTP method and URL (the token is never shown).",
    )
    parser.add_argument(
        "--no-color", action="store_true", default=False if top_level else default,
        help="Disable colour.",
    )


def build_parser(out: TextIO | None = None, err: TextIO | None = None) -> argparse.ArgumentParser:
    """The parser. Help and usage errors go to ``out`` / ``err`` (default: sys)."""

    class Parser(argparse.ArgumentParser):
        def _print_message(self, message: str, file: TextIO | None = None) -> None:
            if not message:
                return
            if file is None or file is sys.stdout:
                file = out or sys.stdout
            elif file is sys.stderr:
                file = err or sys.stderr
            file.write(message)

    parser = Parser(prog="kovac")
    _add_global_options(parser, top_level=True)
    commands = parser.add_subparsers(dest="command", metavar="command")

    version = commands.add_parser("version", help="Print the kovac version.")
    _add_global_options(version, top_level=False)

    listing = commands.add_parser("list", help="Show the stubs recorded on this machine.")
    _add_global_options(listing, top_level=False)
    listing.add_argument("-g", "--origin", help="Show only this origin.")
    listing.add_argument("--owner", help="Show only this owner.")
    listing.add_argument("--json", action="store_true", help="Print the entries as JSON.")

    check = commands.add_parser(
        "check", help="Check a name on PyPI (and on GitHub when GITHUB_TOKEN is set)."
    )
    _add_global_options(check, top_level=False)
    check.add_argument("slug", metavar="SLUG", help="PyPI package name to check.")
    check.add_argument("-r", "--repo", help="GitHub repository name to check (default: SLUG).")
    check.add_argument("--org", help="GitHub owner for the repository check.")
    check.add_argument("--json", action="store_true", help="Machine-readable output.")
    parser.set_defaults(_commands={"version": version, "list": listing, "check": check})
    return parser


# --- commands ------------------------------------------------------------------------

def _cmd_version(args, term: Terminal, env, http) -> int:  # noqa: ARG001
    term.line(f"kovac {__version__}")
    return ExitCode.OK


def _cmd_list(args, term: Terminal, env, http, parser: argparse.ArgumentParser) -> int:  # noqa: ARG001
    config = load_config(env)
    for message in config.warnings:
        term.warning(message)
    if args.origin is not None or args.owner is not None:
        rules = load_rules(config.get_path("rules_file"))
        for message in rules.warnings:
            term.warning(message)
        for flag, value, choices in (
            ("--origin/-g", args.origin, rules.accepted_origins),
            ("--owner", args.owner, rules.owner_names),
        ):
            if value is not None and value not in choices:
                parser.error(
                    f"argument {flag}: invalid choice: {value!r} (choose from {', '.join(choices)})"
                )
    registry = Registry.at_home(config.home)
    records = registry.all()
    if not records:
        if args.json:
            term.line("[]")
        else:
            term.line('No stubs recorded yet. Make one with "kovac new".')
            if args.verbose:
                term.line(f"Registry: {registry.path}")
        return ExitCode.OK
    shown = [
        r for r in records
        if (args.origin is None or r.origin == args.origin)
        and (args.owner is None or r.owner == args.owner)
    ]
    if args.json:
        term.line(json.dumps([record_to_dict(r) for r in shown], indent=2, ensure_ascii=False))
        return ExitCode.OK
    if not shown:
        term.line("No stubs match the filters.")
        return ExitCode.OK
    for row in table(list_rows(shown)):
        term.line(row)
    return ExitCode.OK


def _check_exit_code(pypi_state: PyPIState, github: GitHubStatus) -> int:
    if pypi_state == PyPIState.TAKEN:
        return ExitCode.PYPI_TAKEN
    if github.state in (GitHubState.EXISTS, GitHubState.EXISTS_EMPTY):
        return ExitCode.GITHUB_REPO_EXISTS
    if github.state == GitHubState.UNKNOWN and github.exit_code in (ExitCode.GITHUB_AUTH, ExitCode.GITHUB_API):
        return github.exit_code
    if pypi_state == PyPIState.UNKNOWN or github.state == GitHubState.UNKNOWN:
        return ExitCode.NETWORK
    return ExitCode.OK


def _check_reason(code: int, pypi_state: PyPIState, github: GitHubStatus) -> str:
    """Why ``check`` exits non-zero, for its last human-readable line."""
    if code == ExitCode.PYPI_TAKEN:
        return "taken on PyPI"
    if code == ExitCode.GITHUB_REPO_EXISTS:
        return "GitHub repository exists"
    if code == ExitCode.GITHUB_AUTH:
        return "GitHub rejected the token"
    if code == ExitCode.GITHUB_API:
        return "GitHub API error"
    pypi_down = pypi_state == PyPIState.UNKNOWN
    github_down = github.state == GitHubState.UNKNOWN
    if pypi_down and github_down:
        return "could not reach PyPI or GitHub"
    return "could not reach PyPI" if pypi_down else "could not reach GitHub"


def _cmd_check(args, term: Terminal, env, http: HttpClient) -> int:
    slug_result = validate.slug(args.slug)
    slug = validate.require(slug_result, "Package name")
    if slug_result.warning:
        term.warning(slug_result.warning)
    repo = validate.require(validate.repo(args.repo if args.repo is not None else slug), "Repository name")
    config = load_config(env)
    for message in config.warnings:
        term.warning(message)
    org = config.get("github_org", args.org) or ""
    token = env.get("GITHUB_TOKEN", "")

    pypi_client = PyPIClient(http, USER_AGENT)
    if token:
        github_client = GitHubClient(http, token, USER_AGENT)
        with ThreadPoolExecutor(max_workers=2) as pool:
            pypi_future = pool.submit(pypi_client.check, slug)
            github_future = pool.submit(github_client.repo_status, org, repo)
            pypi_status, github_status = pypi_future.result(), github_future.result()
    else:
        pypi_status = pypi_client.check(slug)
        github_status = GitHubStatus(GitHubState.NOT_CHECKED)

    code = _check_exit_code(pypi_status.state, github_status)
    if args.json:
        term.line(json.dumps(check_json(slug, pypi_status, github_status), indent=2, ensure_ascii=False))
        return code
    for text in pypi_lines(pypi_status):
        term.line(text)
    term.line(github_line(github_status, org, repo))
    if github_status.state == GitHubState.NOT_CHECKED:
        term.line(f"  To check GitHub too, set GITHUB_TOKEN to a fine-grained token with read access to {org}.")
    if code != ExitCode.OK:
        term.line(f"Result: {_check_reason(code, pypi_status.state, github_status)} (exit {int(code)})")
    return code


# --- entry point ---------------------------------------------------------------------

def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    http: HttpClient | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    real_streams = out is None and err is None
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    if real_streams:
        for stream in (sys.stdout, sys.stderr):
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(encoding="utf-8", errors="replace")
    env = dict(os.environ) if env is None else dict(env)
    parser = build_parser(out, err)

    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)

    term = Terminal(out, err, colour_enabled(err, args.no_color, env))
    if args.command is None:
        parser.print_help(err)
        return ExitCode.USAGE

    if http is None:
        observer = (lambda method, url: term.note(f"  {method} {url}")) if args.verbose else None
        http = UrllibClient(observer=observer)

    try:
        if args.command == "version":
            return _cmd_version(args, term, env, http)
        if args.command == "list":
            return _cmd_list(args, term, env, http, args._commands["list"])
        return _cmd_check(args, term, env, http)
    except SystemExit as exc:
        return int(exc.code or 0)
    except KovacError as exc:
        term.error(exc)
        return int(exc.exit_code)
    except KeyboardInterrupt:
        term.error(error("aborted"))
        return ExitCode.ABORTED
    except Exception as exc:  # noqa: BLE001
        if args.verbose:
            err.write(traceback.format_exc())
        term.error(error("internal", exception_type=type(exc).__name__, message=exc))
        return ExitCode.INTERNAL
