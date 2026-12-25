# © 2026 Strategos Pty Ltd. All rights reserved.
# Aut Viam Inveniam Aut Faciam
"""Settings resolution: command-line flag > environment variable > config file > default.

The config file is ``{KOVAC_HOME}/config.toml`` and is optional. ``KOVAC_HOME``
defaults to ``~/.kovac``. An empty string at any level counts as "not set".

Besides the text settings, the file may hold ``scan_roots`` (a list of folders
whose sub-folders are development repos) and a ``[folder_notes]`` table that
maps a folder name to a short note. Both are read by ``inventory`` only and
live only in the person's own config file.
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

#: Added to the error when the config file cannot be read as TOML.
WINDOWS_PATH_HINT = "On Windows, put folder paths in single quotes, for example stubs_dir = 'D:\\stubs'."

#: Config keys and the environment variable that overrides each (None = no variable).
KEYS: dict[str, str | None] = {
    "github_org": "KOVAC_GITHUB_ORG",
    "workspace": "KOVAC_WORKSPACE",
    "handover_dir": "KOVAC_HANDOVER_DIR",
    "run_mode": None,
    "template_dir": "KOVAC_TEMPLATE_DIR",
    "rules_file": "KOVAC_RULES_FILE",
    "default_branch": None,
    "handover_shell": None,
    "stubs_dir": None,
}

PATH_KEYS = frozenset({"workspace", "handover_dir", "template_dir", "rules_file", "stubs_dir"})

#: A key from earlier versions. It is not a setting any more: a line in a file would name
#: a model on commits no model made. The variable, set for one run, says it instead.
OLD_TRAILER_KEY = "trailer_model"
TRAILER_VARIABLE = "KOVAC_TRAILER_MODEL"

#: Config keys that are not a single text value.
SCAN_ROOTS = "scan_roots"
FOLDER_NOTES = "folder_notes"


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
    scan_roots: tuple[str, ...] = field(default=())
    folder_notes: Mapping[str, str] = field(default_factory=dict)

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

    def stubs_folder(self, flag: str | None = None) -> Path:
        """The folder holding one folder per stub: flag, config ``stubs_dir``, then
        the workspace setting (its variable, config, or the current folder)."""
        return self.get_path("stubs_dir", flag) or self.get_path("workspace")

    def stubs_folder_source(self, flag: str | None = None, flag_name: str = "--stubs-dir") -> str:
        """Where ``stubs_folder`` came from, in words for the screen (same order)."""
        if flag:
            return f"from {flag_name}"
        if self.file_values.get("stubs_dir"):
            return f"from stubs_dir in {self.path}"
        workspace_var = KEYS["workspace"]
        if workspace_var and self.env.get(workspace_var):
            return f"from the {workspace_var} variable"
        if self.file_values.get("workspace"):
            return f"from workspace in {self.path}"
        return "the current folder: no stubs_dir or workspace is set"

    def stubs_folder_set(self, flag: str | None = None) -> bool:
        """Whether the stubs folder was chosen: the flag, config ``stubs_dir``, or a
        workspace set by its variable or the config file. False when only the
        current-folder default is left."""
        workspace_var = KEYS["workspace"]
        return bool(
            flag
            or self.file_values.get("stubs_dir")
            or (workspace_var and self.env.get(workspace_var))
            or self.file_values.get("workspace")
        )

    def scan_root_paths(self, flags: list[str] | None = None) -> list[Path]:
        """The folders to compare with: the flags if any were given, else the config list."""
        raw = [value for value in (flags or []) if value] or [value for value in self.scan_roots if value]
        return [_expand(value, self.env) for value in raw]

    def folder_note(self, name: str) -> str | None:
        """The note for a folder name: an exact match first, then one ignoring case."""
        if name in self.folder_notes:
            return self.folder_notes[name]
        folded = name.casefold()
        return next((note for key, note in self.folder_notes.items() if key.casefold() == folded), None)


def load_config(env: Mapping[str, str] | None = None) -> Config:
    """Read the optional config file. Unparseable → exit 14; unknown keys → warning."""
    env = dict(os.environ) if env is None else dict(env)
    home = kovac_home(env)
    path = home / "config.toml"
    values: dict[str, str] = {}
    warnings: list[str] = []
    scan_roots: tuple[str, ...] = ()
    notes: dict[str, str] = {}
    if path.is_file():
        try:
            with path.open("rb") as handle:
                data = tomllib.load(handle)
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            failure = error("config_parse", path=path, reason=exc)
            # A Windows path in double quotes is the usual cause: "\U" starts an escape there.
            failure.hint = WINDOWS_PATH_HINT
            raise failure from exc
        except OSError as exc:
            raise error("config_parse", path=path, reason=exc.strerror or exc) from exc
        for key, value in data.items():
            if key == SCAN_ROOTS:
                if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                    raise error("config_parse", path=path, reason=f'"{key}" must be a list of text values')
                scan_roots = tuple(value)
                continue
            if key == FOLDER_NOTES:
                if not isinstance(value, dict) or not all(isinstance(note, str) for note in value.values()):
                    raise error("config_parse", path=path, reason=f'"{key}" must be a table of text values')
                notes = dict(value)
                for name in notes:
                    if name in KEYS or name in (SCAN_ROOTS, FOLDER_NOTES):
                        warnings.append(
                            f'{path}: "{name}" is inside the [folder_notes] table, so it is read as a note, '
                            "not as a setting. Move that line above the [folder_notes] line."
                        )
                continue
            if key == OLD_TRAILER_KEY:
                warnings.append(
                    f"{OLD_TRAILER_KEY} in {path} is not used any more. A commit names a model only when "
                    f"{TRAILER_VARIABLE} is set for that run."
                )
                continue
            if key not in KEYS:
                warnings.append(f'{path} has an unknown key "{key}"; it is ignored.')
                continue
            if not isinstance(value, str):
                raise error("config_parse", path=path, reason=f'"{key}" must be a text value')
            values[key] = value
    return Config(
        home=home, file_values=values, env=env, warnings=tuple(warnings),
        scan_roots=scan_roots, folder_notes=notes,
    )
