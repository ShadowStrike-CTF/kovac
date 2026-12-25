# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""``kovac adopt``: take a stub made before kovac into the registry.

Registry only: no file in the stub changes, no commit is made, nothing is
pushed and no network call is made. kovac asks the tier, origin and public
text once, renders what the six stub files should say for those answers,
and compares that line by line with the files on disk. Any difference is
refused (exit 15), listing the first ten lines that differ; a line kovac
did not write itself is shown only as the SHA-256 of its bytes. A line an
earlier template wrote differently is accepted either way. A stub at
0.1.0 or above is still adopted and recorded, and ``update`` will refuse it.
A working tool is refused with its own message, before any question: its
version is one ``update`` would refuse, and git tracks a Python file that no
stub has.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from kovac import __version__
from kovac.core import inventory, validate
from kovac.core.errors import ExitCode, error
from kovac.core.models import HistoryEntry, PublicText, StubRecord, StubSpec
from kovac.core.new import PROMPT_C2, PROMPT_ORIGIN, PROMPT_TIER, PUBLIC_STEPS, text_prompt, tier_words
from kovac.core.stubfile import line_sha256
from kovac.core.template import TemplateSource, earlier_lines_in, earlier_lines_note, with_earlier_lines

COMMAND = "adopt"
#: The most differences shown; a longer list ends with how many more there are.
MAX_SHOWN = 10
PROMPT_CONFIRM = "Record {display} ({slug}) in the registry? kovac will not change any file. [y/N]: "
_YEAR_RE = re.compile(r"©\s*(\d{4})\b")
_VERSION_SHAPE_RE = re.compile(r"^[0-9A-Za-z.+!-]+$")
_GITHUB_RE = re.compile(r"github\.com[/:]([^/:]+)/([^/]+?)(?:\.git)?/?$", re.IGNORECASE)


@dataclass
class AdoptOptions:
    slug: str
    path: Path | None = None
    stubs_dir: Path = Path(".")
    scan_roots: list[Path] = field(default_factory=list)
    tier: str | None = None
    origin: str | None = None
    text: str | None = None
    org: str = ""
    template: Path | None = None
    yes: bool = False
    no_input: bool = False
    dry_run: bool = False


@dataclass
class AdoptOutcome:
    exit_code: int
    lines: list[str] = field(default_factory=list)
    record: StubRecord | None = None


@dataclass(frozen=True)
class Difference:
    file: str
    line: int | None
    """1-based line number; None when the whole file is missing."""
    expected: str | None
    found_raw: bytes | None
    """The disk line's bytes without its line ending; None when there is no such line."""


def _lines(data: bytes) -> list[bytes]:
    return [raw[:-1] if raw.endswith(b"\r") else raw for raw in data.split(b"\n")]


def compare(folder: Path, output: dict[str, bytes]) -> list[Difference]:
    """Every line where the files on disk differ from ``output`` (line endings aside)."""
    found: list[Difference] = []
    for name in sorted(output):
        path = folder.joinpath(*PurePosixPath(name).parts)
        try:
            disk = path.read_bytes()
        except OSError:
            found.append(Difference(name, None, None, None))
            continue
        want, have = _lines(output[name]), _lines(disk)
        for index in range(max(len(want), len(have))):
            expected = want[index] if index < len(want) else None
            actual = have[index] if index < len(have) else None
            if expected != actual:
                found.append(Difference(
                    name, index + 1, None if expected is None else expected.decode("utf-8"), actual,
                ))
    return found


def shown_line(raw: bytes | None, own: set[str]) -> str:
    """A disk line as it may be shown: as text only when kovac itself would write it."""
    if raw is None:
        return "(no line)"
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    if text is not None and text in own:
        return text
    return f"[masked] sha256:{line_sha256(raw)}"


def difference_lines(differences: list[Difference], own: set[str]) -> list[str]:
    lines = []
    for diff in differences[:MAX_SHOWN]:
        if diff.line is None:
            lines.append(f"  {diff.file}: missing")
            continue
        expected = "(no line)" if diff.expected is None else diff.expected
        lines.append(f"  {diff.file} line {diff.line}: kovac would write: {expected}")
        lines.append(f"  {' ' * len(diff.file)}      found: {shown_line(diff.found_raw, own)}")
    if len(differences) > MAX_SHOWN:
        lines.append(f"  … and {len(differences) - MAX_SHOWN} more.")
    return lines


def read_readme(folder: Path) -> tuple[str | None, int | None]:
    """The display name (README line 1, ``# {display}``) and the copyright year."""
    try:
        lines = [raw.decode("utf-8", errors="replace") for raw in _lines((folder / "README.md").read_bytes())]
    except OSError:
        return None, None
    display = lines[0][2:] if lines and lines[0].startswith("# ") and lines[0][2:].strip() else None
    year = next((int(m.group(1)) for line in lines if (m := _YEAR_RE.search(line))), None)
    return display, year


def org_and_repo(remote: str | None, default_org: str, slug: str) -> tuple[str, str]:
    """Owner and repository from a GitHub ``origin`` URL; otherwise the default org and the slug."""
    match = _GITHUB_RE.search(remote or "")
    if match:
        return match.group(1), match.group(2)
    return default_org, inventory.repo_name_from_url(remote) or slug


class AdoptRun:
    def __init__(self, opts: AdoptOptions, ctx) -> None:
        self.opts, self.ctx, self.rules = opts, ctx, ctx.rules

    # --- asking, as "kovac new" asks --------------------------------------------------

    def _ask(self, prompt: str, check, value: str | None, field_name: str, flag: str) -> str:
        if value is not None:
            result = check(value)
            if result.ok:
                return result.value
            if self.opts.no_input:
                validate.require(result, field_name)
            self.ctx.reporter.info(f"  ✘ {result.error}")
        elif self.opts.no_input:
            raise error("missing_field", field=field_name, flag=flag)
        while True:
            result = check(self.ctx.prompter.ask(prompt))
            if result.ok:
                return result.value
            self.ctx.reporter.info(f"  ✘ {result.error}")

    def _answers(self, display: str) -> tuple[int, str, str]:
        opts, rules = self.opts, self.rules
        tier = int(self._ask(PROMPT_TIER, validate.tier, opts.tier, "Tier", "--tier"))
        entry = rules.tier(tier)
        origin = self._ask(
            PROMPT_ORIGIN, lambda raw: validate.origin(raw, rules.accepted_origins), opts.origin, "Origin", "--origin",
        )
        rules.check_origin_tier(origin, tier)
        if rules.needs_written_assignment(origin, tier):
            prompt = PROMPT_C2.format(display=display, origin=origin, tier=tier, holder=entry.holder)
            if opts.no_input or not self.ctx.prompter.confirm(prompt):
                raise error(
                    "rule_refused",
                    reason=f"{display} has origin {origin}; a Tier {tier} stub needs the IP assigned to "
                           f"{entry.holder} in writing first.",
                )
        if opts.text is not None or opts.no_input:
            text = opts.text or rules.default_text
            validate.require(validate.text_mode(text), "Public text")
        else:
            prompt = text_prompt(rules, tier, display)
            text = self._ask(prompt, lambda raw: validate.text_mode(raw or "1"), None, "Public text", "--text")
        return tier, origin, text

    # --- the run ----------------------------------------------------------------------

    def folder(self) -> Path:
        folder = self.opts.path or (self.opts.stubs_dir / self.opts.slug)
        if not folder.is_dir():
            raise error("adopt_no_folder", path=folder, config_path=self.ctx.config.path)
        if not (folder / ".git").exists():
            raise error("adopt_no_git", path=folder)
        return folder

    def _above(self, version: str) -> bool:
        """Whether ``update`` would refuse this version."""
        refuses_from = validate.parse_version(self.rules.update_refuses_from or "") or validate.STUB_CEILING
        parts = validate.parse_version(version)
        return parts is None or parts >= refuses_from

    def _refuse_working_tool(self, folder: Path, slug: str, version: str) -> None:
        own = inventory.stub_files(slug.replace("-", "_"))
        if any(name.endswith(".py") and name not in own for name in self.ctx.git.ls_files(folder)):
            raise error("adopt_working_tool", slug=slug, version=version)

    def run(self) -> AdoptOutcome:
        opts, ctx, rules = self.opts, self.ctx, self.rules
        slug = validate.require(validate.slug(opts.slug), "Package name")
        if ctx.registry.get(slug) is not None:
            raise error("already_registered", slug=slug)
        folder = self.folder()
        _, version = inventory.read_project(folder)
        readable = version is not None and _VERSION_SHAPE_RE.match(version) is not None
        above = readable and self._above(version)
        if above:
            self._refuse_working_tool(folder, slug, version)

        display, year = read_readme(folder)
        if display is None:
            raise error("layout_unrecognised", field="the display name", file="README.md",
                        pattern_example="# Example Tool")
        if ctx.markers.hit(display):
            # Checked before any prompt can show the name.
            raise error("template_internal_marker", file="README.md", line=1)
        if not readable:
            raise error("layout_unrecognised", field="the version", file="pyproject.toml",
                        pattern_example='version = "0.0.1"')
        remote = ctx.git.run(["remote", "get-url", "origin"], folder, check=False)
        remote_url = remote.stdout.strip() if remote.returncode == 0 else None
        org, repo = org_and_repo(remote_url, opts.org, slug)
        year = year or ctx.clock().astimezone().year

        if not opts.no_input and None in (opts.tier, opts.origin, opts.text):
            ctx.reporter.info(f"Answer as {slug} was made: kovac checks its files against these answers "
                              "and changes nothing.")
        tier, origin, text = self._answers(display)
        entry = rules.tier(tier)
        template = TemplateSource.resolve(opts.template)
        # Each older line the stub holds is accepted: the output to compare with takes it too.
        earlier = earlier_lines_in(folder)
        outputs = {}
        for mode in ("walled", "reserved"):
            spec = StubSpec(slug, display, tier, origin, PublicText(mode), repo, org, year)
            output, _ = template.render_output(spec, rules, ctx.markers, version=version)
            outputs[mode] = with_earlier_lines(output, earlier)
        own = {line.decode("utf-8") for data in outputs[text].values() for line in _lines(data)}
        own |= {line.decode("utf-8") for data in outputs["walled" if text == "reserved" else "reserved"].values()
                for line in _lines(data)}
        differences = compare(folder, outputs[text])
        if differences:
            first = differences[0]
            raise error(
                "layout_unrecognised",
                field="the whole file" if first.line is None else f"line {first.line} as kovac would write it",
                file=first.file,
                pattern_example=first.expected if first.expected is not None else "(no line)",
                details=(
                    f"{len(differences)} line(s) differ from what kovac would write for these answers:",
                    *difference_lines(differences, own),
                    "Nothing was written. If an answer was wrong (tier, origin or public text), "
                    "run kovac adopt again with the right one.",
                    f"kovac took the GitHub owner and repository {org}/{repo} from "
                    + ("the origin remote." if remote_url else "the github_org setting and the name (no origin remote)."),
                ),
            )

        if above:
            ctx.reporter.warning(
                f"{slug} is at {version}. A stub at 0.1.0 or above needs a decision by whoever keeps your brand rules first; kovac will not "
                'choose its next version. It is adopted and recorded, and "kovac update" will refuse it.'
            )
        development, dev_repos = inventory.facts_for(folder, slug, opts.scan_roots, ctx.git)
        head = ctx.git.run(["rev-parse", "-q", "--verify", "HEAD^{commit}"], folder, check=False)
        commit = head.stdout.strip() if head.returncode == 0 and head.stdout.strip() else None
        now = ctx.now()
        record = StubRecord(
            slug=slug, import_name=slug.replace("-", "_"), display_name=display, tier=tier, origin=origin,
            owner=entry.owner, family=None, public_text=text, released_text=None,
            rules_version=rules.rules_version, version=version, github_org=org, repo=repo,
            github_url=f"https://github.com/{org}/{repo}", local_path=str(folder.resolve()),
            template_version=None, created_at=now, updated_at=now, last_tag=None,
            # Never pushed (no origin remote): every public step is still to do.
            pending=[] if remote_url else list(PUBLIC_STEPS),
            history=[HistoryEntry(COMMAND, now, version, [], commit, None, __version__)],
            adopted=True, development=development, dev_repos=dev_repos,
        )
        shown_dev = inventory.NOT_CHECKED_SHOWN if development == inventory.NOT_CHECKED else development
        matches = "this template or an earlier one" if earlier else "what kovac would write"
        for line in (
            f"Adopt {slug}: every stub file matches {matches}.",
            f"  Display     : {display}",
            f"  Tier        : {tier_words(tier, entry)}, origin {origin}",
            f"  Public text : {text}",
            f"  Version     : {version}",
            f"  GitHub      : github.com/{org}/{repo}" + ("" if remote_url else " (no origin remote yet)"),
            f"  Local       : {folder.resolve()}",
            f"  Development : {shown_dev}" + (f" ({'; '.join(dev_repos)})" if dev_repos else ""),
        ):
            ctx.reporter.info(line)
        if earlier:
            ctx.reporter.info(earlier_lines_note(len(earlier)))
        if opts.dry_run:
            return AdoptOutcome(int(ExitCode.OK), ["Dry run: nothing was written."], record)
        if not opts.yes:
            if opts.no_input or not ctx.prompter.confirm(PROMPT_CONFIRM.format(display=display, slug=slug)):
                raise error("aborted")
        ctx.registry.upsert(record)
        lines = [f"kovac — adopted {display} ({slug}). No file was changed.",
                 f"  Registry: {ctx.registry.path} updated"]
        if above:
            lines.append(f'  "kovac update {slug}" will refuse it: it is at {version}.')
        else:
            lines.append(f'  Next: "kovac update {slug}" can now change it.')
        return AdoptOutcome(int(ExitCode.OK), lines, record)
