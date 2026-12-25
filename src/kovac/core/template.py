# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The stub template: where it comes from, and how a stub is rendered from it.

Rendering is anchored: each known literal in the template must be found
exactly where expected, or the run stops (exit 10) instead of producing a
half-branded stub. ``TEMPLATE_GUIDE.md`` is never written.
"""

from __future__ import annotations

import hashlib
import io
import re
import tomllib
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path, PurePosixPath

from kovac.core.config import DEFAULT_ORG
from kovac.core.errors import error
from kovac.core.markers import MarkerList
from kovac.core.models import StubSpec
from kovac.core.rules import BrandRules

BUNDLED_ZIP_NAME = "stub_template_v1_0_16.zip"
BUNDLED_ZIP_SHA256 = "3ea6d20a2d7cb0a15dbd21a376223aa13bb90759165fd5ae5115653995c908e2"

PACKAGE_DIR = "src/PACKAGENAME"
INIT_FILE = f"{PACKAGE_DIR}/__init__.py"
SUBSTITUTED = ("pyproject.toml", "README.md", "LICENSE", INIT_FILE)
VERBATIM = (".gitignore", ".github/workflows/publish.yml")
REQUIRED_FILES = ("pyproject.toml", "README.md", "LICENSE", ".gitignore", ".github/workflows/publish.yml", INIT_FILE)
GUIDE = "TEMPLATE_GUIDE.md"

_PUBLISH = ".github/workflows/publish.yml"

#: The lines an earlier template wrote differently: (file, line now, line then), by its version.
EARLIER_LINES: dict[str, tuple[tuple[str, str, str], ...]] = {
    "1.0.15": (
        (
            _PUBLISH,
            "        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1",
            "        uses: actions/checkout@v4",
        ),
        (
            _PUBLISH,
            "        uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0",
            "        uses: actions/setup-python@v5",
        ),
        (_PUBLISH, "        run: pip install build==1.6.1", "        run: pip install build hatchling"),
        (
            _PUBLISH,
            "        uses: pypa/gh-action-pypi-publish@7245906fb61fa33a13554f9d5fb856fe61758086 # v1.14.3",
            "        uses: pypa/gh-action-pypi-publish@release/v1",
        ),
        ("pyproject.toml", 'requires = ["hatchling==1.33.0"]', 'requires = ["hatchling"]'),
    ),
}

HOLDER_LITERAL = "Strategos Pty Ltd"
HOLDER_MATCHES = 6

_VERSION_RE = re.compile(r"stub_template_v(\d+)_(\d+)_(\d+)")
_TOKEN_RE = re.compile(r"\b(PACKAGENAME|DISPLAYNAME|REPONAME|YEAR)\b")
_LEFTOVER_RE = re.compile(r"\b(PACKAGENAME|DISPLAYNAME|REPONAME|ONELINER|YEAR)\b")


@dataclass(frozen=True)
class Anchor:
    """A whole template line that must appear exactly once in its file."""

    name: str
    file: str
    line: str


ANCHORS = (
    Anchor("A1", "pyproject.toml", 'description = "ONELINER. by Strategos."'),
    Anchor("A2", "pyproject.toml", '    {name = "Strategos", email = "r@strategos.au"}'),
    Anchor("A3", "README.md", "ONELINER. by Strategos."),
    Anchor("A4", INIT_FILE, "# DISPLAYNAME — ONELINER"),
    Anchor("A6", "pyproject.toml", 'version = "0.0.1"'),
)


@dataclass(frozen=True)
class RenderResult:
    files: list[Path]
    warnings: list[str] = field(default_factory=list)


def template_version_from_name(name: str) -> str | None:
    """``stub_template_v1_0_16`` → ``"1.0.16"``; None when the name does not say."""
    match = _VERSION_RE.search(name)
    return ".".join(match.groups()) if match else None


def as_earlier(output: dict[str, bytes], version: str) -> dict[str, bytes]:
    """``output`` as the template at ``version`` would have written it. ``output`` is not changed."""
    return with_earlier_lines(output, EARLIER_LINES[version])


def with_earlier_lines(output: dict[str, bytes], changed: Iterable[tuple[str, str, str]]) -> dict[str, bytes]:
    """``output`` with each (file, line now, line then) of ``changed`` put back to the line then."""
    result = dict(output)
    for name, now, then in changed:
        if name in result:
            lines = result[name].decode("utf-8").split("\n")
            result[name] = "\n".join(then if line == now else line for line in lines).encode("utf-8")
    return result


def earlier_lines_in(folder: Path) -> list[tuple[str, str, str]]:
    """The entries of ``EARLIER_LINES`` whose line then is in ``folder``'s files (line endings aside)."""
    held = []
    for changed in EARLIER_LINES.values():
        for name, now, then in changed:
            try:
                data = folder.joinpath(*PurePosixPath(name).parts).read_bytes()
            except OSError:
                continue
            if then.encode("utf-8") in [raw.removesuffix(b"\r") for raw in data.split(b"\n")]:
                held.append((name, now, then))
    return held


def earlier_lines_note(count: int) -> str:
    """What ``adopt`` and ``update`` say about a stub that holds ``count`` earlier lines."""
    if count == 1:
        return "1 line is from an earlier template. kovac leaves it as it is; you do not need to change it."
    return (f"{count} lines are from an earlier template. kovac leaves them as they are; "
            "you do not need to change them.")


def _bundled_bytes() -> bytes:
    return files("kovac.templates").joinpath(BUNDLED_ZIP_NAME).read_bytes()


def _safe_member(name: str) -> bool:
    if not name or name.startswith(("/", "\\")) or "\\" in name:
        return False
    if re.match(r"^[A-Za-z]:", name):
        return False
    return ".." not in PurePosixPath(name).parts


class TemplateSource:
    """The template files in memory, keyed by relative POSIX path."""

    def __init__(self, members: dict[str, bytes], origin: str, version: str | None, warnings: list[str]):
        self.members = members
        self.origin = origin
        self.version = version
        self.warnings = warnings

    @classmethod
    def _from_zip_bytes(cls, data: bytes, origin: str, name: str) -> TemplateSource:
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise error("template_not_found", path=origin) from exc
        members: dict[str, bytes] = {}
        with archive:
            for info in archive.infolist():
                if not _safe_member(info.filename):
                    raise error("template_unsafe_member", path=origin, name=info.filename)
                if info.is_dir():
                    continue
                members[info.filename] = archive.read(info)
        tops = {name.split("/", 1)[0] for name in members}
        if len(tops) == 1 and all("/" in name for name in members):
            top = tops.pop() + "/"
            members = {name[len(top):]: data for name, data in members.items()}
        return cls._with_version(members, origin, name)

    @classmethod
    def _with_version(cls, members: dict[str, bytes], origin: str, name: str) -> TemplateSource:
        version = template_version_from_name(name)
        warnings = []
        if version is None:
            warnings.append(f'Template version could not be determined from "{name}".')
        return cls(members, origin, version, warnings)

    @classmethod
    def bundled(cls) -> TemplateSource:
        """The bundled template, after its SHA-256 check."""
        data = _bundled_bytes()
        if hashlib.sha256(data).hexdigest() != BUNDLED_ZIP_SHA256:
            raise error("template_hash", name=BUNDLED_ZIP_NAME)
        return cls._from_zip_bytes(data, f"(bundled) {BUNDLED_ZIP_NAME}", Path(BUNDLED_ZIP_NAME).stem)

    @classmethod
    def from_zip(cls, path: Path) -> TemplateSource:
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise error("template_not_found", path=path) from exc
        return cls._from_zip_bytes(data, str(path), path.stem)

    @classmethod
    def from_dir(cls, path: Path) -> TemplateSource:
        members: dict[str, bytes] = {}
        for item in sorted(path.rglob("*")):
            if item.is_symlink():
                raise error("template_unsafe_member", path=path, name=item.relative_to(path).as_posix())
            if item.is_file():
                members[item.relative_to(path).as_posix()] = item.read_bytes()
        return cls._with_version(members, str(path), path.name)

    @classmethod
    def resolve(cls, path: Path | None) -> TemplateSource:
        """``None`` → the bundled zip; a directory or a ``.zip`` file → that template."""
        if path is None:
            return cls.bundled()
        if path.is_dir():
            return cls.from_dir(path)
        if path.is_file() and path.suffix.lower() == ".zip":
            return cls.from_zip(path)
        raise error("template_not_found", path=path)

    def check_required(self, markers: MarkerList) -> None:
        """Required files present, no unknown file, and no internal-only text in any file."""
        for name in REQUIRED_FILES:
            if name not in self.members:
                raise error("template_invalid", path=self.origin, file=name)
        unknown = sorted(set(self.members) - set(REQUIRED_FILES) - {GUIDE})
        if unknown:
            raise error("template_output", reason=f"the template has files kovac does not render: {', '.join(unknown)}")
        check_internal_text(self.members, markers)

    def _text(self, name: str) -> str:
        try:
            return self.members[name].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise error("template_output", reason=f"{name} is not UTF-8 text") from exc

    def render(self, spec: StubSpec, rules: BrandRules, dest: Path, markers: MarkerList) -> RenderResult:
        """Write the six stub files for ``spec`` into ``dest`` (new or empty)."""
        output, warnings = self.render_output(spec, rules, markers)
        return RenderResult(_write(output, dest), warnings)

    def render_output(
        self, spec: StubSpec, rules: BrandRules, markers: MarkerList, version: str | None = None
    ) -> tuple[dict[str, bytes], list[str]]:
        """The six stub files for ``spec``, in memory, keyed by relative path. Nothing is written.

        ``version`` sets the version line instead of the rules' initial version; ``adopt``
        uses it to render what a stub at another version should say.
        """
        version = rules.initial_version if version is None else version
        self.check_required(markers)
        rules.check_origin_tier(spec.origin, spec.tier)
        entry = rules.tier(spec.tier)
        mode = str(spec.public_text)
        public_line = rules.public_line(spec.tier, mode, spec.display_name)
        header = rules.header(spec.tier, mode, spec.display_name)
        replacements = {
            "A1": f'description = "{public_line}"',
            "A2": f'    {{name = "{entry.author}", email = "r@strategos.au"}}',
            "A3": public_line,
            "A4": f"# {spec.display_name} — {header}",
            "A6": f'version = "{version}"',
        }

        texts = {name: self._text(name) for name in SUBSTITUTED}

        # Every anchored literal is counted on the untouched template first, so a
        # user value can never change a count.
        for anchor in ANCHORS:
            found = texts[anchor.file].split("\n").count(anchor.line)
            if found != 1:
                raise error("template_drift", file=anchor.file, edit=anchor.name, n=found, m=1)
        holder_found = sum(text.count(HOLDER_LITERAL) for text in texts.values())
        if holder_found != HOLDER_MATCHES:
            raise error("template_drift", file=", ".join(SUBSTITUTED), edit="A5", n=holder_found, m=HOLDER_MATCHES)

        # Anchored edits, line by line: an anchor line is replaced whole; any other
        # line has the holder literal replaced. No anchor line holds the holder.
        anchors_by_file: dict[str, dict[str, str]] = {}
        for anchor in ANCHORS:
            anchors_by_file.setdefault(anchor.file, {})[anchor.line] = replacements[anchor.name]
        for name in SUBSTITUTED:
            table = anchors_by_file.get(name, {})
            lines = [
                table[line] if line in table else line.replace(HOLDER_LITERAL, entry.holder)
                for line in texts[name].split("\n")
            ]
            texts[name] = "\n".join(lines)

        # One token pass.
        lookup = {
            "PACKAGENAME": spec.slug,
            "DISPLAYNAME": spec.display_name,
            "REPONAME": spec.repo,
            "YEAR": str(spec.year),
        }
        for name in SUBSTITUTED:
            text = re.sub(r"src/PACKAGENAME", "src/" + spec.import_name, texts[name])
            texts[name] = _TOKEN_RE.sub(lambda m: lookup[m.group(1)], text)

        warnings = list(self.warnings)
        if spec.org != DEFAULT_ORG:
            for name in ("pyproject.toml", "README.md"):
                texts[name] = texts[name].replace(f"github.com/{DEFAULT_ORG}/", f"github.com/{spec.org}/")
            warnings.append(f"Template links assume {DEFAULT_ORG}; rewritten to {spec.org}.")

        output: dict[str, bytes] = {}
        for name in SUBSTITUTED:
            output[name.replace(PACKAGE_DIR, "src/" + spec.import_name)] = texts[name].encode("utf-8")
        for name in VERBATIM:
            output[name] = self.members[name]

        self._post_check(output, spec, rules, public_line, entry.author, entry.owner, version)
        check_internal_text(output, markers)
        return output, warnings

    @staticmethod
    def _post_check(
        output: dict[str, bytes], spec: StubSpec, rules: BrandRules, public_line: str, author: str, owner: str,
        version: str,
    ) -> None:
        expected = sorted(
            name.replace(PACKAGE_DIR, "src/" + spec.import_name) for name in REQUIRED_FILES
        )
        if sorted(output) != expected:
            raise error("template_output", reason="the rendered file list is not the six stub files")
        for name in output:
            if PurePosixPath(name).name in rules.sdist_forbidden:
                raise error("template_output", reason=f"{name} must never be written")
        for name, data in sorted(output.items()):
            text = data.decode("utf-8")
            match = _LEFTOVER_RE.search(text)
            if match:
                raise error("template_leftover", token=match.group(1), file=name)
            if owner == "shadowstrike" and HOLDER_LITERAL in text:
                raise error("template_output", reason=f'"{HOLDER_LITERAL}" is left in {name}')
        try:
            project = tomllib.loads(output["pyproject.toml"].decode("utf-8"))["project"]
        except (tomllib.TOMLDecodeError, KeyError) as exc:
            raise error("template_output", reason=f"pyproject.toml does not parse ({exc})") from exc
        checks = {
            "project.name": (project.get("name"), spec.slug),
            "project.version": (project.get("version"), version),
            "project.description": (project.get("description"), public_line),
            "project.authors[0].name": ((project.get("authors") or [{}])[0].get("name"), author),
        }
        for label, (found, wanted) in checks.items():
            if found != wanted:
                raise error("template_output", reason=f"pyproject.toml {label} is {found!r}, expected {wanted!r}")


def check_internal_text(files_by_name: dict[str, bytes], markers: MarkerList) -> None:
    """Refuse (exit 10) if any file holds internal-only text. Names the file and line only."""
    for name in sorted(files_by_name):
        text = files_by_name[name].decode("utf-8", errors="replace")
        line = markers.first_hit_line(text)
        if line is not None:
            raise error("template_internal_marker", file=name, line=line)


def _write(output: dict[str, bytes], dest: Path) -> list[Path]:
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise error("target_exists", path=dest)
    written = []
    for name in sorted(output):
        target = dest.joinpath(*PurePosixPath(name).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(output[name])
        written.append(target)
    return written
