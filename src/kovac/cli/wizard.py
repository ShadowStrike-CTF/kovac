# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The terminal side of the questions: prompts on stdout, answers from stdin."""

from __future__ import annotations

import sys
from typing import TextIO

from kovac.cli.render import Terminal


class TerminalPrompter:
    """Asks on the terminal. End of input or Ctrl+C stops the run (exit 130)."""

    def __init__(self, out: TextIO, stdin: TextIO | None = None) -> None:
        self.out = out
        self.stdin = stdin if stdin is not None else sys.stdin

    def at_terminal(self) -> bool:
        """True when a person can type the answers: input is a terminal, not a pipe or a file."""
        isatty = getattr(self.stdin, "isatty", None)
        return bool(isatty and isatty())

    def ask(self, prompt: str) -> str:
        self.out.write(prompt)
        self.out.flush()
        line = self.stdin.readline()
        if line == "":
            raise KeyboardInterrupt
        return line.rstrip("\r\n").strip()

    def confirm(self, prompt: str) -> bool:
        return self.ask(prompt).lower() in ("y", "yes")


class TerminalReporter:
    """Step lines and information on stdout; warnings on stderr."""

    def __init__(self, term: Terminal) -> None:
        self.term = term

    def step(self, mark: str, text: str) -> None:
        self.term.line(text)

    def info(self, text: str) -> None:
        self.term.line(text)

    def warning(self, text: str) -> None:
        self.term.warning(text)
