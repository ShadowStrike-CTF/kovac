# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Settings resolution: command-line flag > environment variable > config file > default.

The config file is ``{KOVAC_HOME}/config.toml`` and is optional. ``KOVAC_HOME``
defaults to ``~/.kovac``. An empty string at any level counts as "not set".
"""

from __future__ import annotations

import os
import re
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from kovac.core.errors import error

DEFAULT_ORG = "ShadowStrike-CTF"

#: Config keys and the environment variable that overrides each (None = no variable).
KEYS: dict[str, str | None] = {
    "github_org": "KOVAC_GITHUB_ORG",
    "workspace": "KOVAC_WORKSPACE",
    "handover_dir": "KOVAC_HANDOVER_DIR",
    "run_mode": None,
    "template_dir": "KOVAC_TEMPLATE_DIR",
    "trailer_model": "KOVAC_TRAILER_MODEL",
    "rules_file": "KOVAC_RULES_FILE",
    "default_branch": None,
    "handover_shell": None,
}

PATH_KEYS = frozenset({"workspace", "handover_dir", "template_dir", "rules_file"})


def kovac_home(env: Mapping[str, str] | None = None) -> Path:
    """The kovac state folder (registry, runs, config)."""
    env = os.environ if env is None else env
    raw = env.get("KOVAC_HOME", "")
    if raw:
        return _expand(raw, env)
    return Path.home() / ".kovac"


_VAR_RE = re.compile(r"\$\{(\w+)\}|\$(\w+)")
_WIN_VAR_RE = re.compile(r"%(\w+)%")


def _expand(raw: str, env: Mapping[str, str]) -> Path:
    """Expand ``$NAME``, ``${NAME}`` (and ``%NAME%`` on Windows) from ``env``, then ``~``."""

    def lookup(match: re.Match[str]) -> str:
        name = next(group for group in match.groups() if group)
        return env.get(name, match.group(0))

    expanded = _VAR_RE.sub(lookup, raw)
    if sys.platform == "win32":
        expanded = _WIN_VAR_RE.sub(lookup, expanded)
    return Path(expanded).expanduser().resolve()


@dataclass(frozen=True)
class Config:
    home: Path
    file_values: Mapping[str, str]
    env: Mapping[str, str]
    warnings: tuple[str, ...] = field(default=())

    @property
    def path(self) -> Path:
        return self.home / "config.toml"

    def _defaults(self, key: str) -> str | None:
        if key == "github_org":
            return DEFAULT_ORG
        if key == "run_mode":
            return "prepare"
        if key == "default_branch":
            return "main"
        if key == "handover_dir":
            return str(self.home / "handovers")
        if key == "workspace":
            return str(Path.cwd())
        if key == "handover_shell":
            return "powershell" if sys.platform == "win32" else "bash"
        return None

    def get(self, key: str, flag: str | None = None) -> str | None:
        """Resolve ``key``: flag, then environment, then config file, then default."""
        if key not in KEYS:
            raise KeyError(key)
        if flag:
            return flag
        env_name = KEYS[key]
        if env_name and self.env.get(env_name):
            return self.env[env_name]
        if self.file_values.get(key):
            return self.file_values[key]
        return self._defaults(key)

    def get_path(self, key: str, flag: str | None = None) -> Path | None:
        """Resolve a path setting, expanding ``~`` and variables, made absolute."""
        if key not in PATH_KEYS:
            raise KeyError(key)
        value = self.get(key, flag)
        return None if value is None else _expand(value, self.env)


def load_config(env: Mapping[str, str] | None = None) -> Config:
    """Read the optional config file. Unparseable → exit 14; unknown keys → warning."""
    env = dict(os.environ) if env is None else dict(env)
    home = kovac_home(env)
    path = home / "config.toml"
    values: dict[str, str] = {}
    warnings: list[str] = []
    if path.is_file():
        try:
            with path.open("rb") as handle:
                data = tomllib.load(handle)
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            raise error("config_parse", path=path, reason=exc) from exc
        except OSError as exc:
            raise error("config_parse", path=path, reason=exc.strerror or exc) from exc
        for key, value in data.items():
            if key not in KEYS:
                warnings.append(f'{path} has an unknown key "{key}"; it is ignored.')
                continue
            if not isinstance(value, str):
                raise error("config_parse", path=path, reason=f'"{key}" must be a text value')
            values[key] = value
    return Config(home=home, file_values=values, env=env, warnings=tuple(warnings))
