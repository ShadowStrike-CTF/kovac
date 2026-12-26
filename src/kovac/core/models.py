# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Plain data types shared by the core modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class PublicText(StrEnum):
    RESERVED = "reserved"
    WALLED = "walled"
    RELEASED = "released"


class RunStatus(StrEnum):
    """The status a handover guide reports for a run."""

    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    PREPARED = "PREPARED"
    FAILED = "FAILED"
    DRY_RUN = "DRY-RUN"
    RECORDED = "RECORDED"


class PyPIState(StrEnum):
    AVAILABLE_UNCONFIRMED = "available_unconfirmed"
    TAKEN = "taken"
    UNKNOWN = "unknown"


class GitHubState(StrEnum):
    ABSENT = "absent"
    EXISTS_EMPTY = "exists_empty"
    EXISTS = "exists"
    NOT_CHECKED = "not_checked"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class StubSpec:
    """Validated inputs for one new stub. The version comes from the rules file."""

    slug: str
    display_name: str
    tier: int
    origin: str
    public_text: PublicText
    repo: str
    org: str
    year: int
    family: str | None = None

    @property
    def import_name(self) -> str:
        return self.slug.replace("-", "_")


@dataclass(frozen=True)
class Owner:
    """One PyPI owner role, or a package-metadata name when roles are absent."""

    name: str
    role: str


@dataclass(frozen=True)
class PyPIStatus:
    state: PyPIState
    owners: tuple[Owner, ...] = ()
    owners_from_metadata: bool = False
    organization: str | None = None
    latest_version: str | None = None
    last_upload: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class GitHubStatus:
    state: GitHubState
    url: str | None = None
    reason: str | None = None
    exit_code: int | None = None
    """Exit code of the error behind an ``unknown`` state, if any."""


@dataclass
class HistoryEntry:
    action: str
    at: str
    version: str
    changed: list[str] = field(default_factory=list)
    commit: str | None = None
    tag: str | None = None
    kovac_version: str = ""


@dataclass
class StubRecord:
    """One registry entry. Fields missing from an old (schema 1) entry are None.

    ``adopted``, ``development`` and ``dev_repos`` are optional (schema 3): they are
    set only on a stub taken in with ``kovac adopt`` and left out of the file otherwise.
    ``confirmed_by_hand`` is optional too: the steps a person confirmed with ``kovac done``,
    each as ``{"step", "on"}``. kovac did not check them. ``checked_by_kovac`` has the same
    shape: the steps ``kovac verify`` proved against PyPI and the tagged commit.
    """

    slug: str
    import_name: str | None
    display_name: str | None
    tier: int | None
    origin: str | None
    owner: str | None
    family: str | None
    public_text: str | None
    released_text: str | None
    rules_version: str | None
    version: str | None
    github_org: str | None
    repo: str | None
    github_url: str | None
    local_path: str | None
    template_version: str | None
    created_at: str | None
    updated_at: str | None
    last_tag: str | None
    pending: list[str] = field(default_factory=list)
    history: list[HistoryEntry] = field(default_factory=list)
    adopted: bool | None = None
    development: str | None = None
    dev_repos: list[str] | None = None
    confirmed_by_hand: list[dict[str, str]] | None = None
    checked_by_kovac: list[dict[str, str]] | None = None
