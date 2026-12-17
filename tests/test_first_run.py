# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Fixes from a first run by hand: what a first-time user reads on screen."""

from __future__ import annotations

import io

import pytest
from fakes import FakeHttp

from kovac.cli.main import build_parser, main
from kovac.core.new import PENDING_WORDS, pending_words, text_prompt, tier_words
from kovac.core.rules import load_rules
from kovac.core.update import CHANGED_WORDS


@pytest.mark.parametrize("tier", [1, 2, 3, 4])
def test_fx_f3_text_preview_is_the_real_line(tier):
    rules = load_rules(None)
    prompt = text_prompt(rules, tier, "Example Tool")
    for mode in ("walled", "reserved"):
        assert f'"{rules.public_line(tier, mode, "Example Tool")}"' in prompt
    assert rules.tier(tier).suffix in prompt.split("2) reserved")[1]


def test_fx_f4_tier_shows_the_published_name():
    rules = load_rules(None)
    assert tier_words(2, rules.tier(2)) == "Tier 2 (Strategos)"
    assert tier_words(4, rules.tier(4)) == "Tier 4 (ShadowStrike)"


def test_fx_f4_pending_steps_in_plain_words():
    keys = [
        "pypi_name_check", "pypi_name_choice", "sdist_check", "github_repo", "pypi_environment", "push",
        "trusted_publisher", "tag",
    ]
    assert set(PENDING_WORDS) == set(keys)
    shown = pending_words(keys)
    assert shown == ("check the name on PyPI, choose a name PyPI does not show as taken, "
                     "check the sdist, create the GitHub repository, create the pypi environment, push to GitHub, "
                     "add the trusted publisher on PyPI, push the tag")
    assert "_" not in shown


def test_fx_f4_changed_fields_in_plain_words():
    assert CHANGED_WORDS == {"public_text": "public text", "display_name": "display name", "version": "version"}


# --- the command line ----------------------------------------------------------------


def test_fx_f9_verbose_help_names_git_commands_too():
    out = io.StringIO()
    with pytest.raises(SystemExit):
        build_parser(out=out).parse_args(["--help"])
    text = " ".join(out.getvalue().split())
    assert "Also print each git command, and each HTTP method and URL (the token is never shown)." in text


@pytest.mark.parametrize(
    "argv, missing",
    [
        (["-t", "2", "-g", "c"], "Display name is required (missing flag --display and --no-input is set)."),
        (["-d", "Example Tool", "-g", "c"], "Tier is required (missing flag --tier and --no-input is set)."),
        (["-d", "Example Tool", "-t", "2"], "Origin is required (missing flag --origin and --no-input is set)."),
    ],
)
def test_fx_f10_no_input_checks_fields_before_any_network_call(env, argv, missing):
    http = FakeHttp()
    out, err = io.StringIO(), io.StringIO()
    code = main(["new", "exampletool", "--no-input", *argv], env=env, http=http, out=out, err=err)
    assert code == 3
    assert f"kovac: error: {missing}" in err.getvalue()
    assert http.calls == []
