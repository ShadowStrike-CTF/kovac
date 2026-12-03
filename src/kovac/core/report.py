# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The update report: what one ``update`` run changed, for review.

It records only what kovac did in its run and is never edited afterwards.
An old line is shown as text only when it is one of kovac's own renderings
for this stub (its walled or reserved text and the lines around it);
anything else is shown only as the SHA-256 of the line's raw bytes, so
text kovac did not write never leaves the machine through the report.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from kovac.core.handover import LocalTime
from kovac.core.models import RunStatus
from kovac.core.stubfile import LineChange

REPORT_STATUSES = (RunStatus.PREPARED, RunStatus.PARTIAL, RunStatus.COMPLETE)


@dataclass
class UpdateReport:
    display: str
    slug: str
    when: LocalTime
    kovac_version: str
    status: RunStatus
    tier: int
    owner: str
    origin: str
    rules_version: str
    old_version: str
    new_version: str
    commit: str
    parent: str
    tag_made: bool
    tag_pushed_at: LocalTime | None
    snapshot: str
    files: list[tuple[str, str, str]] = field(default_factory=list)
    """(file, old SHA-256, new SHA-256)."""
    changes: list[LineChange] = field(default_factory=list)
    own_renderings: frozenset[str] = frozenset()
    """Every line text kovac itself would write for this stub, walled or reserved."""


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def _when(moment: LocalTime) -> str:
    label = "Sydney" if moment.label == "Sydney time" else moment.label
    return f"{moment.moment.strftime('%Y-%m-%d %H:%M')} {label}"


def old_cell(change: LineChange, own: Iterable[str]) -> str:
    if change.old in set(own):
        return _cell(change.old)
    return f"[masked] sha256:{change.old_sha256}"


def render(report: UpdateReport) -> str:
    if report.status not in REPORT_STATUSES:
        raise ValueError(f"an update report has no status {report.status}")
    tag = f"v{report.new_version}"
    if report.tag_pushed_at is not None:
        tag_line = f"Tag {tag}: pushed by kovac after the tag was typed at {_when(report.tag_pushed_at)}"
    else:
        tag_line = f"Tag {tag}: not pushed"
    out = [
        f"# Update report — {report.display} ({report.slug})",
        f"Run: {_when(report.when)} · kovac {report.kovac_version} · status {report.status}",
        f"Tier {report.tier} · owner {report.owner} · origin {report.origin} · rules_version {report.rules_version}",
        f"Version: {report.old_version} → {report.new_version} (0.0.x step)",
        tag_line,
        f"Commit: {report.commit} (new commit on {report.parent}; nothing amended)",
        f"Tag: {tag} → {report.commit}" if report.tag_made else f"Tag: {tag} not made (--no-tag)",
        "Released per kovac registry: no. The release record was not consulted.",
        "Version at PyPI: not checked by kovac (check old and new before typing the tag)",
        "Pushes after this run: not recorded here; compare the commit and tag above with GitHub",
        f"Snapshot: {report.snapshot} (local only; never attach to a chat)",
        "",
        "## Files",
        "| File | Old SHA-256 | New SHA-256 |",
        "|---|---|---|",
    ]
    out += [f"| {_cell(name)} | {old} | {new} |" for name, old, new in report.files]
    out += ["", "## Lines changed", "| File | Line | Old | New |", "|---|---|---|---|"]
    out += [
        f"| {_cell(change.file)} | {change.line} | {old_cell(change, report.own_renderings)} | {_cell(change.new)} |"
        for change in report.changes
    ]
    return "\n".join(out) + "\n"
