# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""``kovac setup``: what kovac needs on this computer, in one list.

The only thing it can write is one new line in the config file, after showing it
and asking. It never changes a setting that is already there, and it never
creates, writes or shows the internal-marker list: it only counts its strings and
says how to open it.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from kovac.core.config import Config, _expand, load_config
from kovac.core.errors import ExitCode, KovacError, error
from kovac.core.handover import quote
from kovac.core.inventory import read_only_git
from kovac.core.markers import load_markers, markers_path
from kovac.core.workflow import Mark, Prompter

#: Told each git command as it runs, for ``--verbose``.
Observer = Callable[[str], None]

PROMPT_FOLDER = "Which folder holds your stubs, one folder each? (Enter to skip): "
PROMPT_WRITE = "Write it? [y/N]: "
NO_FOLDER = "That folder does not exist. Make it first, or type another one."
LIST_IS_YOURS = (
    "The internal-marker list is yours to write: one string per line, from whoever keeps your brand rules. "
    "kovac never writes or shows it."
)


@dataclass(frozen=True)
class Need:
    """One thing kovac needs: whether it is there, and what to show for it."""

    label: str
    there: bool
    text: str
    hint: str | None = None


def _git(env: Mapping[str, str], observer: Observer | None) -> Need:
    try:
        git = read_only_git(env, observer)
        version = ".".join(str(n) for n in git.check_version())
        git.check_identity()
    except KovacError as exc:
        return Need("Git", False, exc.message, exc.hint)
    return Need("Git", True, f"{version}, name and email set")


def _stubs_folder(config: Config) -> Need:
    if not config.stubs_folder_set():
        return Need("Stubs folder", False, "not set")
    folder = config.stubs_folder()
    if not folder.is_dir():
        return Need("Stubs folder", False, f"{folder} does not exist")
    return Need("Stubs folder", True, str(folder))


def _marker_list(config: Config) -> Need:
    try:
        count = len(load_markers(config.home))
    except KovacError:
        return Need("Internal-marker list", False, f"{markers_path(config.home)} is missing or empty")
    return Need("Internal-marker list", True, f"{count} {'string' if count == 1 else 'strings'} loaded")


def look(config: Config, observer: Observer | None = None) -> list[Need]:
    """Everything kovac needs, in the order it is shown. Nothing is changed."""
    return [_git(config.env, observer), _stubs_folder(config), _marker_list(config)]


def lines(needs: list[Need]) -> list[str]:
    width = max(len(need.label) for need in needs) + 2
    shown = []
    for need in needs:
        shown.append(f"  {Mark.DONE if need.there else Mark.FAILED} {need.label:<{width}}{need.text}")
        if need.hint:
            shown.append(f"      {need.hint}")
    return shown


def toml_line(path: str) -> str:
    """The setting line for ``path``. Single quotes keep a Windows path as it is;
    a path that holds a single quote needs double quotes and escapes."""
    if "'" not in path:
        return f"stubs_dir = '{path}'"
    escaped = path.replace("\\", "\\\\").replace('"', '\\"')
    return f'stubs_dir = "{escaped}"'


def add_line(path: Path, line: str) -> None:
    """Put ``line`` first in the config file, so it can never land inside a table.

    Every old byte stays as it was. The new content must read as TOML before it
    replaces anything, so a file kovac can read never becomes one it cannot.
    """
    spare: Path | None = None
    try:
        target = path.resolve()  # a link stays a link; the file it points to is changed
        target.parent.mkdir(parents=True, exist_ok=True)
        there = target.is_file()
        old = target.read_bytes() if there else b""
        newline = "\r\n" if b"\r\n" in old else "\n"
        content = (line + newline).encode("utf-8") + old
        tomllib.loads(content.decode("utf-8"))
        handle, name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
        spare = Path(name)
        with os.fdopen(handle, "wb") as stream:
            stream.write(content)
        if there:
            shutil.copymode(target, spare)
        os.replace(spare, target)
    except (OSError, ValueError) as exc:  # a TOML or a text-encoding error is a ValueError
        if spare is not None:
            try:
                spare.unlink(missing_ok=True)
            except OSError:
                pass
        raise error("setup_write", path=path, reason=getattr(exc, "strerror", None) or exc) from exc


def _typed_folder(typed: str, env: Mapping[str, str]) -> Path | None:
    """The existing folder a person typed, or None. Quotes around the whole path are dropped."""
    if len(typed) > 1 and typed[0] == typed[-1] and typed[0] in "\"'":
        typed = typed[1:-1]
    try:
        folder = _expand(typed, env)
        return folder if folder.is_dir() else None
    except (OSError, RuntimeError, ValueError):  # an unknown ~user, or a path no system accepts
        return None


def ask_folder(prompter: Prompter, env: Mapping[str, str], say: Callable[[str], None]) -> Path | None:
    """Ask until an existing folder is typed. Enter alone skips it."""
    while typed := prompter.ask(PROMPT_FOLDER).strip():
        folder = _typed_folder(typed, env)
        if folder is not None:
            return folder
        say(NO_FOLDER)
    return None


def list_help(config: Config) -> list[str]:
    """How the person opens the internal-marker list. kovac never does it for them."""
    path = markers_path(config.home)
    if sys.platform != "win32":
        return [LIST_IS_YOURS, f"Its file: {path}"]
    shell = config.get("handover_shell") or ""
    make_folder = [] if config.home.is_dir() else [f"  mkdir {quote(shell, str(config.home))}"]
    return [LIST_IS_YOURS, "To open it in Notepad:", *make_folder, f"  notepad {quote(shell, str(path))}"]


def run_setup(
    config: Config, prompter: Prompter, say: Callable[[str], None], observer: Observer | None = None
) -> ExitCode:
    """Show what is there, offer the one line that can be added, and say what is left.

    Only a person at a terminal is asked. Returns 0 when everything is there, else 14.
    """
    needs = look(config, observer)
    say("What kovac needs on this computer:")
    for text in lines(needs):
        say(text)
    if not config.stubs_folder_set() and prompter.at_terminal():
        folder = ask_folder(prompter, config.env, say)
        if folder is not None:
            line = toml_line(str(folder))
            say(f"One line to add at the top of {config.path}:")
            say(f"  {line}")
            if prompter.confirm(PROMPT_WRITE):
                add_line(config.path, line)
                config = load_config(config.env)
                needs = look(config, observer)
                say("Written. Now:")
                for text in lines(needs):
                    say(text)
            else:
                say("Nothing was written.")
    if not needs[-1].there:
        for text in list_help(config):
            say(text)
    ready = all(need.there for need in needs)
    say("Ready." if ready else "Not ready yet. Run kovac setup again when it is done.")
    return ExitCode.OK if ready else ExitCode.CONFIG
