# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Brand rules: loaded from ``brand_rules.toml`` and checked before use.

The rules decide, for a tier and a public-text mode, the owner, holder,
author, suffix, public line and ``__init__`` header. A file that breaks the
load rules is refused with exit 10 before anything is written.
"""

from __future__ import annotations

import re
import string
import tomllib
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

from kovac.core.errors import error
from kovac.core.validate import parse_version

BUNDLED_NAME = "brand_rules.toml"

KNOWN_TOP_LEVEL = frozenset(
    {
        "rules_version", "source", "version", "origins", "owners", "tiers",
        "origin_check", "text", "header", "public_text", "sdist",
    }
)
REQUIRED_SECTIONS = (
    "version", "origins", "owners", "tiers", "origin_check", "text", "header",
    "public_text", "sdist",
)
REQUIRED_VERSION_KEYS = ("initial", "update_step", "stub_ceiling")
RENDERED_MODES = frozenset({"walled", "reserved"})
ALLOWED_FIELDS = frozenset({"author", "display", "suffix"})


@dataclass(frozen=True)
class TierEntry:
    tier: int
    owner: str
    holder: str
    author: str
    suffix: str


class BrandRules:
    """Checked brand rules. Build with :func:`load_rules`."""

    def __init__(self, data: dict[str, Any], path: str, warnings: tuple[str, ...]) -> None:
        self.path = path
        self.warnings = warnings
        self.rules_version: str = data["rules_version"]
        self.source: str | None = data.get("source")
        version = data["version"]
        self.initial_version: str = version["initial"]
        self.update_step: str = version["update_step"]
        self.stub_ceiling: str = version["stub_ceiling"]
        # update refuses a stub at or above this version (absent: the stub ceiling).
        self.update_refuses_from: str | None = version.get("update_refuses_from")
        self.accepted_origins: tuple[str, ...] = tuple(data["origins"]["accepted"])
        self._owners: dict[str, dict[str, str]] = data["owners"]
        self._tiers: dict[int, dict[str, str]] = {int(k): v for k, v in data["tiers"].items()}
        check = data["origin_check"]
        self.needs_written_assignment_origins = tuple(check["needs_written_assignment"])
        self.strategos_tiers = tuple(check["strategos_tiers"])
        self.strategos_origins = tuple(check["strategos_origins"])
        self.refused_at_tiers = tuple(check["refused_at_tiers"])
        self._text: dict[str, str] = data["text"]
        self._header: dict[str, str] = data["header"]
        self.default_text: str = data["public_text"]["default"]
        self.sdist_forbidden: tuple[str, ...] = tuple(data["sdist"]["forbidden"])
        self.sdist_pending: tuple[str, ...] = tuple(data["sdist"]["pending"])

    @property
    def owner_names(self) -> tuple[str, ...]:
        return tuple(self._owners)

    def tier(self, tier: int) -> TierEntry:
        """The owner values for ``tier``. A tier the table does not hold is refused (exit 3)."""
        entry = self._tiers.get(tier)
        if entry is None:
            raise error(
                "rule_refused",
                reason=(
                    f"The brand rules have no entry for Tier {tier}. "
                    "A stub at this tier needs a brand-rules entry first."
                ),
            )
        owner = self._owners[entry["owner"]]
        return TierEntry(tier, entry["owner"], owner["holder"], owner["author"], entry["suffix"])

    def check_origin_tier(self, origin: str, tier: int) -> None:
        """Refuse a Strategos-origin tool at a ShadowStrike tier (exit 3, no override)."""
        if origin in self.strategos_origins and tier in self.refused_at_tiers:
            raise error(
                "rule_refused",
                reason=(
                    f"A {origin} tool is Strategos by the origin rule, so Tier {tier} "
                    "(ShadowStrike) is not allowed. Use Tier 1 or 2, or have the brand rules "
                    "changed first."
                ),
            )

    def needs_written_assignment(self, origin: str, tier: int) -> bool:
        """True when the written IP-assignment confirmation must be asked."""
        return origin in self.needs_written_assignment_origins and tier in self.strategos_tiers

    def _render(self, table: dict[str, str], tier: int, mode: str, display: str) -> str:
        if mode not in RENDERED_MODES:
            raise ValueError(f"kovac renders only walled and reserved text, not {mode!r}")
        entry = self.tier(tier)
        return table[mode].format(author=entry.author, display=display, suffix=entry.suffix)

    def public_line(self, tier: int, mode: str, display: str) -> str:
        return self._render(self._text, tier, mode, display)

    def header(self, tier: int, mode: str, display: str) -> str:
        return self._render(self._header, tier, mode, display)


def _invalid(path: str, reason: str) -> Exception:
    return error("rules_invalid", path=path, reason=reason)


def _str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _int_list(value: Any) -> bool:
    return isinstance(value, list) and all(type(item) is int for item in value)


def _fields(template: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(template) if name is not None}


def _check(data: dict[str, Any], path: str) -> None:
    rules_version = data.get("rules_version")
    if not isinstance(rules_version, str) or not re.fullmatch(r"\d+", rules_version):
        raise _invalid(path, "rules_version is missing or is not a number in quotes")
    if "source" in data and not isinstance(data["source"], str):
        raise _invalid(path, "source must be text")
    for section in REQUIRED_SECTIONS:
        if not isinstance(data.get(section), dict):
            raise _invalid(path, f"section [{section}] is missing")

    version = data["version"]
    for key in REQUIRED_VERSION_KEYS:
        if not isinstance(version.get(key), str):
            raise _invalid(path, f"[version] {key} is missing")
    initial = parse_version(version["initial"])
    if initial is None or initial >= (1, 0, 0):
        raise _invalid(path, "[version] initial must be X.Y.Z below 1.0.0")
    if "update_refuses_from" in version and parse_version(str(version["update_refuses_from"])) is None:
        raise _invalid(path, "[version] update_refuses_from must be X.Y.Z")

    accepted = data["origins"].get("accepted")
    if not _str_list(accepted) or not accepted:
        raise _invalid(path, "[origins] accepted must be a list of origins")

    owners = data["owners"]
    for name, owner in owners.items():
        if not isinstance(owner, dict) or not all(isinstance(owner.get(k), str) for k in ("holder", "author")):
            raise _invalid(path, f"[owners.{name}] needs holder and author")

    tiers = data["tiers"]
    if not tiers:
        raise _invalid(path, "[tiers] is empty")
    for key, entry in tiers.items():
        if not re.fullmatch(r"[1-9]\d*", key):
            raise _invalid(path, f"[tiers] key {key!r} is not a tier number")
        if not isinstance(entry, dict) or not isinstance(entry.get("suffix"), str):
            raise _invalid(path, f"[tiers] {key} needs owner and suffix")
        if entry.get("owner") not in owners:
            raise _invalid(path, f"[tiers] {key} names owner {entry.get('owner')!r}, which is not in [owners]")

    check = data["origin_check"]
    for key in ("needs_written_assignment", "strategos_origins"):
        if not _str_list(check.get(key)):
            raise _invalid(path, f"[origin_check] {key} must be a list of origins")
        outside = [origin for origin in check[key] if origin not in accepted]
        if outside:
            raise _invalid(path, f"[origin_check] {key} names {', '.join(outside)}, not in [origins] accepted")
    for key in ("strategos_tiers", "refused_at_tiers"):
        if not _int_list(check.get(key)):
            raise _invalid(path, f"[origin_check] {key} must be a list of tier numbers")

    for section in ("text", "header"):
        table = data[section]
        keys = set(table)
        if keys - RENDERED_MODES:
            raise _invalid(path, f"[{section}] has {', '.join(sorted(keys - RENDERED_MODES))}; only walled and reserved are rendered")
        if keys != RENDERED_MODES:
            raise _invalid(path, f"[{section}] needs walled and reserved")
        for mode, template in table.items():
            if not isinstance(template, str):
                raise _invalid(path, f"[{section}] {mode} must be text")
            try:
                names = _fields(template)
            except ValueError as exc:
                raise _invalid(path, f"[{section}] {mode} has a broken {{…}} field ({exc})") from exc
            unknown = names - ALLOWED_FIELDS
            if unknown:
                raise _invalid(path, f"[{section}] {mode} uses unknown field(s) {', '.join(sorted(unknown))}")

    if data["public_text"].get("default") not in RENDERED_MODES:
        raise _invalid(path, "[public_text] default must be walled or reserved")

    sdist = data["sdist"]
    for key in ("forbidden", "pending"):
        if not _str_list(sdist.get(key)):
            raise _invalid(path, f"[sdist] {key} must be a list of names")


def load_rules(path: Path | None = None) -> BrandRules:
    """Load and check the rules file; ``None`` means the bundled file."""
    if path is None:
        resource = files("kovac.rules").joinpath(BUNDLED_NAME)
        shown = str(resource)
        raw = resource.read_bytes()
    else:
        shown = str(path)
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise _invalid(shown, exc.strerror or str(exc)) from exc
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise _invalid(shown, f"not valid TOML ({exc})") from exc
    _check(data, shown)
    warnings = tuple(
        f'{shown} has an unknown key "{key}"; it is ignored.'
        for key in data
        if key not in KNOWN_TOP_LEVEL
    )
    return BrandRules(data, shown, warnings)
