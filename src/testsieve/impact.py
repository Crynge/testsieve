"""The impact map: which project files each test runs, and selecting tests for a change."""

from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from .config import Config, matches

SCHEMA = 1
TEST_FILE = re.compile(r"(^|/)(test_[^/]*|[^/]*_test)\.py$")


@dataclass
class TestEntry:
    __test__ = False  # not a pytest test class

    file: str
    deps: set[str] = field(default_factory=set)
    duration: float = 0.0


@dataclass
class Selection:
    run_all: bool
    reason: str
    changed: list[str]
    tests: list[str] = field(default_factory=list)
    #: Test files to run whole, because they changed or are new (their new tests are not in the map yet).
    test_files: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    untested: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    because: dict[str, list[str]] = field(default_factory=dict)
    total_tests: int = 0
    seconds_selected: float = 0.0
    seconds_total: float = 0.0

    @property
    def seconds_saved(self) -> float:
        return 0.0 if self.run_all else max(0.0, self.seconds_total - self.seconds_selected)

    def pytest_args(self) -> list[str]:
        if self.run_all:
            return []
        return sorted(set(self.test_files) | {t for t in self.tests if t.split("::", 1)[0] not in set(self.test_files)})

    def to_dict(self) -> dict:
        return {
            "run_all": self.run_all,
            "reason": self.reason,
            "changed": self.changed,
            "tests": self.tests,
            "test_files": self.test_files,
            "ignored": self.ignored,
            "untested": self.untested,
            "unknown": self.unknown,
            "because": self.because,
            "total_tests": self.total_tests,
            "selected": len(self.tests),
            "seconds_saved": round(self.seconds_saved, 2),
            "pytest_args": self.pytest_args(),
        }


class ImpactMap:
    def __init__(self) -> None:
        self.tests: dict[str, TestEntry] = {}
        self.commit: str | None = None
        self.created: str | None = None
        self._index: dict[str, set[str]] | None = None

    # -- building ----------------------------------------------------------------------------------------------
    def record(self, nodeid: str, file: str, deps: set[str], duration: float = 0.0) -> None:
        entry = self.tests.get(nodeid)
        if entry is None:
            self.tests[nodeid] = TestEntry(file=file, deps=set(deps) | {file}, duration=duration)
        else:
            entry.file = file
            entry.deps = set(deps) | {file}
            entry.duration = duration
        self._index = None

    def merge(self, other: ImpactMap) -> None:
        for nodeid, entry in other.tests.items():
            self.record(nodeid, entry.file, entry.deps, entry.duration)
        self.commit = other.commit or self.commit

    def prune(self, keep: set[str]) -> int:
        gone = [n for n in self.tests if n not in keep]
        for n in gone:
            del self.tests[n]
        self._index = None
        return len(gone)

    # -- queries -----------------------------------------------------------------------------------------------
    @property
    def index(self) -> dict[str, set[str]]:
        if self._index is None:
            idx: dict[str, set[str]] = defaultdict(set)
            for nodeid, e in self.tests.items():
                for d in e.deps:
                    idx[d].add(nodeid)
            self._index = dict(idx)
        return self._index

    @property
    def files(self) -> list[str]:
        return sorted(self.index)

    @property
    def test_files(self) -> set[str]:
        return {e.file for e in self.tests.values()}

    def covering(self, path: str) -> list[str]:
        return sorted(self.index.get(path, ()))

    def select(self, changed: list[str], config: Config | None = None) -> Selection:
        cfg = config or Config()
        total_seconds = sum(e.duration for e in self.tests.values())
        sel = Selection(run_all=False, reason="", changed=list(changed), total_tests=len(self.tests), seconds_total=total_seconds)
        if not self.tests:
            sel.run_all, sel.reason = True, "no impact map yet"
            return sel
        chosen: set[str] = set()
        test_files = self.test_files
        for f in changed:
            if matches(f, cfg.ignore):
                sel.ignored.append(f)
                continue
            if matches(f, cfg.run_all_on):
                sel.run_all, sel.reason = True, f"{f} affects every test"
                break
            covering = self.index.get(f)
            if f in test_files or TEST_FILE.search(f):
                sel.test_files.append(f)
                chosen.update(n for n, e in self.tests.items() if e.file == f)
                if covering:
                    chosen.update(covering)
                sel.because[f] = sorted(n for n in chosen if self.tests[n].file == f or f in self.tests[n].deps)
            elif covering:
                chosen.update(covering)
                sel.because[f] = sorted(covering)
            elif f.endswith(".py"):
                sel.untested.append(f)
            else:
                sel.unknown.append(f)
                if cfg.unknown == "all":
                    sel.run_all, sel.reason = True, f"{f} is not tracked by any test (set unknown = \"skip\" to ignore files like it)"
                    break
        if cfg.always_run:
            chosen.update(n for n in self.tests if any(n.startswith(p) for p in cfg.always_run))
        if sel.run_all:
            sel.tests = sorted(self.tests)
            sel.seconds_selected = total_seconds
            return sel
        sel.tests = sorted(chosen)
        sel.seconds_selected = sum(self.tests[n].duration for n in chosen)
        if not chosen and not sel.test_files:
            sel.reason = "no test touches the changed files" if changed else "nothing changed"
        else:
            sel.reason = f"{len(sel.tests)} of {len(self.tests)} tests touch the changed files"
        return sel

    # -- storage -----------------------------------------------------------------------------------------------
    def to_dict(self) -> dict:
        files = self.files
        pos = {f: i for i, f in enumerate(files)}
        return {
            "schema": SCHEMA,
            "commit": self.commit,
            "created": self.created or datetime.now(UTC).isoformat(timespec="seconds"),
            "files": files,
            "tests": {
                n: {"file": e.file, "deps": sorted(pos[d] for d in e.deps), "duration": round(e.duration, 4)}
                for n, e in sorted(self.tests.items())
            },
        }

    @classmethod
    def from_dict(cls, data: dict) -> ImpactMap:
        if data.get("schema") != SCHEMA:
            raise ValueError(f"unsupported impact map schema {data.get('schema')!r}")
        m = cls()
        m.commit, m.created = data.get("commit"), data.get("created")
        files = data["files"]
        for n, e in data["tests"].items():
            m.tests[n] = TestEntry(file=e["file"], deps={files[i] for i in e["deps"]}, duration=float(e.get("duration", 0)))
        return m

    def save(self, path: str | os.PathLike[str]) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, p)

    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> ImpactMap:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    @classmethod
    def load_or_empty(cls, path: str | os.PathLike[str]) -> ImpactMap:
        return cls.load(path) if Path(path).exists() else cls()
