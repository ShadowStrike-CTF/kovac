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
    assert config.get("trailer_model") is None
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
    assert config.get("trailer_model") == "Model X"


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


def test_non_text_value_is_exit_14(kovac_env):
    _write_config(kovac_env, "github_org = 5\n")
    with pytest.raises(ConfigError) as info:
        load_config(kovac_env)
    assert info.value.message.endswith('"github_org" must be a text value.')


def test_unknown_setting_name_is_a_programming_error(kovac_env):
    with pytest.raises(KeyError):
        load_config(kovac_env).get("nope")
