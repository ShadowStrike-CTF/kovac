# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Brand rules file and loader."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from kovac.core.errors import InvalidInputError, TemplateError
from kovac.core.rules import load_rules

BUNDLED = Path(__file__).resolve().parent.parent / "src" / "kovac" / "rules" / "brand_rules.toml"

# The ruled values, at rules_version 6. Only "source" differs from the ruling's
# text (comments stripped and a neutral source, as directed).
EXPECTED = {
    "rules_version": "6",
    "source": "kovac brand rules",
    "version": {"initial": "0.0.1", "update_step": "patch", "stub_ceiling": "0.0", "update_refuses_from": "0.1.0"},
    "origins": {"accepted": ["c", "m", "d", "sa", "infra"]},
    "owners": {
        "strategos": {"holder": "Strategos Pty Ltd", "author": "Strategos"},
        "shadowstrike": {"holder": "ShadowStrike", "author": "ShadowStrike"},
    },
    "tiers": {
        "1": {"owner": "strategos", "suffix": "Part of the Strategos Suite."},
        "2": {"owner": "strategos", "suffix": "by Strategos."},
        "3": {"owner": "shadowstrike", "suffix": "by ShadowStrike."},
        "4": {"owner": "shadowstrike", "suffix": "by ShadowStrike."},
    },
    "origin_check": {
        "needs_written_assignment": ["c", "m"],
        "strategos_tiers": [1, 2],
        "strategos_origins": ["d", "sa", "infra"],
        "refused_at_tiers": [3, 4],
    },
    "text": {"walled": "{author} tool. Coming soon.", "reserved": "Reserved name — {display}. {suffix}"},
    "header": {"walled": "{author} tool. Coming soon.", "reserved": "Reserved name."},
    "public_text": {"default": "walled"},
    "sdist": {
        "forbidden": ["TEMPLATE_GUIDE.md", "CLAUDE.md", "CLAUDE.local.md"],
        "pending": [".gitattributes", ".github/"],
    },
}


def _bundled_text() -> str:
    return BUNDLED.read_text(encoding="utf-8")


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "rules.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _expect_invalid(tmp_path: Path, text: str, reason_part: str) -> None:
    path = _write(tmp_path, text)
    with pytest.raises(TemplateError) as info:
        load_rules(path)
    assert info.value.exit_code == 10
    assert info.value.key == "rules_invalid"
    assert info.value.message.startswith(f"Brand rules file {path} is invalid: ")
    assert reason_part in info.value.message


def test_bundled_values_are_exactly_the_ruled_values():
    assert tomllib.loads(_bundled_text()) == EXPECTED


def test_bundled_file_has_no_comments_but_the_header():
    comments = [line for line in _bundled_text().split("\n") if line.lstrip().startswith("#")]
    assert comments == ["# © 2026 Strategos Pty Ltd. All rights reserved.", "# Aut Viam Inveniam Aut Faciam"]
    assert "#" not in _bundled_text().split("\n", 3)[3]


def test_bundled_loads_cleanly():
    rules = load_rules()
    assert rules.rules_version == "6"
    assert rules.warnings == ()
    assert rules.initial_version == "0.0.1"
    assert rules.accepted_origins == ("c", "m", "d", "sa", "infra")
    assert rules.owner_names == ("strategos", "shadowstrike")
    assert rules.sdist_forbidden == ("TEMPLATE_GUIDE.md", "CLAUDE.md", "CLAUDE.local.md")
    assert rules.default_text == "walled"


@pytest.mark.parametrize(
    ("tier", "owner", "holder", "author", "suffix"),
    [
        (1, "strategos", "Strategos Pty Ltd", "Strategos", "Part of the Strategos Suite."),
        (2, "strategos", "Strategos Pty Ltd", "Strategos", "by Strategos."),
        (3, "shadowstrike", "ShadowStrike", "ShadowStrike", "by ShadowStrike."),
        (4, "shadowstrike", "ShadowStrike", "ShadowStrike", "by ShadowStrike."),
    ],
)
def test_owner_follows_tier(tier, owner, holder, author, suffix):
    entry = load_rules().tier(tier)
    assert (entry.owner, entry.holder, entry.author, entry.suffix) == (owner, holder, author, suffix)


@pytest.mark.parametrize(
    ("tier", "mode", "line", "header"),
    [
        (1, "walled", "Strategos tool. Coming soon.", "Strategos tool. Coming soon."),
        (1, "reserved", "Reserved name — Demo. Part of the Strategos Suite.", "Reserved name."),
        (2, "walled", "Strategos tool. Coming soon.", "Strategos tool. Coming soon."),
        (2, "reserved", "Reserved name — Demo. by Strategos.", "Reserved name."),
        (3, "walled", "ShadowStrike tool. Coming soon.", "ShadowStrike tool. Coming soon."),
        (4, "reserved", "Reserved name — Demo. by ShadowStrike.", "Reserved name."),
    ],
)
def test_br01_public_line_and_header(tier, mode, line, header):
    rules = load_rules()
    assert rules.public_line(tier, mode, "Demo") == line
    assert rules.header(tier, mode, "Demo") == header


def test_released_text_is_never_rendered():
    with pytest.raises(ValueError):
        load_rules().public_line(2, "released", "Demo")


@pytest.mark.parametrize("tier", [0, 5, 6])
def test_br02_tier_without_entry_is_refused(tier):
    with pytest.raises(InvalidInputError) as info:
        load_rules().tier(tier)
    assert info.value.exit_code == 3
    assert info.value.message == f"The brand rules have no entry for Tier {tier}. A stub at this tier needs a brand-rules entry first."


@pytest.mark.parametrize(
    ("origin", "tier", "expected"),
    [("c", 1, True), ("m", 2, True), ("c", 3, False), ("m", 4, False), ("d", 1, False), ("infra", 2, False)],
)
def test_br02_written_assignment_rule(origin, tier, expected):
    assert load_rules().needs_written_assignment(origin, tier) is expected


@pytest.mark.parametrize("origin", ["d", "sa", "infra"])
@pytest.mark.parametrize("tier", [3, 4])
def test_br07_strategos_origin_at_shadowstrike_tier_is_refused(origin, tier):
    with pytest.raises(InvalidInputError) as info:
        load_rules().check_origin_tier(origin, tier)
    assert info.value.exit_code == 3
    assert info.value.message == (
        f"A {origin} tool is Strategos by the origin rule, so Tier {tier} (ShadowStrike) "
        "is not allowed. Use Tier 1 or 2, or have the brand rules changed first."
    )


@pytest.mark.parametrize(("origin", "tier"), [("d", 1), ("sa", 2), ("infra", 1), ("c", 3), ("m", 4), ("c", 1)])
def test_br07_allowed_combinations(origin, tier):
    load_rules().check_origin_tier(origin, tier)


def test_custom_rules_file_is_used(tmp_path):
    text = _bundled_text().replace('rules_version = "6"', 'rules_version = "7"')
    assert load_rules(_write(tmp_path, text)).rules_version == "7"


def test_unknown_top_level_key_is_a_warning(tmp_path):
    path = _write(tmp_path, _bundled_text().replace('source = "kovac brand rules"', 'source = "x"\nextra = 1'))
    assert load_rules(path).warnings == (f'{path} has an unknown key "extra"; it is ignored.',)


# --- BR-04: malformed or unknown-version files stop with exit 10 -----------------

@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ('rules_version = "6"\n', "", "rules_version is missing"),
        ('rules_version = "6"', "rules_version = 6", "rules_version is missing or is not a number"),
        ('rules_version = "6"', 'rules_version = "six"', "rules_version is missing or is not a number"),
        ("[origins]\naccepted", "[originz]\naccepted", "section [origins] is missing"),
        ('initial = "0.0.1"\n', "", "[version] initial is missing"),
        ('update_step = "patch"\n', "", "[version] update_step is missing"),
        ('stub_ceiling = "0.0"\n', "", "[version] stub_ceiling is missing"),
        ('[sdist]\nforbidden = ["TEMPLATE_GUIDE.md", "CLAUDE.md", "CLAUDE.local.md"]\npending = [".gitattributes", ".github/"]\n', "", "section [sdist] is missing"),
        ('[public_text]\ndefault = "walled"\n', '[public_text]\ndefault = "oneliner"\n', "[public_text] default must be walled or reserved"),
        ('3 = { owner = "shadowstrike"', '3 = { owner = "nobody"', "names owner 'nobody', which is not in [owners]"),
        ('reserved = "Reserved name."', 'reserved = "Reserved {name}."', "uses unknown field(s) name"),
        ('reserved = "Reserved name."', 'reserved = "Reserved {name."', "broken {…} field"),
        ('holder = "ShadowStrike"\n', "", "[owners.shadowstrike] needs holder and author"),
        ("strategos_tiers = [1, 2]", 'strategos_tiers = ["1", "2"]', "strategos_tiers must be a list of tier numbers"),
    ],
)
def test_br04_malformed_rules_exit_10(tmp_path, old, new, reason):
    text = _bundled_text()
    assert old in text
    _expect_invalid(tmp_path, text.replace(old, new, 1), reason)


def test_br04_not_toml_exit_10(tmp_path):
    _expect_invalid(tmp_path, "rules_version = \n", "not valid TOML")


def test_br04_missing_file_exit_10(tmp_path):
    with pytest.raises(TemplateError) as info:
        load_rules(tmp_path / "absent.toml")
    assert info.value.exit_code == 10


@pytest.mark.parametrize("initial", ["1.0.0", "2.0.0", "0.0.1rc1", "0.1", "v0.0.1"])
def test_br06_initial_version_must_be_below_1_0_0(tmp_path, initial):
    text = _bundled_text().replace('initial = "0.0.1"', f'initial = "{initial}"')
    _expect_invalid(tmp_path, text, "[version] initial must be X.Y.Z below 1.0.0")


def test_br08_oneliner_text_key_exit_10(tmp_path):
    text = _bundled_text().replace('[text]\n', '[text]\noneliner = "{author} x."\n')
    _expect_invalid(tmp_path, text, "[text] has oneliner; only walled and reserved are rendered")


def test_br08_oneliner_header_key_exit_10(tmp_path):
    text = _bundled_text().replace('[header]\n', '[header]\noneliner = "x."\n')
    _expect_invalid(tmp_path, text, "[header] has oneliner")


@pytest.mark.parametrize("key", ["needs_written_assignment", "strategos_origins"])
def test_br11_origin_check_outside_accepted_exit_10(tmp_path, key):
    text = _bundled_text()
    old = 'needs_written_assignment = ["c", "m"]' if key == "needs_written_assignment" else 'strategos_origins = ["d", "sa", "infra"]'
    new = old.replace("]", ', "zz"]')
    _expect_invalid(tmp_path, text.replace(old, new), f"[origin_check] {key} names zz, not in [origins] accepted")


def test_br11_accepted_list_comes_from_the_file(tmp_path):
    text = _bundled_text().replace('accepted = ["c", "m", "d", "sa", "infra"]', 'accepted = ["c", "m", "d", "sa", "infra", "x"]')
    assert load_rules(_write(tmp_path, text)).accepted_origins[-1] == "x"
