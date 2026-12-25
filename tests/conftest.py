# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Test setup, and the results file written at the end of a run when asked.

A plain run writes nothing, so running the tests never changes a tracked file.
With ``KOVAC_RESULTS=1`` set, the run writes ``tests/results.txt``, which holds
one section per Python version. A run replaces only its own section, so one file
shows the whole interpreter matrix. The earlier results files,
``tests/results_2026-12-01.txt`` and ``tests/results_2026-12-03.txt``, are kept as they were.
"""

from __future__ import annotations

import datetime
import hashlib
import os
import platform
import shutil
import stat
import sys
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

RESULTS = Path(__file__).resolve().parent / "results.txt"
#: Set this environment variable to 1 to write the results file.
RESULTS_SWITCH = "KOVAC_RESULTS"
#: pytest version recorded in ``results_2026-12-01.txt``, shown beside this run's version.
PYTEST_IN_FIRST_RESULTS = "9.2.0"
ZIP = SRC / "kovac" / "templates" / "stub_template_v1_0_16.zip"
RULES = SRC / "kovac" / "rules" / "brand_rules.toml"
TITLE = "kovac test results"
FOOTER = [
    "© 2026 Strategos Pty Ltd. All rights reserved.",
    "Aut Viam Inveniam Aut Faciam",
]
SECTION_PREFIX = "[python "


def _sydney_zone_available() -> bool:
    try:
        ZoneInfo("Australia/Sydney")
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return False
    return True


#: For a test whose expected text shows a Sydney date or time. Without the zone data
#: (Windows with no tzdata package) kovac labels local time instead, by design.
needs_sydney_zone = pytest.mark.skipif(
    not _sydney_zone_available(), reason="the system has no time zone data for Australia/Sydney"
)


def with_process_basics(env: dict[str, str]) -> dict[str, str]:
    """``env`` plus what a child process needs to start on Windows: PATH (to find git)
    and SYSTEMROOT (some Python builds cannot load ssl without it)."""
    extra = {name: os.environ[name] for name in ("PATH", "SYSTEMROOT") if os.environ.get(name)}
    return {**env, **extra}


def remove_tree(path: Path) -> None:
    """``shutil.rmtree`` that also removes read-only files, as git writes its objects on Windows."""

    def clear_and_retry(func, name, _info):  # noqa: ANN001
        os.chmod(name, stat.S_IWRITE)
        func(name)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=clear_and_retry)
    else:
        shutil.rmtree(path, onerror=clear_and_retry)


@pytest.fixture
def kovac_env(tmp_path: Path) -> dict[str, str]:
    """An environment with KOVAC_HOME in a fresh temp folder and nothing else set."""
    return {"KOVAC_HOME": str(tmp_path / "kovac_home")}


#: A made-up git identity for tests. Commits made in tests are never signed.
TEST_GIT_NAME = "Example Tester"
TEST_GIT_EMAIL = "tester@example.invalid"


def sealed_git_env(folder: Path, *, identity: bool = True) -> dict[str, str]:
    """Environment for git in tests: a private global config, no system config.

    The machine's own git settings (identity, signing, hooks) never reach a test.
    """
    folder.mkdir(parents=True, exist_ok=True)
    config = folder / "gitconfig"
    lines = ["[commit]", "\tgpgsign = false", "[tag]", "\tgpgsign = false", "[init]", "\tdefaultBranch = main"]
    if identity:
        lines += ["[user]", f"\tname = {TEST_GIT_NAME}", f"\temail = {TEST_GIT_EMAIL}"]
    config.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(folder),
        "GIT_CONFIG_GLOBAL": str(config),
        "GIT_CONFIG_NOSYSTEM": "1",
        "LANG": "C.UTF-8",
    }
    for name in ("SYSTEMROOT", "TEMP", "TMP", "USERPROFILE"):
        if os.environ.get(name):
            env[name] = os.environ[name]
    return env


@pytest.fixture
def git_env(tmp_path: Path) -> dict[str, str]:
    """A sealed git environment with a made-up identity and no signing."""
    return sealed_git_env(tmp_path / "git_home")


#: The commit trailer model used by the writing-command tests (a made-up value).
TEST_TRAILER_MODEL = "Example Model 1"


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    """Everything a writing command needs: a sealed git, a kovac home holding a
    made-up internal-marker list, a trailer model, and workspace and handover folders."""
    from fakes import MADE_UP_MARKER

    home = tmp_path / "kovac_home"
    home.mkdir()
    (home / "internal_markers.txt").write_text(f"# made up\n{MADE_UP_MARKER}\n", encoding="utf-8")
    values = sealed_git_env(tmp_path / "git_home")
    values.update({
        "KOVAC_HOME": str(home),
        "KOVAC_TRAILER_MODEL": TEST_TRAILER_MODEL,
        "KOVAC_WORKSPACE": str(tmp_path / "workspace"),
        "KOVAC_HANDOVER_DIR": str(tmp_path / "handovers"),
    })
    return values


def _sha256(path: Path) -> str:
    if not path.is_file():
        return "not present"
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rel(nodeid: str) -> str:
    return nodeid.split("::", 1)[0].replace("\\", "/")


def _section(stats: dict, exitstatus: int) -> list[str]:
    by_file: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    totals: dict[str, int] = defaultdict(int)
    for outcome in ("passed", "failed", "skipped", "error", "xfailed", "xpassed"):
        for report in stats.get(outcome, []):
            nodeid = getattr(report, "nodeid", "")
            if outcome != "error" and getattr(report, "when", "call") not in ("call", "setup"):
                continue
            by_file[_rel(nodeid) or "(collection)"][outcome] += 1
            totals[outcome] += 1
    version = platform.python_version()
    live = "KOVAC_LIVE=1 (live PyPI checks enabled)" if os.environ.get("KOVAC_LIVE") == "1" else "KOVAC_LIVE not set (live checks skipped)"
    lines = [
        f"{SECTION_PREFIX}{version}]",
        f"run at (UTC): {datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')}",
        f"python {version} · pytest {pytest.__version__} · {platform.system()} {platform.machine()}",
        f"pytest in results_2026-12-01.txt: {PYTEST_IN_FIRST_RESULTS} (3.11, 3.12 and 3.13); this run: {pytest.__version__}",
        f"live: {live}",
        f"bundled zip sha256: {_sha256(ZIP)}",
        f"brand_rules.toml sha256: {_sha256(RULES)}",
        f"pytest exit status: {exitstatus}",
        "totals: " + ", ".join(f"{n} {k}" for k, n in sorted(totals.items())) if totals else "totals: none",
        "by file:",
    ]
    for name in sorted(by_file):
        counts = ", ".join(f"{n} {k}" for k, n in sorted(by_file[name].items()))
        lines.append(f"  {name}: {counts}")
    return lines


def _read_sections() -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    if not RESULTS.is_file():
        return sections
    current: list[str] | None = None
    for line in RESULTS.read_text(encoding="utf-8").split("\n"):
        if line.startswith(SECTION_PREFIX):
            current = [line]
            sections[line] = current
        elif line == FOOTER[0] or line == "---":
            current = None
        elif current is not None and line:
            current.append(line)
    return sections


def results_requested(env=None) -> bool:
    """True only when the person running the tests asked for the results file."""
    env = os.environ if env is None else env
    return env.get(RESULTS_SWITCH) == "1"


def pytest_terminal_summary(terminalreporter, exitstatus, config) -> None:  # noqa: ARG001
    if not results_requested():
        return
    sections = _read_sections()
    mine = _section(terminalreporter.stats, int(exitstatus))
    for key in [k for k in sections if k == mine[0]]:
        del sections[key]
    sections[mine[0]] = mine

    def order(key: str) -> tuple[int, ...]:
        raw = key[len(SECTION_PREFIX):].rstrip("]")
        return tuple(int(p) if p.isdigit() else 0 for p in raw.split("."))

    out = [TITLE, "=" * len(TITLE), ""]
    for key in sorted(sections, key=order):
        out.extend(sections[key])
        out.append("")
    out.extend(["---", *FOOTER, ""])
    RESULTS.write_text("\n".join(out), encoding="utf-8", newline="\n")
    terminalreporter.write_line(f"results written to tests/{RESULTS.name}")
