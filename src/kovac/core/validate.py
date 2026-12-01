# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Field validators. Pure functions: no I/O, no network, no printing.

Each validator takes the raw text and returns a ``ValidationResult``. The
caller decides whether to re-ask (wizard) or stop (``--no-input``).
"""

from __future__ import annotations

import keyword
import re
import sys
import unicodedata
from dataclasses import dataclass

from kovac.core.errors import ExitCode, error

# Not built yet. The internal-only marker string is not known. While it is None
# the marker checks (template files and recorded sentences) are not applied.
INTERNAL_MARKER: str | None = None

TEMPLATE_TOKENS = ("PACKAGENAME", "DISPLAYNAME", "REPONAME", "ONELINER", "YEAR")
_TOKEN_RE = re.compile(r"\b(" + "|".join(TEMPLATE_TOKENS) + r")\b")

SLUG_RE = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
REPO_RE = re.compile(r"^(?:[a-z0-9]|[a-z0-9][a-z0-9-]*[a-z0-9])$")
PLAIN_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
STUB_VERSION_RE = re.compile(r"^0\.0\.(0|[1-9]\d*)$")
STUB_CEILING = (0, 1, 0)

# Menu order of the origin choice prompt.
ORIGIN_MENU = ("d", "sa", "m", "c", "infra")
# Menu order of the public-text choice prompt.
TEXT_MENU = ("walled", "reserved")


@dataclass(frozen=True)
class ValidationResult:
    value: str | None
    error: str | None = None
    warning: str | None = None
    exit_code: ExitCode = ExitCode.INVALID_INPUT

    @property
    def ok(self) -> bool:
        return self.error is None


def _bad(message: str, code: ExitCode = ExitCode.INVALID_INPUT) -> ValidationResult:
    return ValidationResult(None, message, exit_code=code)


def require(result: ValidationResult, field: str) -> str:
    """Return the value, or raise the matching error for a failed result."""
    if result.ok:
        assert result.value is not None
        return result.value
    if result.exit_code == ExitCode.STUB_STATE:
        raise error("stub_state", reason=result.error)
    raise error("invalid_field", field=field, error=result.error)


def slug(raw: str) -> ValidationResult:
    """PyPI package name."""
    value = raw.strip()
    if not value:
        return _bad("Package name is required.")
    if not SLUG_RE.match(value):
        return _bad(
            "Use lowercase letters, digits and single hyphens; start with a letter "
            "(e.g. canalis, kovac-tools)."
        )
    if not 2 <= len(value) <= 40:
        return _bad("Package name must be 2–40 characters.")
    import_name = value.replace("-", "_")
    if not import_name.isidentifier() or keyword.iskeyword(import_name):
        return _bad(f'"{import_name}" is a Python keyword and cannot be a package name.')
    warning = None
    if import_name in sys.stdlib_module_names:
        warning = f'⚠ "{import_name}" shadows a Python standard-library module.'
    return ValidationResult(value, warning=warning)


def _display_char_ok(ch: str) -> bool:
    if ch in " -'.":
        return True
    category = unicodedata.category(ch)
    return category[0] in ("L", "M") or category == "Nd"


def display(raw: str) -> ValidationResult:
    """Display name: letters (diacritics allowed), digits, space, - ' ."""
    value = unicodedata.normalize("NFC", raw.strip())
    if not value:
        return _bad("Display name is required.")
    if len(value) > 40:
        return _bad("Display name must be at most 40 characters.")
    if not all(_display_char_ok(ch) for ch in value):
        return _bad(
            "Display name may contain letters (diacritics allowed), digits, spaces, "
            "hyphens, apostrophes and full stops only."
        )
    if _TOKEN_RE.search(value):
        return _bad(
            "Display name cannot contain the words PACKAGENAME, DISPLAYNAME, "
            "REPONAME, ONELINER or YEAR."
        )
    return ValidationResult(value)


def tier(raw: str) -> ValidationResult:
    value = raw.strip()
    if value == "5":
        return _bad("Tier 5 (Community, MIT) does not use this template.")
    if value not in ("1", "2", "3", "4"):
        return _bad("Choose 1–4.")
    return ValidationResult(value)


def origin(raw: str, accepted: tuple[str, ...] | list[str]) -> ValidationResult:
    """Origin by menu number or by name (case-insensitive)."""
    value = raw.strip().lower()
    if value.isdigit() and 1 <= int(value) <= len(ORIGIN_MENU):
        value = ORIGIN_MENU[int(value) - 1]
    if value not in accepted:
        return _bad("Choose 1–5.")
    return ValidationResult(value)


def text_mode(raw: str) -> ValidationResult:
    """Public-text mode for a new stub: walled or reserved."""
    value = raw.strip().lower()
    if value == "oneliner":
        return _bad(
            "kovac never writes a one-liner. Make the stub walled; when the tool is "
            "released, its own release sets the sentence and kovac record-text "
            "records it."
        )
    if value.isdigit() and 1 <= int(value) <= len(TEXT_MENU):
        value = TEXT_MENU[int(value) - 1]
    if value not in TEXT_MENU:
        return _bad("Choose 1–2.")
    return ValidationResult(value)


def repo(raw: str) -> ValidationResult:
    """GitHub repository name."""
    value = raw.strip()
    if not (1 <= len(value) <= 100) or not REPO_RE.match(value):
        return _bad("Use lowercase letters, digits and hyphens; no leading/trailing hyphen.")
    return ValidationResult(value)


def sentence(raw: str, tier_number: int, suffix: str) -> ValidationResult:
    """A released tool's public sentence, exactly as published."""
    value = unicodedata.normalize("NFC", raw).strip()
    if not value:
        return _bad("The sentence is required.")
    if not 3 <= len(value) <= 200:
        return _bad("The sentence must be 3–200 characters.")
    if any(ch in '"\\' or unicodedata.category(ch) == "Cc" for ch in value):
        return _bad("The sentence cannot contain quotes, backslashes or control characters.")
    # Not built yet. The internal-only marker check (and its message) is added
    # once the marker's value is known. Nothing is checked while it is None.
    if not value.endswith(suffix):
        return _bad(f'A Tier {tier_number} sentence ends with "{suffix}". Check the published text.')
    return ValidationResult(value)


def parse_version(value: str) -> tuple[int, int, int] | None:
    """Parse plain ``X.Y.Z`` (digits only) into numbers; None if not that shape."""
    match = PLAIN_VERSION_RE.match(value)
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _stub_state_refusal(slug_value: str, current: str) -> ValidationResult:
    return _bad(
        f"{slug_value} is at {current}. A stub at 0.1.0 or above needs R's ruling; "
        "kovac will not choose its next version.",
        ExitCode.STUB_STATE,
    )


def version(raw: str, current: str, slug_value: str) -> ValidationResult:
    """A new stub version: 0.0.N, numerically greater than ``current``."""
    current_parts = parse_version(current)
    if current_parts is None or current_parts >= STUB_CEILING:
        return _stub_state_refusal(slug_value, current)
    value = raw.strip()
    shape_error = "A stub version is 0.0.N with digits only (no a/b/rc/dev suffixes)."
    parts = parse_version(value)
    if parts is None:
        return _bad(shape_error)
    if parts >= STUB_CEILING:
        return _bad(
            "A stub steps up within 0.0.x. 1.0.0 is the first real release, made by "
            "the tool's own build, not kovac."
        )
    if not STUB_VERSION_RE.match(value):
        return _bad(shape_error)
    if parts <= current_parts:
        return _bad(f"New version must be greater than the current version {current}.")
    return ValidationResult(value)


def next_stub_version(current: str, slug_value: str) -> str:
    """The next 0.0.N after ``current`` (0.0.9 → 0.0.10)."""
    parts = parse_version(current)
    if parts is None or parts >= STUB_CEILING:
        result = _stub_state_refusal(slug_value, current)
        raise error("stub_state", reason=result.error)
    return f"0.0.{parts[2] + 1}"
