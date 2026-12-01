# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Package metadata."""

from __future__ import annotations

import tomllib
from pathlib import Path

import kovac

ROOT = Path(__file__).resolve().parent.parent


def test_version_matches_pyproject_and_is_unchanged():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["version"] == "1.0.0"
    assert kovac.__version__ == data["project"]["version"]


def test_package_header_lines_are_kept():
    lines = (ROOT / "src" / "kovac" / "__init__.py").read_text(encoding="utf-8").split("\n")
    assert lines[:3] == [
        "# Kovač — Strategos project scaffold and namespace tooling.",
        "# © 2026 Strategos Pty Ltd. All rights reserved.",
        "# Aut Viam Inveniam Aut Faciam",
    ]
