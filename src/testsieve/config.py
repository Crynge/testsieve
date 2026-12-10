"""Settings from ``[tool.testsieve]`` in pyproject.toml."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path

DEFAULT_RUN_ALL = [
    "conftest.py",
    "**/conftest.py",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "pytest.ini",
    "tox.ini",
    "requirements*.txt",
    "**/requirements*.txt",
    "uv.lock",
    "poetry.lock",
    "Pipfile.lock",
    ".github/workflows/*",
]
DEFAULT_IGNORE = ["*.md", "**/*.md", "*.rst", "docs/**", "LICENSE*", ".gitignore", ".github/ISSUE_TEMPLATE/**", "*.png", "*.svg"]


def matches(path: str, patterns: list[str]) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch(path, p) or ("/" not in p and fnmatch(name, p)) for p in patterns)


@dataclass
class Config:
    dir: str = ".testsieve"
    run_all_on: list[str] = field(default_factory=lambda: list(DEFAULT_RUN_ALL))
    ignore: list[str] = field(default_factory=lambda: list(DEFAULT_IGNORE))
    #: What to do with a changed file that no recorded test touches and no pattern covers.
    #: "all" runs everything (safe), "skip" treats it as untested (fast).
    unknown: str = "all"
    #: Tests to run on every selection, as node id prefixes.
    always_run: list[str] = field(default_factory=list)
    min_runs: int = 3

    @property
    def map_path(self) -> str:
        return f"{self.dir}/map.json"

    @property
    def history_path(self) -> str:
        return f"{self.dir}/history.jsonl"

    @property
    def quarantine_path(self) -> str:
        return f"{self.dir}/quarantine.txt"


def load_config(root: str | Path = ".") -> Config:
    path = Path(root) / "pyproject.toml"
    cfg = Config()
    if not path.exists():
        return cfg
    data = tomllib.loads(path.read_text(encoding="utf-8")).get("tool", {}).get("testsieve", {})
    if "dir" in data:
        cfg.dir = str(data["dir"])
    if "run_all_on" in data:
        cfg.run_all_on = list(data["run_all_on"])
    cfg.run_all_on += list(data.get("extra_run_all_on", []))
    if "ignore" in data:
        cfg.ignore = list(data["ignore"])
    cfg.ignore += list(data.get("extra_ignore", []))
    if data.get("unknown") in {"all", "skip"}:
        cfg.unknown = data["unknown"]
    cfg.always_run = list(data.get("always_run", []))
    cfg.min_runs = int(data.get("min_runs", cfg.min_runs))
    return cfg
