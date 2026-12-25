# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Build the stub's sdist outside the stub and list what it would publish.

A member on the forbidden list stops the run (exit 10); a member on the
pending list is a warning. When the ``build`` module is not installed the
check is reported as not run and left for the person: it is never skipped
silently.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from kovac.core.errors import error

NOT_RUN = "NOT RUN — build module not installed"
#: The step line's reason when the sdist could not be built here.
NOT_RUN_REASON = "not run: the build module is not installed. To install it: python -m pip install build"

#: A builder takes the stub folder and an output folder, and returns the sdist
#: path, or None when it cannot run (the build module is missing).
Builder = Callable[[Path, Path], "Path | None"]


@dataclass(frozen=True)
class SdistResult:
    ran: bool
    members: tuple[str, ...] = ()
    pending: tuple[str, ...] = ()
    warnings: tuple[str, ...] = field(default=())

    @property
    def summary(self) -> str:
        if not self.ran:
            return NOT_RUN
        return f"built and listed, {len(self.members)} members"


def python_build(stub: Path, outdir: Path) -> Path | None:
    """``python -m build --sdist`` with this interpreter, list arguments only."""
    if importlib.util.find_spec("build") is None:
        return None
    completed = subprocess.run(
        [sys.executable, "-m", "build", "--sdist", "--outdir", str(outdir), str(stub)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        lines = [line for line in (completed.stderr or completed.stdout).splitlines() if line.strip()]
        raise error(
            "template_output",
            reason=f"the sdist build failed: {lines[-1].strip() if lines else 'no message'}",
        )
    built = sorted(outdir.glob("*.tar.gz"))
    if len(built) != 1:
        raise error("template_output", reason="the sdist build did not leave exactly one archive")
    return built[0]


def list_members(archive: Path) -> tuple[str, ...]:
    """Member files of an sdist, without its top folder, sorted."""
    with tarfile.open(archive, "r:gz") as tar:
        names = [info.name for info in tar.getmembers() if info.isfile()]
    stripped = []
    for name in names:
        parts = PurePosixPath(name).parts
        stripped.append("/".join(parts[1:]) if len(parts) > 1 else name)
    return tuple(sorted(stripped))


def matches(name: str, entry: str) -> bool:
    """A list entry ending in ``/`` is a folder anywhere in the path; otherwise a file name."""
    if entry.endswith("/"):
        return ("/" + entry) in ("/" + name)
    return PurePosixPath(name).name == entry


def check_sdist(
    stub: Path, forbidden: tuple[str, ...], pending: tuple[str, ...], builder: Builder = python_build
) -> SdistResult:
    """Build into a temporary folder outside the stub, list it, and check the names."""
    outdir = Path(tempfile.mkdtemp(prefix="kovac-sdist-"))
    try:
        archive = builder(stub, outdir)
        if archive is None:
            return SdistResult(ran=False)
        members = list_members(archive)
    finally:
        shutil.rmtree(outdir, ignore_errors=True)
    for name in members:
        if any(matches(name, entry) for entry in forbidden):
            raise error("template_output", reason=f"the sdist contains {name}, which must never be published")
    held = tuple(name for name in members if any(matches(name, entry) for entry in pending))
    warnings = tuple(f"The sdist contains {name}, which is on the pending list." for name in held)
    return SdistResult(ran=True, members=members, pending=held, warnings=warnings)
