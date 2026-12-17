# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""A test run writes the results file only when asked, so it never changes a tracked file."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

from conftest import RESULTS, RESULTS_SWITCH, results_requested

TESTS = Path(__file__).resolve().parent


def _snapshot() -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(TESTS.glob("results*.txt"))}


def test_rs01_results_only_when_the_switch_is_exactly_1():
    assert results_requested({RESULTS_SWITCH: "1"})
    for value in ("", "0", "yes", "true", " 1"):
        assert not results_requested({RESULTS_SWITCH: value})
    assert not results_requested({})
    assert RESULTS.name == "results.txt"


def test_rs02_a_plain_run_writes_no_results_file():
    env = {k: v for k, v in os.environ.items() if k != RESULTS_SWITCH}
    before = _snapshot()
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         str(TESTS / "test_errors.py")],
        cwd=str(TESTS.parent), env=env, capture_output=True, text=True, encoding="utf-8", check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "results written" not in completed.stdout
    assert _snapshot() == before


def test_rs03_earlier_results_files_are_named_by_their_run_date():
    earlier = sorted(TESTS.glob("results_*.txt"))
    assert earlier
    for path in earlier:
        match = re.fullmatch(r"results_(\d{4}-\d{2}-\d{2})\.txt", path.name)
        assert match, path.name
        fifth = path.read_text(encoding="utf-8").split("\n")[4]
        assert fifth.startswith(f"run at (UTC): {match.group(1)}T"), (path.name, fifth)
