"""Test outcome history: an append-only JSON Lines file, fed by the pytest plugin or JUnit XML from any runner."""

from __future__ import annotations

import json
import os
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

OUTCOMES = {"passed", "failed", "skipped", "error"}


@dataclass
class TestRun:
    __test__ = False  # not a pytest test class

    test: str
    outcome: str
    commit: str | None = None
    run: str | None = None
    time: str | None = None
    duration: float = 0.0
    #: Attempt number when a rerun plugin retried the test in the same run (1 = first try).
    attempt: int = 1

    @property
    def failed(self) -> bool:
        return self.outcome in {"failed", "error"}


class History:
    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)

    def append(self, runs: Iterable[TestRun]) -> int:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        n = 0
        with self.path.open("a", encoding="utf-8") as fh:
            for r in runs:
                row = {k: v for k, v in asdict(r).items() if v is not None}
                if row.get("attempt") == 1:
                    del row["attempt"]
                fh.write(json.dumps(row) + "\n")
                n += 1
        return n

    def __iter__(self) -> Iterator[TestRun]:
        if not self.path.exists():
            return
        with self.path.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                    yield TestRun(**{k: d[k] for k in d if k in TestRun.__dataclass_fields__})
                except (ValueError, TypeError):
                    continue  # a half-written line from a killed run

    def read(self) -> list[TestRun]:
        return list(self)

    def compact(self, keep_runs: int) -> int:
        """Keep only the newest ``keep_runs`` runs. Returns how many lines were dropped."""
        rows = self.read()
        order: list[str] = []
        for r in rows:
            key = r.run or r.time or ""
            if key not in order:
                order.append(key)
        keep = set(order[-keep_runs:])
        kept = [r for r in rows if (r.run or r.time or "") in keep]
        tmp = self.path.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        History(tmp).append(kept)
        os.replace(tmp, self.path)
        return len(rows) - len(kept)


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def read_junit(path: str | os.PathLike[str], commit: str | None = None, run: str | None = None) -> list[TestRun]:
    """Read JUnit XML from pytest, Jest, Go, Maven Surefire, Gradle and others.

    Surefire-style ``flakyFailure``/``rerunFailure`` elements become extra failed attempts, so retries that
    eventually passed still count as flaky.
    """
    tree = ET.parse(path)
    root = tree.getroot()
    stamp = root.get("timestamp") or next((s.get("timestamp") for s in root.iter("testsuite") if s.get("timestamp")), None) or now()
    run_id = run or f"junit:{Path(path).name}:{stamp}"
    out: list[TestRun] = []
    for case in root.iter("testcase"):
        name = case.get("name") or "?"
        cls = case.get("classname") or ""
        file = case.get("file")
        test = f"{file}::{name}" if file and not cls else (f"{cls}::{name}" if cls else name)
        try:
            duration = float(case.get("time") or 0)
        except ValueError:
            duration = 0.0
        tags = {child.tag for child in case}
        retries = [c for c in case if c.tag in {"flakyFailure", "flakyError", "rerunFailure", "rerunError"}]
        for i, _ in enumerate(retries):
            out.append(TestRun(test, "failed", commit, run_id, stamp, 0.0, attempt=i + 1))
        if "failure" in tags:
            outcome = "failed"
        elif "error" in tags:
            outcome = "error"
        elif "skipped" in tags:
            outcome = "skipped"
        else:
            outcome = "passed"
        out.append(TestRun(test, outcome, commit, run_id, stamp, duration, attempt=len(retries) + 1))
    return out
