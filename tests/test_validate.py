# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Field validators: slug, display, tier, origin, text, repo, sentence, version."""

from __future__ import annotations

import pytest

from kovac.core import validate as v
from kovac.core.errors import ExitCode, InvalidInputError, StubStateError
from fakes import MADE_UP_MARKER, made_up_markers

MARKERS = made_up_markers()

SHAPE = "Use lowercase letters, digits and single hyphens; start with a letter (e.g. canalis, kovac-tools)."


# --- slug ---------------------------------------------------------------------

@pytest.mark.parametrize("raw", ["canalis", "kovac-tools", "ab", "a1-b2", "  zeta9  ", "x" * 40])
def test_slug_accepts(raw):
    result = v.slug(raw)
    assert result.ok and result.value == raw.strip()


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("", "Package name is required."),
        ("   ", "Package name is required."),
        ("Canalis", SHAPE),
        ("1abc", SHAPE),
        ("a--b", SHAPE),
        ("a-", SHAPE),
        ("a_b", SHAPE),
        ("a.b", SHAPE),
        ("a", "Package name must be 2–40 characters."),
        ("x" * 41, "Package name must be 2–40 characters."),
        ("class", '"class" is a Python keyword and cannot be a package name.'),
        ("import", '"import" is a Python keyword and cannot be a package name.'),
    ],
)
def test_slug_rejects(raw, message):
    result = v.slug(raw)
    assert not result.ok
    assert result.error == message
    assert result.exit_code == ExitCode.INVALID_INPUT


def test_slug_stdlib_shadow_is_a_warning_not_a_rejection():
    result = v.slug("json")
    assert result.ok
    assert result.warning == '⚠ "json" shadows a Python standard-library module.'
    assert v.slug("canalis").warning is None


# --- display ------------------------------------------------------------------

@pytest.mark.parametrize("raw", ["Canalis", "Kovač", "Ünïcödé Tool", "O'Brien-2.0", "Ζήτα", "a"])
def test_display_accepts(raw):
    assert v.display(raw).ok


def test_display_is_nfc_normalised_and_stripped():
    decomposed = "Kovač"  # c + combining caron
    result = v.display(f"  {decomposed}  ")
    assert result.ok and result.value == "Kovač"


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("", "Display name is required."),
        ("x" * 41, "Display name must be at most 40 characters."),
        ("Bad/Name", "Display name may contain letters (diacritics allowed), digits, spaces, hyphens, apostrophes and full stops only."),
        ("Tab\tName", "Display name may contain letters (diacritics allowed), digits, spaces, hyphens, apostrophes and full stops only."),
        ('Quote"', "Display name may contain letters (diacritics allowed), digits, spaces, hyphens, apostrophes and full stops only."),
        ("My YEAR Tool", "Display name cannot contain the words PACKAGENAME, DISPLAYNAME, REPONAME, ONELINER or YEAR."),
        ("DISPLAYNAME", "Display name cannot contain the words PACKAGENAME, DISPLAYNAME, REPONAME, ONELINER or YEAR."),
    ],
)
def test_display_rejects(raw, message):
    result = v.display(raw)
    assert result.error == message


def test_display_token_check_is_whole_word_and_case_sensitive():
    assert v.display("Yearbook").ok
    assert v.display("Year").ok


# --- tier, origin, text mode --------------------------------------------------

def test_tier():
    assert v.tier("3").value == "3"
    assert v.tier("5").error == "Tier 5 (Community) does not use this template."
    assert v.tier("0").error == "Choose 1–4."
    assert v.tier("two").error == "Choose 1–4."


ACCEPTED = ["c", "m", "d", "sa", "infra"]


@pytest.mark.parametrize(("raw", "value"), [("1", "d"), ("2", "sa"), ("3", "m"), ("4", "c"), ("5", "infra"), ("SA", "sa"), (" infra ", "infra")])
def test_origin_by_number_or_name(raw, value):
    assert v.origin(raw, ACCEPTED).value == value


@pytest.mark.parametrize("raw", ["6", "0", "x", ""])
def test_origin_rejects(raw):
    assert v.origin(raw, ACCEPTED).error == "Choose 1–5."


def test_text_mode():
    assert v.text_mode("1").value == "walled"
    assert v.text_mode("2").value == "reserved"
    assert v.text_mode("Reserved").value == "reserved"
    assert v.text_mode("3").error == "Choose 1–2."
    assert v.text_mode("released").error == "Choose 1–2."


def test_br08_text_mode_oneliner_has_its_own_refusal():
    result = v.text_mode("oneliner")
    assert result.error == (
        "kovac never writes a one-liner. Make the stub walled; when the tool is "
        "released, its own release sets the sentence and kovac record-text records it."
    )
    assert result.exit_code == ExitCode.INVALID_INPUT


# --- repo ---------------------------------------------------------------------

@pytest.mark.parametrize("raw", ["a", "7", "canalis", "kovac-tools", "a--b", "x" * 100])
def test_repo_accepts(raw):
    assert v.repo(raw).ok


@pytest.mark.parametrize("raw", ["", "-a", "a-", "A", "a_b", "a.b", "x" * 101])
def test_repo_rejects(raw):
    assert v.repo(raw).error == "Use lowercase letters, digits and hyphens; no leading/trailing hyphen."


# --- sentence -----------------------------------------------------------------

SUFFIX2 = "by Strategos."


def test_br14_sentence_accepts_and_normalises():
    result = v.sentence("  Forensic file hashing and verification. by Strategos.  ", 2, SUFFIX2, markers=MARKERS)
    assert result.value == "Forensic file hashing and verification. by Strategos."


def test_br14_sentence_full_stops_untouched():
    result = v.sentence("Two stops.. by Strategos.", 2, SUFFIX2, markers=MARKERS)
    assert result.value == "Two stops.. by Strategos."


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("", "The sentence is required."),
        ("ab", "The sentence must be 3–200 characters."),
        ("x" * 188 + " by Strategos.", "The sentence must be 3–200 characters."),
        ('Say "hi". by Strategos.', "The sentence cannot contain quotes, backslashes or control characters."),
        ("Back\\slash. by Strategos.", "The sentence cannot contain quotes, backslashes or control characters."),
        ("Line\nbreak. by Strategos.", "The sentence cannot contain quotes, backslashes or control characters."),
        ("Tab\there. by Strategos.", "The sentence cannot contain quotes, backslashes or control characters."),
        ("A tool. by ShadowStrike.", 'A Tier 2 sentence ends with "by Strategos.". Check the published text.'),
        ("A tool. by strategos.", 'A Tier 2 sentence ends with "by Strategos.". Check the published text.'),
    ],
)
def test_br14_sentence_rejects(raw, message):
    assert v.sentence(raw, 2, SUFFIX2, markers=MARKERS).error == message


@pytest.mark.parametrize(
    "raw",
    [
        f"Notes {MADE_UP_MARKER}. by Strategos.",
        f"Notes {MADE_UP_MARKER.upper()}. by Strategos.",
        "Notes " + MADE_UP_MARKER.replace(" ", "   ", 1) + ". by Strategos.",
    ],
)
def test_sentence_with_internal_text_is_refused_without_echo(raw):
    result = v.sentence(raw, 2, SUFFIX2, markers=MARKERS)
    assert result.error == "The sentence contains internal-only text that must not be published."
    assert MADE_UP_MARKER.casefold() not in result.error.casefold()


def test_internal_marker_constant_is_gone():
    assert not hasattr(v, "INTERNAL_MARKER")


# --- version ------------------------------------------------------------------

def test_up02a_numeric_compare():
    assert v.next_stub_version("0.0.9", "demo") == "0.0.10"
    assert v.version("0.0.10", "0.0.9", "demo").ok
    assert v.version("0.0.9", "0.0.10", "demo").error == "New version must be greater than the current version 0.0.10."
    assert v.version("0.0.2", "0.0.1", "demo").ok


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("0.0.2a1", "A stub version is 0.0.N with digits only (no a/b/rc/dev suffixes)."),
        ("v0.0.2", "A stub version is 0.0.N with digits only (no a/b/rc/dev suffixes)."),
        ("0.0", "A stub version is 0.0.N with digits only (no a/b/rc/dev suffixes)."),
        ("0.0.02", "A stub version is 0.0.N with digits only (no a/b/rc/dev suffixes)."),
        ("00.0.2", "A stub version is 0.0.N with digits only (no a/b/rc/dev suffixes)."),
        ("0.1.0", "A stub steps up within 0.0.x. 1.0.0 is the first real release, made by the tool's own build, not kovac."),
        ("1.0.0", "A stub steps up within 0.0.x. 1.0.0 is the first real release, made by the tool's own build, not kovac."),
        ("0.0.1", "New version must be greater than the current version 0.0.1."),
        ("0.0.0", "New version must be greater than the current version 0.0.1."),
    ],
)
def test_version_rejects(raw, message):
    result = v.version(raw, "0.0.1", "demo")
    assert result.error == message
    assert result.exit_code == ExitCode.INVALID_INPUT


@pytest.mark.parametrize("current", ["0.1.0", "0.1.2", "1.0.0", "2.3.4"])
def test_version_refuses_a_stub_already_above_0_0_x(current):
    expected = f"demo is at {current}. A stub at 0.1.0 or above needs a decision by whoever keeps your brand rules first; kovac will not choose its next version."
    result = v.version("0.0.5", current, "demo")
    assert result.error == expected
    assert result.exit_code == ExitCode.STUB_STATE
    with pytest.raises(StubStateError) as info:
        v.next_stub_version(current, "demo")
    assert info.value.message == expected
    assert info.value.exit_code == 16


# --- require ------------------------------------------------------------------

def test_require_raises_invalid_field():
    with pytest.raises(InvalidInputError) as info:
        v.require(v.slug("Bad"), "Package name")
    assert info.value.message == f"Package name: {SHAPE}"
    assert info.value.exit_code == 3


def test_require_raises_stub_state_for_s7():
    with pytest.raises(StubStateError):
        v.require(v.version("0.0.2", "1.0.0", "demo"), "Version")


def test_require_returns_value():
    assert v.require(v.repo("demo"), "Repository name") == "demo"
