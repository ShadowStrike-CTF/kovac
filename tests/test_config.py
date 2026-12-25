# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Settings precedence: flag > environment variable > config file > default."""

from __future__ import annotations

from pathlib import Path

import pytest

from kovac.core.config import load_config
from kovac.core.errors import ConfigError


def _write_config(env: dict[str, str], text: str) -> Path:
    home = Path(env["KOVAC_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    path = home / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_kovac_home_from_env(kovac_env):
    config = load_config(kovac_env)
    assert config.home == Path(kovac_env["KOVAC_HOME"]).resolve()
    assert config.path == config.home / "config.toml"


def test_kovac_home_default(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert load_config({}).home == tmp_path / ".kovac"


def test_no_config_file_gives_defaults(kovac_env):
    config = load_config(kovac_env)
    assert config.get("github_org") == "ShadowStrike-CTF"
    assert config.get("run_mode") == "prepare"
    assert config.get("default_branch") == "main"
    assert config.get("template_dir") is None
    with pytest.raises(KeyError):
        config.get("trailer_model")
    assert config.get_path("handover_dir") == config.home / "handovers"
    assert config.get_path("workspace") == Path.cwd().resolve()
    assert config.warnings == ()


def test_precedence_flag_env_file_default(kovac_env):
    _write_config(kovac_env, 'github_org = "FileOrg"\n')
    assert load_config(kovac_env).get("github_org") == "FileOrg"
    env = {**kovac_env, "KOVAC_GITHUB_ORG": "EnvOrg"}
    assert load_config(env).get("github_org") == "EnvOrg"
    assert load_config(env).get("github_org", flag="FlagOrg") == "FlagOrg"


def test_empty_values_count_as_unset(kovac_env):
    _write_config(kovac_env, 'template_dir = ""\ngithub_org = ""\n')
    env = {**kovac_env, "KOVAC_TEMPLATE_DIR": ""}
    config = load_config(env)
    assert config.get("template_dir") is None
    assert config.get("github_org") == "ShadowStrike-CTF"
    assert config.get("github_org", flag="") == "ShadowStrike-CTF"


def test_every_env_variable(kovac_env, tmp_path):
    env = {
        **kovac_env,
        "KOVAC_TEMPLATE_DIR": str(tmp_path / "t"),
        "KOVAC_WORKSPACE": str(tmp_path / "w"),
        "KOVAC_RULES_FILE": str(tmp_path / "r.toml"),
        "KOVAC_HANDOVER_DIR": str(tmp_path / "h"),
        "KOVAC_TRAILER_MODEL": "Model X",
    }
    config = load_config(env)
    assert config.get_path("template_dir") == (tmp_path / "t").resolve()
    assert config.get_path("workspace") == (tmp_path / "w").resolve()
    assert config.get_path("rules_file") == (tmp_path / "r.toml").resolve()
    assert config.get_path("handover_dir") == (tmp_path / "h").resolve()
    # The trailer's variable belongs to one run. It is not a setting.
    with pytest.raises(KeyError):
        config.get("trailer_model")


def test_path_expansion_uses_the_given_environment(kovac_env, tmp_path):
    env = {**kovac_env, "STUBS": str(tmp_path / "stubs"), "KOVAC_WORKSPACE": "${STUBS}/a"}
    assert load_config(env).get_path("workspace") == (tmp_path / "stubs" / "a").resolve()
    env["KOVAC_WORKSPACE"] = "$STUBS/b"
    assert load_config(env).get_path("workspace") == (tmp_path / "stubs" / "b").resolve()


def test_unknown_key_is_a_warning(kovac_env):
    path = _write_config(kovac_env, 'colour = "blue"\nrun_mode = "full"\n')
    config = load_config(kovac_env)
    assert config.warnings == (f'{path} has an unknown key "colour"; it is ignored.',)
    assert config.get("run_mode") == "full"


def test_unparseable_config_is_exit_14(kovac_env):
    path = _write_config(kovac_env, "github_org = \n")
    with pytest.raises(ConfigError) as info:
        load_config(kovac_env)
    assert info.value.exit_code == 14
    assert info.value.message.startswith(f"Config file {path} is not valid TOML: ")


WINDOWS_PATH_HINT = "On Windows, put folder paths in single quotes, for example stubs_dir = 'D:\\stubs'."


def test_a_windows_path_in_double_quotes_fails_with_the_single_quote_hint(kovac_env):
    # "\U" starts an escape in a double-quoted TOML string, so this line cannot be read.
    path = _write_config(kovac_env, 'stubs_dir = "C:\\Users\\Example\\stubs"\n')
    with pytest.raises(ConfigError) as info:
        load_config(kovac_env)
    assert info.value.exit_code == 14
    assert info.value.message.startswith(f"Config file {path} is not valid TOML: ")
    assert info.value.hint == WINDOWS_PATH_HINT


def test_a_windows_path_in_single_quotes_loads(kovac_env):
    _write_config(kovac_env, "stubs_dir = 'D:\\made-up\\stubs'\n")
    assert load_config(kovac_env).get("stubs_dir") == "D:\\made-up\\stubs"


def test_a_wrong_type_has_no_quoting_hint(kovac_env):
    _write_config(kovac_env, "stubs_dir = 3\n")
    with pytest.raises(ConfigError) as info:
        load_config(kovac_env)
    assert info.value.hint is None


def test_non_text_value_is_exit_14(kovac_env):
    _write_config(kovac_env, "github_org = 5\n")
    with pytest.raises(ConfigError) as info:
        load_config(kovac_env)
    assert info.value.message.endswith('"github_org" must be a text value.')


def test_unknown_setting_name_is_a_programming_error(kovac_env):
    with pytest.raises(KeyError):
        load_config(kovac_env).get("nope")


# --- the inventory settings ---------------------------------------------------------

def test_cf01_stubs_folder_falls_back_to_the_workspace(kovac_env, tmp_path):
    config = load_config(kovac_env)
    assert config.get("stubs_dir") is None
    assert config.stubs_folder() == Path.cwd().resolve()
    env = {**kovac_env, "KOVAC_WORKSPACE": str(tmp_path / "w")}
    assert load_config(env).stubs_folder() == (tmp_path / "w").resolve()
    _write_config(env, f'stubs_dir = "{(tmp_path / "s").as_posix()}"\n')
    assert load_config(env).stubs_folder() == (tmp_path / "s").resolve()
    assert load_config(env).stubs_folder(str(tmp_path / "f")) == (tmp_path / "f").resolve()


def test_cf02_scan_roots_from_config_or_flags(kovac_env, tmp_path):
    assert load_config(kovac_env).scan_root_paths() == []
    a, b = (tmp_path / "roots" / "a").as_posix(), (tmp_path / "roots" / "b").as_posix()
    _write_config(kovac_env, f'scan_roots = ["{a}", "{b}", ""]\n')
    config = load_config(kovac_env)
    assert config.scan_root_paths() == [Path(a).resolve(), Path(b).resolve()]
    assert config.scan_root_paths([str(tmp_path / "c")]) == [(tmp_path / "c").resolve()]
    assert config.warnings == ()


def test_cf03_folder_notes_match_ignoring_case(kovac_env):
    _write_config(kovac_env, '[folder_notes]\nexampletool = "made-up note"\nOtherTool = "another made-up note"\n')
    config = load_config(kovac_env)
    assert config.folder_note("exampletool") == "made-up note"
    assert config.folder_note("ExampleTool") == "made-up note"
    assert config.folder_note("othertool") == "another made-up note"
    assert config.folder_note("thirdtool") is None
    assert config.warnings == ()


@pytest.mark.parametrize(
    "text, reason",
    [
        ('scan_roots = "one folder"\n', '"scan_roots" must be a list of text values'),
        ("scan_roots = [1, 2]\n", '"scan_roots" must be a list of text values'),
        ('folder_notes = "x"\n', '"folder_notes" must be a table of text values'),
        ("[folder_notes]\nexampletool = 3\n", '"folder_notes" must be a table of text values'),
    ],
)
def test_cf04_wrong_types_are_exit_14(kovac_env, text, reason):
    _write_config(kovac_env, text)
    with pytest.raises(ConfigError) as info:
        load_config(kovac_env)
    assert info.value.exit_code == 14
    assert info.value.message.endswith(reason + ".")



def test_hc_a_setting_inside_folder_notes_is_named(kovac_env):
    path = _write_config(kovac_env, '[folder_notes]\nexampletool = "made-up note"\n'
                         'template_dir = "made-up folder"\ntrailer_model = "Example Model 1"\n')
    config = load_config(kovac_env)
    assert config.get("template_dir") is None
    assert config.warnings == (
        f'{path}: "template_dir" is inside the [folder_notes] table, so it is read as a note, not as a '
        "setting. Move that line above the [folder_notes] line.",
    )


@pytest.mark.parametrize("line", ['trailer_model = "Example Model 1"', "trailer_model = 1", 'trailer_model = ""'])
def test_a_trailer_model_line_is_not_used_and_says_so_once(kovac_env, line):
    path = _write_config(kovac_env, f'{line}\ngithub_org = "FileOrg"\n')
    config = load_config(kovac_env)
    assert config.warnings == (
        f"trailer_model in {path} is not used any more. A commit names a model only when KOVAC_TRAILER_MODEL "
        "is set for that run.",
    )
    assert config.get("github_org") == "FileOrg"
