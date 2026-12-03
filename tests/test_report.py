# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The update report: its fixed lines, statuses and the masking of old lines."""

from __future__ import annotations

import datetime
import hashlib

import pytest

from kovac.core import report
from kovac.core.handover import LocalTime
from kovac.core.models import RunStatus
from kovac.core.stubfile import LineChange

WHEN = LocalTime(datetime.datetime(2026, 12, 3, 12, 7), "Sydney time")
OWN = "Reserved name — Example Tool. by Strategos."


def _report(**changes) -> report.UpdateReport:
    base = dict(
        display="Example Tool", slug="exampletool", when=WHEN, kovac_version="1.0.0", status=RunStatus.PREPARED,
        tier=2, owner="strategos", origin="c", rules_version="6", old_version="0.0.9", new_version="0.0.10",
        commit="c" * 40, parent="p" * 40, tag_made=True, tag_pushed_at=None, snapshot="/snap",
        files=[("README.md", "a" * 64, "b" * 64)],
        changes=[LineChange("README.md", 3, OWN.encode("utf-8"), OWN, "Strategos tool. Coming soon.")],
        own_renderings=frozenset({OWN}),
    )
    base.update(changes)
    return report.UpdateReport(**base)


def test_up05_layout():
    text = report.render(_report())
    assert text.split("\n")[:12] == [
        "# Update report — Example Tool (exampletool)",
        "Run: 2026-12-03 12:07 Sydney · kovac 1.0.0 · status PREPARED",
        "Tier 2 · owner strategos · origin c · rules_version 6",
        "Version: 0.0.9 → 0.0.10 (0.0.x step)",
        "Tag v0.0.10: not pushed",
        f"Commit: {'c' * 40} (new commit on {'p' * 40}; nothing amended)",
        f"Tag: v0.0.10 → {'c' * 40}",
        "Released per kovac registry: no. The release record was not consulted.",
        "Version at PyPI: not checked by kovac (check old and new before typing the tag)",
        "Pushes after this run: not recorded here; compare the commit and tag above with GitHub",
        "Snapshot: /snap (local only; never attach to a chat)",
        "",
    ]
    assert f"| README.md | {'a' * 64} | {'b' * 64} |" in text
    assert f"| README.md | 3 | {OWN} | Strategos tool. Coming soon. |" in text


def test_up05_other_old_text_is_masked_by_its_raw_line_hash():
    raw = "Some capability sentence written by hand.\r".encode("utf-8")
    change = LineChange("README.md", 3, raw[:-1], "Some capability sentence written by hand.", "Strategos tool. Coming soon.")
    text = report.render(_report(changes=[change]))
    digest = hashlib.sha256(b"Some capability sentence written by hand.").hexdigest()
    assert f"| README.md | 3 | [masked] sha256:{digest} | Strategos tool. Coming soon. |" in text
    assert "capability sentence" not in text


def test_up04a_pushed_tag_line():
    pushed = LocalTime(datetime.datetime(2026, 12, 3, 12, 9), "Sydney time")
    text = report.render(_report(status=RunStatus.COMPLETE, tag_pushed_at=pushed))
    assert "Tag v0.0.10: pushed by kovac after the tag was typed at 2026-12-03 12:09 Sydney" in text


def test_local_time_label_when_sydney_is_unknown():
    when = LocalTime(datetime.datetime(2026, 12, 3, 1, 7), "local time (UTC+00:00)")
    assert "Run: 2026-12-03 01:07 local time (UTC+00:00) · " in report.render(_report(when=when))


@pytest.mark.parametrize("status", [RunStatus.FAILED, RunStatus.DRY_RUN, RunStatus.RECORDED])
def test_only_three_statuses(status):
    with pytest.raises(ValueError):
        report.render(_report(status=status))
