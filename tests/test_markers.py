# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""The internal-only text check: the local list, its matching rule and its refusals."""

from __future__ import annotations

from pathlib import Path

import pytest
from fakes import MADE_UP_MARKER

from kovac.core.errors import ConfigError
from kovac.core.markers import MarkerList, load_markers, markers_path, normalise


def _write(home: Path, text: str) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    path = markers_path(home)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def test_list_lives_in_kovac_home(tmp_path):
    assert markers_path(tmp_path) == tmp_path / "internal_markers.txt"


@pytest.mark.parametrize("text", [None, "", "\n\n", "# only a comment\n   \n"])
def test_mk_missing_or_empty_list_exit_14(tmp_path, text):
    home = tmp_path / "home"
    if text is not None:
        _write(home, text)
    with pytest.raises(ConfigError) as info:
        load_markers(home)
    assert info.value.exit_code == 14
    assert info.value.key == "markers_missing"
    assert info.value.message == (
        f"The internal-marker list {markers_path(home)} is missing or empty, so kovac "
        "cannot check what it would publish."
    )
    assert info.value.hint == "Create it outside any repository, one string per line, then re-run."


def test_mk_comments_blank_lines_and_outer_spaces_are_ignored(tmp_path):
    _write(tmp_path, f"# a comment\n\n   {MADE_UP_MARKER}   \r\n")
    markers = load_markers(tmp_path)
    assert len(markers) == 1
    assert markers.hit(f"before {MADE_UP_MARKER} after")
    assert not markers.hit("a comment")


@pytest.mark.parametrize(
    "text",
    [
        MADE_UP_MARKER,
        MADE_UP_MARKER.upper(),
        MADE_UP_MARKER.lower(),
        MADE_UP_MARKER.replace(" ", "\n", 1),
        MADE_UP_MARKER.replace(" ", " \r\n  ", 2),
        MADE_UP_MARKER.replace(" ", "\t"),
        f"prefix-{MADE_UP_MARKER}-suffix",
    ],
)
def test_mk_case_and_whitespace_variants_are_found(text):
    assert MarkerList((MADE_UP_MARKER,)).hit(text)


def test_mk_list_strings_are_normalised_too():
    markers = MarkerList((MADE_UP_MARKER.upper().replace(" ", "   "),))
    assert markers.hit(MADE_UP_MARKER.lower())


def test_mk_nfc_forms_match():
    decomposed = "Exámple Phrase"
    composed = "Exámple Phrase"
    assert MarkerList((decomposed,)).hit(f"x {composed} y")
    assert MarkerList((composed,)).hit(f"x {decomposed} y")


def test_mk_no_false_hit_on_ordinary_text():
    assert not MarkerList((MADE_UP_MARKER,)).hit("Strategos tool. Coming soon.")


def test_normalise():
    assert normalise("  A B\n\tC  ") == " a b c "


def test_first_hit_line_names_the_start_line():
    markers = MarkerList((MADE_UP_MARKER,))
    assert markers.first_hit_line("one\ntwo") is None
    assert markers.first_hit_line(f"one\ntwo {MADE_UP_MARKER}\nthree") == 2
    split = MADE_UP_MARKER.split(" ")
    text = f"one\ntwo {split[0]} {split[1]}\n{split[2]} {split[3]} end\nfour"
    assert markers.first_hit_line(text) == 2


def test_the_list_is_never_shown():
    markers = MarkerList((MADE_UP_MARKER,))
    assert MADE_UP_MARKER.casefold() not in repr(markers).casefold()
    assert MADE_UP_MARKER.casefold() not in str(markers).casefold()
