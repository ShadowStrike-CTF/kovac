# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The core never talks to the terminal or ends the process itself."""

from __future__ import annotations

import ast
from pathlib import Path

CORE = Path(__file__).resolve().parent.parent / "src" / "kovac" / "core"
FORBIDDEN_CALLS = {"print", "input"}


def _offences(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in FORBIDDEN_CALLS:
                found.append(f"{path.name}:{node.lineno} {func.id}()")
            if isinstance(func, ast.Attribute) and func.attr == "exit" and isinstance(func.value, ast.Name) and func.value.id == "sys":
                found.append(f"{path.name}:{node.lineno} sys.exit()")
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
            func = node.exc.func
            if isinstance(func, ast.Name) and func.id == "SystemExit":
                found.append(f"{path.name}:{node.lineno} SystemExit")
    return found


def test_core_has_no_print_input_or_exit():
    files = sorted(CORE.glob("*.py"))
    assert files, "core package not found"
    offences = [o for path in files for o in _offences(path)]
    assert offences == []
