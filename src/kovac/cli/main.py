# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Command line: argument parsing, dispatch and exit codes."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import traceback
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TextIO

from kovac import __version__
from kovac.cli.wizard import TerminalPrompter, TerminalReporter
from kovac.cli.render import (
    LIST_COLUMNS,
    LIST_LABELS,
    PENDING_NOTE,
    Terminal,
    check_json,
    colour_enabled,
    fit,
    github_line,
    list_rows,
    pending_lines,
    pypi_lines,
)
from kovac.core import adopt as adoption
from kovac.core import handover as handover_file
from kovac.core import inventory as inv
from kovac.core import validate
from kovac.core.config import TRAILER_VARIABLE, load_config
from kovac.core.done import run_done
from kovac.core.errors import ExitCode, KovacError, error
from kovac.core.git import GitRunner
from kovac.core.github import GitHubClient
from kovac.core.http import HttpClient, UrllibClient
from kovac.core.markers import load_markers
from kovac.core.models import GitHubState, GitHubStatus, PyPIState
from kovac.core.new import NewDeps, NewOptions, NewRun, check_trailer_model
from kovac.core.pypi import PyPIClient
from kovac.core.record_text import RecordOptions, run_record_text
from kovac.core.registry import Registry, record_to_dict
from kovac.core.rules import load_rules
from kovac.core.running import running_lines
from kovac.core.setup import run_setup
from kovac.core.update import UpdateDeps, UpdateOptions, UpdateRun
from kovac.core.verify import run_verify
from kovac.core.workflow import Context, iso_utc, utc_now

USER_AGENT = f"kovac/{__version__}"
#: The folder this copy of kovac runs from.
PACKAGE_FOLDER = Path(__file__).resolve().parent.parent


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
        help="Also print each git command, and each HTTP method and URL (the token is never shown).",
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
    listing.add_argument("slug", metavar="SLUG", nargs="?", help="Show one stub's steps still to do, in words.")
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

    new = commands.add_parser("new", help="Make a new stub (prepared locally unless --full).")
    _add_global_options(new, top_level=False)
    new.add_argument("slug", metavar="SLUG", nargs="?", help="PyPI package name (asked if omitted).")
    new.add_argument("-d", "--display", help="Display name; diacritics allowed.")
    new.add_argument("-t", "--tier", help="Tier 1-4; sets the owner and the attribution suffix.")
    new.add_argument("-g", "--origin", help="Origin, as listed in the brand rules.")
    new.add_argument("-x", "--text", choices=("reserved", "walled"), help="Public-text mode (default: walled).")
    new.add_argument("-f", "--family", help="Free grouping label; recorded only.")
    new.add_argument("--rules", help="Brand rules file (default: the bundled one).")
    new.add_argument("-r", "--repo", help="GitHub repository name (default: SLUG).")
    new.add_argument("--org", help="GitHub owner (organisation or user).")
    new.add_argument("-T", "--template", help="Template folder or .zip (default: the bundled one).")
    new.add_argument("-w", "--workspace", help="Folder the stub is made in, as WORKSPACE/REPO "
                     "(default: config stubs_dir, then the workspace setting).")
    new.add_argument("--force", action="store_true", help="Continue even if PyPI reports the name taken or unknown.")
    new.add_argument("-y", "--yes", action="store_true", help="Answer yes to confirmations (never to the tag push).")
    new.add_argument("--no-input", action="store_true", help="Never ask; a missing field stops the run.")
    new.add_argument("--no-tag", action="store_true", help="Do not tag (the run ends PARTIAL).")
    new.add_argument("--resume", action="store_true", help="Continue the unfinished run for SLUG.")
    new.add_argument("-n", "--dry-run", action="store_true", help="Check and plan only; write nothing but the handover guide.")
    mode = new.add_mutually_exclusive_group()
    mode.add_argument("--prepare-only", action="store_true", help="Make and check the stub locally only (the default).")
    mode.add_argument("--full", action="store_true", help="Also create the repository, push and tag, for this run.")
    new.add_argument("--handover-dir", help="Folder for the handover guide; must be outside the stub.")

    update = commands.add_parser("update", help="Change a stub's display name, public text or version.")
    _add_global_options(update, top_level=False)
    update.add_argument("slug", metavar="SLUG", help="Stub to update.")
    update.add_argument("-d", "--display", help="New display name.")
    update.add_argument("-x", "--text", choices=("walled", "reserved"), help="New public-text mode (only reserved → walled).")
    versions = update.add_mutually_exclusive_group()
    versions.add_argument("-b", "--bump-version", nargs="?", const="patch", choices=("patch",),
                          help="Step to the next 0.0.N (the default for any change).")
    versions.add_argument("--set-version", metavar="X.Y.Z", help="The new version, 0.0.N above the current one.")
    update.add_argument("-p", "--path", help="Local clone to use.")
    update.add_argument("--org", help="GitHub owner used when cloning.")
    update.add_argument("-w", "--workspace", help="Where to clone if there is no local copy (default: stubs_dir in your config, "
                        "then KOVAC_WORKSPACE, then workspace in your config, then the current folder).")
    update.add_argument("-y", "--yes", action="store_true", help="Answer yes to confirmations (never to the tag push).")
    update.add_argument("--no-input", action="store_true", help="Never ask; with no change flag the run stops.")
    update.add_argument("--no-tag", action="store_true", help="Commit the change but make no tag.")
    # A resumed update does its steps for real, so it is never a practice run.
    real_or_not = update.add_mutually_exclusive_group()
    real_or_not.add_argument("--resume", action="store_true", help="Continue the unfinished update for SLUG.")
    real_or_not.add_argument("-n", "--dry-run", action="store_true", help="Show the change; write nothing.")
    update_mode = update.add_mutually_exclusive_group()
    update_mode.add_argument("--prepare-only", action="store_true", help="Change, check and commit locally only (the default).")
    update_mode.add_argument("--full", action="store_true", help="Also push the commit, and the tag once you type it.")

    record = commands.add_parser(
        "record-text", help="Record a released tool's public sentence (registry only)."
    )
    _add_global_options(record, top_level=False)
    record.add_argument("slug", metavar="SLUG", help="Stub whose sentence is recorded.")
    record.add_argument("-s", "--sentence", help="The public sentence exactly as published, suffix included.")
    record.add_argument("--confirm-released", action="store_true", help="Confirm that this tool is recorded as released.")
    record.add_argument("-y", "--yes", action="store_true", help="Answer yes to the final confirmation.")
    record.add_argument("--no-input", action="store_true", help="Never ask; a missing value stops the run.")
    record.add_argument("-n", "--dry-run", action="store_true", help="Show the registry change; write nothing.")

    done_help = "Record that you did a pending step yourself."
    done = commands.add_parser("done", help=done_help, description=done_help)
    _add_global_options(done, top_level=False)
    done.add_argument("slug", metavar="SLUG", help="The stub whose step you did.")
    done.add_argument("steps", metavar="STEP", nargs="+",
                      help='The step\'s short name, shown in brackets by "kovac list SLUG". '
                           "Give several to be asked about each.")
    # Accepted, as on the other commands, but it never answers this question, so the help leaves it out.
    done.add_argument("-y", "--yes", action="store_true", help=argparse.SUPPRESS)

    inventory_help = (
        "Take stock of the stub folders and your development repos. Nothing in them is changed; "
        "the list is also written to the handover folder."
    )
    stock = commands.add_parser("inventory", help=inventory_help, description=inventory_help)
    _add_global_options(stock, top_level=False)
    stock.add_argument("--stubs-dir", help="Folder holding one folder per stub (default: config stubs_dir, then the workspace).")
    stock.add_argument("--scan-root", action="append", metavar="PATH",
                       help="Folder whose sub-folders are development repos; repeat for more (default: config scan_roots).")
    stock.add_argument("--record", action="store_true", help="Also write the facts to the registry's inventory section.")
    stock.add_argument("--json", action="store_true", help="Print the rows as JSON.")

    take_in = commands.add_parser(
        "adopt", help="Record a stub made before kovac in the registry, so kovac can update it (no file changes)."
    )
    _add_global_options(take_in, top_level=False)
    take_in.add_argument("slug", metavar="SLUG", help="The stub to adopt.")
    take_in.add_argument("-p", "--path", help="The stub's folder (default: STUBS_DIR/SLUG).")
    take_in.add_argument("-t", "--tier", help="Tier 1-4, as the stub was made.")
    take_in.add_argument("-g", "--origin", help="Origin, as listed in the brand rules.")
    take_in.add_argument("-x", "--text", choices=("reserved", "walled"), help="The stub's public-text mode.")
    take_in.add_argument("-y", "--yes", action="store_true", help="Answer yes to the final confirmation.")
    take_in.add_argument("--no-input", action="store_true", help="Never ask; a missing answer stops the run.")
    take_in.add_argument("-n", "--dry-run", action="store_true", help="Check and show the entry; write nothing.")

    setup_help = "Show what kovac needs on this computer, and add what is missing after asking."
    ready = commands.add_parser("setup", help=setup_help, description=setup_help)
    _add_global_options(ready, top_level=False)

    verify_help = "Compare a published stub with its tagged commit, and clear the steps this proves."
    proof = commands.add_parser("verify", help=verify_help, description=verify_help)
    _add_global_options(proof, top_level=False)
    proof.add_argument("slug", metavar="SLUG", help="The published stub to check.")

    parser.set_defaults(
        _commands={
            "version": version, "list": listing, "check": check, "new": new, "update": update,
            "record-text": record, "done": done, "inventory": stock, "adopt": take_in,
            "setup": ready, "verify": proof,
        }
    )
    return parser


# --- commands ------------------------------------------------------------------------

def _cmd_version(args, term: Terminal, env, http) -> int:  # noqa: ARG001
    observer = (lambda text: term.note(f"  {text}")) if args.verbose else None
    for text in running_lines(PACKAGE_FOLDER, __version__, env, observer):
        term.line(text)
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
    if args.slug is not None and all(r.slug != args.slug for r in records):
        raise error("list_not_registered", slug=args.slug)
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
        and (args.slug is None or r.slug == args.slug)
    ]
    if args.json:
        term.line(json.dumps([record_to_dict(r) for r in shown], indent=2, ensure_ascii=False))
        return ExitCode.OK
    if not shown:
        term.line("No stubs match the filters.")
        return ExitCode.OK
    if args.slug is not None:
        handover_dir = config.get_path("handover_dir")
        for text in pending_lines(shown[0], _newest_guide(handover_dir, args.slug)):
            term.line(text)
        return ExitCode.OK
    for row in fit(list_rows(shown), LIST_COLUMNS, LIST_LABELS, term.width):
        term.line(row)
    term.line()
    for text in PENDING_NOTE:
        term.line(text)
    return ExitCode.OK


def _newest_guide(folder, slug: str):
    """The newest guide from a ``new`` or ``update`` run of this stub in the handover
    folder, by the time in its name (``{slug}.{command}.YYYYMMDD-HHMMSS[-N].md``), or None."""
    found = []
    try:
        for command in ("new", "update"):
            for path in folder.glob(f"{slug}.{command}.*.md"):
                if path.is_file():
                    stamp = path.name[len(f"{slug}.{command}."):-len(".md")]
                    number = stamp[16:]
                    found.append(((stamp[:15], int(number) if number.isdigit() else 1), path))
    except OSError:
        return None
    return max(found, key=lambda item: item[0])[1] if found else None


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
    try:
        recorded = Registry.at_home(config.home).get(slug)
    except KovacError as exc:
        recorded = None
        term.warning(f"The registry was not checked: {exc.message}")
    if recorded is not None:
        term.line('Registry: already scaffolded on this machine ("kovac list" shows it).')
    if code != ExitCode.OK:
        term.line(f"Result: {_check_reason(code, pypi_status.state, github_status)} (exit {int(code)})")
    return code


def _cmd_new(args, term: Terminal, env, http: HttpClient, parser, extras: dict) -> int:
    if args.resume and not args.slug:
        parser.error("the following arguments are required with --resume: SLUG")
    config = load_config(env)
    for message in config.warnings:
        term.warning(message)
    markers = _load_markers(term, config)
    trailer = check_trailer_model(env.get(TRAILER_VARIABLE), markers)
    observer = (lambda text: term.note(f"  {text}")) if args.verbose else None
    git = GitRunner(env, observer=observer)
    git.check_version()
    git.check_identity()
    rules = load_rules(config.get_path("rules_file", args.rules))
    for message in rules.warnings:
        term.warning(message)
    if args.origin is not None and args.origin not in rules.accepted_origins:
        parser.error(
            f"argument --origin/-g: invalid choice: {args.origin!r} "
            f"(choose from {', '.join(rules.accepted_origins)})"
        )
    token = env.get("GITHUB_TOKEN", "")
    org = config.get("github_org", args.org) or ""
    full = args.full or (config.get("run_mode") == "full" and not args.prepare_only)
    opts = NewOptions(
        slug=args.slug, display=args.display, tier=args.tier, origin=args.origin, text=args.text,
        family=args.family, repo=args.repo, org=org,
        # The same folder inventory reads, so a new stub is listed there.
        workspace=config.stubs_folder(args.workspace),
        folder_source=config.stubs_folder_source(args.workspace, "--workspace"),
        handover_dir=config.get_path("handover_dir", args.handover_dir),
        template=config.get_path("template_dir", args.template),
        force=args.force, yes=args.yes, no_input=args.no_input, no_tag=args.no_tag,
        resume=args.resume, dry_run=args.dry_run, full=full,
    )
    ctx = Context(
        config=config, rules=rules, http=http, git=git, registry=Registry.at_home(config.home),
        markers=markers, reporter=TerminalReporter(term),
        prompter=extras.get("prompter") or TerminalPrompter(term.out, extras.get("stdin")),
        env=env, clock=extras.get("clock") or utc_now,
    )
    deps = NewDeps(
        pypi=PyPIClient(http, USER_AGENT),
        github=GitHubClient(http, token, USER_AGENT) if token else None,
        trailer_model=trailer,
        remote_url=extras.get("remote_url"),
    )
    if extras.get("sdist_builder") is not None:
        deps.sdist_builder = extras["sdist_builder"]
    run = NewRun(opts, ctx, deps)
    run.preflight()
    return _print_outcome(term, run.run())


def _load_markers(term: Terminal, config):
    """Load the internal-marker list and say how many strings it holds (never which)."""
    markers = load_markers(config.home)
    count = len(markers)
    term.line(f"Internal-marker list: {count} {'string' if count == 1 else 'strings'} loaded.")
    return markers


def _writing_preflight(args, term: Terminal, env):
    """What every writing command checks first: config, the marker list."""
    config = load_config(env)
    for message in config.warnings:
        term.warning(message)
    return config, _load_markers(term, config)


def _print_outcome(term: Terminal, outcome) -> int:
    if outcome.error is not None:
        term.error(outcome.error)
        for line in outcome.progress:
            term.note(line)
    for line in outcome.lines:
        term.line(line)
    if outcome.guide_path is not None:
        handover_line = f"  Handover: {outcome.guide_path}"
        if outcome.error is not None:
            term.note(handover_line)
        else:
            term.line(handover_line)
    elif outcome.guide_text:
        term.warning(
            f"Could not write the handover guide ({outcome.guide_unwritten}). It is printed below "
            "— save it before closing this window."
        )
        term.out.write(outcome.guide_text)
    return outcome.exit_code


def _cmd_update(args, term: Terminal, env, http: HttpClient, extras: dict) -> int:
    config, markers = _writing_preflight(args, term, env)
    trailer = check_trailer_model(env.get(TRAILER_VARIABLE), markers)
    observer = (lambda text: term.note(f"  {text}")) if args.verbose else None
    git = GitRunner(env, observer=observer)
    git.check_version()
    git.check_identity()
    rules = load_rules(config.get_path("rules_file"))
    for message in rules.warnings:
        term.warning(message)
    full = args.full or (config.get("run_mode") == "full" and not args.prepare_only)
    opts = UpdateOptions(
        slug=args.slug, display=args.display, text=args.text, bump=args.bump_version,
        set_version=args.set_version,
        path=config.get_path("workspace", args.path) if args.path else None,
        org=args.org,
        # The same folder new and inventory use.
        workspace=config.stubs_folder(args.workspace),
        folder_source=config.stubs_folder_source(args.workspace, "--workspace"),
        handover_dir=config.get_path("handover_dir"),
        yes=args.yes, no_input=args.no_input, no_tag=args.no_tag, resume=args.resume,
        dry_run=args.dry_run, full=full,
    )
    ctx = Context(
        config=config, rules=rules, http=http, git=git, registry=Registry.at_home(config.home),
        markers=markers, reporter=TerminalReporter(term),
        prompter=extras.get("prompter") or TerminalPrompter(term.out, extras.get("stdin")),
        env=env, clock=extras.get("clock") or utc_now,
    )
    deps = UpdateDeps(trailer_model=trailer, clone_url=extras.get("clone_url"))
    return _print_outcome(term, UpdateRun(opts, ctx, deps).run())


def _cmd_record_text(args, term: Terminal, env, extras: dict) -> int:
    config, markers = _writing_preflight(args, term, env)
    rules = load_rules(config.get_path("rules_file"))
    for message in rules.warnings:
        term.warning(message)
    opts = RecordOptions(
        slug=args.slug, sentence=args.sentence, confirm_released=args.confirm_released, yes=args.yes,
        no_input=args.no_input, dry_run=args.dry_run, handover_dir=config.get_path("handover_dir"),
    )
    # No git runner and no HTTP client: this command touches the registry only.
    ctx = Context(
        config=config, rules=rules, http=None, git=None, registry=Registry.at_home(config.home),
        markers=markers, reporter=TerminalReporter(term),
        prompter=extras.get("prompter") or TerminalPrompter(term.out, extras.get("stdin")),
        env=env, clock=extras.get("clock") or utc_now,
    )
    return _print_outcome(term, run_record_text(opts, ctx))


def _cmd_done(args, term: Terminal, env, extras: dict) -> int:
    config, _ = _writing_preflight(args, term, env)
    prompter = extras.get("prompter")
    at_terminal = prompter is not None
    if prompter is None:
        prompter = TerminalPrompter(term.out, extras.get("stdin"))
        at_terminal = prompter.at_terminal()
    clock = extras.get("clock") or utc_now
    # --yes is not passed on: only the person's own answer counts.
    run_done(args.slug, args.steps, Registry.at_home(config.home), prompter, term.line,
             at_terminal=at_terminal, now=iso_utc(clock()))
    return ExitCode.OK


def _cmd_inventory(args, term: Terminal, env, extras: dict) -> int:
    config = load_config(env)
    for message in config.warnings:
        term.warning(message)
    if not config.stubs_folder_set(args.stubs_dir):
        # Never fall back to the current folder: its rows would all be untrue.
        raise error("stubs_dir_unset", config_path=config.path)
    registry = Registry.at_home(config.home)
    records = registry.all()  # an unreadable registry stops here (exit 11)
    observer = (lambda text: term.note(f"  {text}")) if args.verbose else None
    result = inv.take(
        config.stubs_folder(args.stubs_dir), config.scan_root_paths(args.scan_root), records,
        inv.read_only_git(env, observer), note_for=config.folder_note,
    )
    info = term.note if args.json else term.line
    info(f"Stubs folder: {result.stubs_dir}")
    set_stubs_dir = f"add a line like stubs_dir = '<folder>' to {config.path}, or pass --stubs-dir"
    if not result.stubs_dir_found:
        info(f"  This folder does not exist. To look in another one, {set_stubs_dir}.")
    elif not any(row.group != inv.GROUP_DEV for row in result.rows):
        info(f"  No stub folders here. If your stubs are in another folder, {set_stubs_dir}.")
    if result.scan_roots:
        info("Scan roots: " + ", ".join(str(root) for root in result.scan_roots))
        for root in result.missing_roots:
            term.warning(f"Scan root {root} does not exist; it was skipped.")
    else:
        info("Scan roots: none set, so development was not checked.")
        info(f"  To compare with your development repos, add a line like scan_roots = ['<folder>'] to {config.path}.")
    if not config.path.is_file():
        info(f"  {config.path} does not exist yet: create it as a plain text file. "
             "Write folder paths in single quotes; on Windows, \\ or / both work.")

    if args.json:
        term.line(json.dumps([row.to_json() for row in result.rows], indent=2, ensure_ascii=False))
    else:
        for group in inv.GROUPS:
            rows = result.group(group)
            term.line("")
            term.line(f"{group} ({len(rows)})")
            if not rows:
                term.line("  None.")
                continue
            for text in fit([inv.cells(row) for row in rows], inv.COLUMNS, inv.FILE_COLUMNS, term.width, indent=2):
                term.line(f"  {text}".rstrip())
        if any(row.git for row in result.group(inv.GROUP_BEFORE)):
            term.line("")
            term.line('To let kovac update a stub made before kovac, run "kovac adopt SLUG".')
        if result.rows and not config.folder_notes:
            term.line(f"To show a note on a folder's row, add these lines to {config.path}:")
            term.line("  [folder_notes]")
            term.line("  folder-name = 'your note'")

    clock = extras.get("clock") or utc_now
    now = clock()
    when = handover_file.sydney_time(now)
    handover_dir = config.get_path("handover_dir")
    inside = inv.inside_a_repo(handover_dir, result)
    if inside is not None:
        term.warning(
            f"The inventory file was not written: {handover_dir} is inside {inside}. "
            "Set handover_dir to a folder outside every repository."
        )
    else:
        path = inv.file_path(handover_dir, when.stamp)
        reason = handover_file.write(path, inv.render_markdown(result, when.shown, __version__))
        if reason is None:
            info(f"Inventory file: {path}")
        else:
            term.warning(f"The inventory file was not written ({reason}).")

    if args.record:
        rows = result.recordable()
        registry.replace_inventory([row.to_record(now.isoformat(timespec="seconds")) for row in rows])
        info(f"Registry: inventory section replaced in {registry.path} ({len(rows)} stub folders recorded).")
    return ExitCode.OK


def _cmd_adopt(args, term: Terminal, env, parser, extras: dict) -> int:
    config, markers = _writing_preflight(args, term, env)
    rules = load_rules(config.get_path("rules_file"))
    for message in rules.warnings:
        term.warning(message)
    if args.origin is not None and args.origin not in rules.accepted_origins:
        parser.error(
            f"argument --origin/-g: invalid choice: {args.origin!r} "
            f"(choose from {', '.join(rules.accepted_origins)})"
        )
    observer = (lambda text: term.note(f"  {text}")) if args.verbose else None
    opts = adoption.AdoptOptions(
        slug=args.slug, path=config.get_path("stubs_dir", args.path) if args.path else None,
        stubs_dir=config.stubs_folder(), scan_roots=config.scan_root_paths(),
        tier=args.tier, origin=args.origin, text=args.text, org=config.get("github_org") or "",
        template=config.get_path("template_dir"), yes=args.yes, no_input=args.no_input, dry_run=args.dry_run,
    )
    # A read-only git runner and no HTTP client: adopt changes the registry only.
    ctx = Context(
        config=config, rules=rules, http=None, git=inv.read_only_git(env, observer),
        registry=Registry.at_home(config.home), markers=markers, reporter=TerminalReporter(term),
        prompter=extras.get("prompter") or TerminalPrompter(term.out, extras.get("stdin")),
        env=env, clock=extras.get("clock") or utc_now,
    )
    outcome = adoption.AdoptRun(opts, ctx).run()
    for line in outcome.lines:
        term.line(line)
    return outcome.exit_code


def _cmd_setup(args, term: Terminal, env, extras: dict) -> int:  # noqa: ARG001
    config = load_config(env)
    for message in config.warnings:
        term.warning(message)
    prompter = extras.get("prompter") or TerminalPrompter(term.out, extras.get("stdin"))
    observer = (lambda text: term.note(f"  {text}")) if args.verbose else None
    return run_setup(config, prompter, term.line, observer)


def _cmd_verify(args, term: Terminal, env, http: HttpClient, extras: dict) -> int:
    config = load_config(env)
    for message in config.warnings:
        term.warning(message)
    rules = load_rules(config.get_path("rules_file"))
    for message in rules.warnings:
        term.warning(message)
    observer = (lambda text: term.note(f"  {text}")) if args.verbose else None
    git = inv.read_only_git(env, observer)
    git.check_version()
    clock = extras.get("clock") or utc_now
    for text in run_verify(
        args.slug, Registry.at_home(config.home), git, http, USER_AGENT,
        forbidden=rules.sdist_forbidden, now=iso_utc(clock()), remote_url=extras.get("remote_url"),
    ):
        term.line(text)
    return ExitCode.OK


# --- entry point ---------------------------------------------------------------------

def _screen_width(out: TextIO, extras: dict) -> int | None:
    """The terminal's width, or None when the output is piped or saved to a file
    (then tables are always printed whole). Tests may pass ``width``."""
    if "width" in extras:
        return extras["width"]
    isatty = getattr(out, "isatty", None)
    if not (isatty and isatty()):
        return None
    return shutil.get_terminal_size().columns

def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    http: HttpClient | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
    **extras,
) -> int:
    """Run kovac. ``extras`` lets tests supply a prompter, stdin, clock, sdist
    builder or push remote; a normal run passes none."""
    real_streams = out is None and err is None
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    if real_streams:
        # Line buffering keeps stdout in step with stderr when both go to one pipe or
        # file: without it, warnings and errors land before the lines printed first.
        for stream in (sys.stdout, sys.stderr):
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    env = dict(os.environ) if env is None else dict(env)
    parser = build_parser(out, err)

    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)

    term = Terminal(out, err, colour_enabled(err, args.no_color, env), _screen_width(out, extras))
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
        if args.command == "new":
            return _cmd_new(args, term, env, http, args._commands["new"], extras)
        if args.command == "update":
            return _cmd_update(args, term, env, http, extras)
        if args.command == "record-text":
            return _cmd_record_text(args, term, env, extras)
        if args.command == "done":
            return _cmd_done(args, term, env, extras)
        if args.command == "inventory":
            return _cmd_inventory(args, term, env, extras)
        if args.command == "adopt":
            return _cmd_adopt(args, term, env, args._commands["adopt"], extras)
        if args.command == "setup":
            return _cmd_setup(args, term, env, extras)
        if args.command == "verify":
            return _cmd_verify(args, term, env, http, extras)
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
