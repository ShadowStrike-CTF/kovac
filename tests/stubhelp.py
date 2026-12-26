# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Made-up stub folders and development repos, as a person's disk might hold them.

Every name here is made up. Folders are made under the test's temporary folder.
"""

from __future__ import annotations

from pathlib import Path

from fakes import made_up_markers

from kovac.core.git import GitRunner
from kovac.core.models import PublicText, StubSpec
from kovac.core.rules import load_rules
from kovac.core.template import EARLIER_LINES, TemplateSource, as_earlier

YEAR = 2026
#: The template version before the bundled one, and the lines it wrote differently.
EARLIER = "1.0.15"
CHANGED = EARLIER_LINES[EARLIER]


def render_stub(folder: Path, slug: str = "exampletool", display: str = "Example Tool", tier: int = 4,
                origin: str = "c", mode: str = "walled", org: str = "ShadowStrike-CTF") -> Path:
    """Write the six stub files from the bundled template, as kovac would render them."""
    spec = StubSpec(slug=slug, display_name=display, tier=tier, origin=origin, public_text=PublicText(mode),
                    repo=slug, org=org, year=YEAR)
    TemplateSource.bundled().render(spec, load_rules(None), folder, made_up_markers())
    return folder


def make_earlier(folder: Path, older: tuple[int, ...] = (0, 1, 2, 3, 4)) -> None:
    """Give a stub the lines the earlier template wrote. ``older`` picks which of the five."""
    names = {name for name, _, _ in CHANGED}
    output = as_earlier({name: (folder / name).read_bytes() for name in names}, EARLIER)
    for index, (name, now, then) in enumerate(CHANGED):
        if index not in older:
            output[name] = output[name].replace(then.encode("utf-8"), now.encode("utf-8"))
    for name, data in output.items():
        (folder / name).write_bytes(data)


def earlier_note(count: int) -> str:
    """What kovac says about that many older lines."""
    if count == 1:
        return "1 line is from an earlier template. kovac leaves it as it is; you do not need to change it."
    return f"{count} lines are from an earlier template. kovac leaves them as they are; you do not need to change them."


def git_commit_all(env: dict[str, str], folder: Path, message: str = "test: made-up stub") -> None:
    """Commit every file in ``folder`` by path (a made-up history for the test)."""
    git = GitRunner(env)
    if not (folder / ".git").exists():
        git.init(folder)
    names = [p.relative_to(folder).as_posix() for p in sorted(folder.rglob("*"))
             if p.is_file() and ".git" not in p.relative_to(folder).parts]
    git.add_paths(folder, names)
    git.commit(folder, message)


def git_stub(env: dict[str, str], folder: Path, *, version: str = "0.0.1", remote: str | None = None,
             extra: dict[str, str] | None = None, **render) -> Path:
    """A stub folder under git, as made by hand before kovac."""
    render_stub(folder, **render)
    if version != "0.0.1":
        pyproject = folder / "pyproject.toml"
        text = pyproject.read_text(encoding="utf-8").replace('version = "0.0.1"', f'version = "{version}"')
        pyproject.write_text(text, encoding="utf-8", newline="\n")
    for name, text in (extra or {}).items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    git_commit_all(env, folder)
    if remote:
        GitRunner(env).add_remote(folder, remote)
    return folder


def dev_repo(env: dict[str, str], folder: Path, remote: str | None = None) -> Path:
    """A made-up development repo with one commit."""
    folder.mkdir(parents=True)
    (folder / "notes.txt").write_text("made-up work\n", encoding="utf-8", newline="\n")
    git_commit_all(env, folder, "test: made-up work")
    if remote:
        GitRunner(env).add_remote(folder, remote)
    return folder
