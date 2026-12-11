"""Upload specs as data.

A profile is a TOML file with two tables that share one vocabulary:
`[require]` holds what the platform rejects a file for, `[recommend]` holds
what it merely advises. Every bundled profile cites the page its numbers
came from and the date they were read, because these specs change.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from vidlint.rules import RULES


class ProfileError(ValueError):
    pass


@dataclass(frozen=True)
class Profile:
    name: str
    title: str
    source: str = ""
    verified: str = ""
    notes: str = ""
    require: dict[str, Any] = field(default_factory=dict)
    recommend: dict[str, Any] = field(default_factory=dict)


def parse_profile(text: str, fallback_name: str) -> Profile:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ProfileError(f"{fallback_name}: invalid TOML: {exc}") from exc
    for table in ("require", "recommend"):
        unknown = set(data.get(table, {})) - set(RULES)
        if unknown:
            # A misspelt key would otherwise be a check that silently never runs.
            raise ProfileError(f"{fallback_name}: unknown key(s) in [{table}]: {', '.join(sorted(unknown))}")
    return Profile(
        name=data.get("name", fallback_name),
        title=data.get("title", data.get("name", fallback_name)),
        source=data.get("source", ""),
        verified=str(data.get("verified", "")),
        notes=data.get("notes", ""),
        require=data.get("require", {}),
        recommend=data.get("recommend", {}),
    )


def bundled_names() -> list[str]:
    folder = resources.files("vidlint") / "profiles"
    return sorted(entry.name.removesuffix(".toml") for entry in folder.iterdir() if entry.name.endswith(".toml"))


def load_profile(name_or_path: str) -> Profile:
    """Load a bundled profile by name, or a custom one from a .toml path."""
    if name_or_path.endswith(".toml") or "/" in name_or_path:
        path = Path(name_or_path)
        if not path.is_file():
            raise ProfileError(f"{name_or_path}: no such profile file")
        return parse_profile(path.read_text(encoding="utf-8"), path.stem)
    if name_or_path not in bundled_names():
        raise ProfileError(f"unknown profile '{name_or_path}'; available: {', '.join(bundled_names())}")
    text = (resources.files("vidlint") / "profiles" / f"{name_or_path}.toml").read_text(encoding="utf-8")
    return parse_profile(text, name_or_path)
