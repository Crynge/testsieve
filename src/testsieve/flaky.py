"""Find flaky tests in outcome history.

Evidence, strongest first:

1. **Same code, different result.** The test passed and failed on the same commit.
2. **Passed on retry.** A rerun plugin retried it in one run and a later attempt passed.
3. **Flip rate.** Its result keeps changing between runs, which is weaker evidence because the code may
   have changed in between.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from .history import TestRun


@dataclass
class TestHealth:
    __test__ = False  # not a pytest test class

    test: str
    status: str  # flaky | failing | healthy | new
    score: float
    runs: int
    passes: int
    fails: int
    skips: int
    flips: int
    same_commit_conflicts: int
    passed_on_retry: int
    last_outcome: str
    avg_duration: float
    evidence: list[str] = field(default_factory=list)

    @property
    def fail_rate(self) -> float:
        n = self.passes + self.fails
        return self.fails / n if n else 0.0

    def to_dict(self) -> dict:
        d = self.__dict__.copy()
        d["fail_rate"] = round(self.fail_rate, 3)
        d["score"] = round(self.score, 3)
        d["avg_duration"] = round(self.avg_duration, 3)
        return d


@dataclass
class FlakyReport:
    tests: list[TestHealth]
    runs: int

    @property
    def flaky(self) -> list[TestHealth]:
        return [t for t in self.tests if t.status == "flaky"]

    @property
    def failing(self) -> list[TestHealth]:
        return [t for t in self.tests if t.status == "failing"]

    def get(self, test: str) -> TestHealth | None:
        return next((t for t in self.tests if t.test == test), None)

    def quarantine(self, min_score: float = 0.5) -> list[str]:
        return sorted(t.test for t in self.flaky if t.score >= min_score)

    def to_dict(self) -> dict:
        return {
            "runs": self.runs,
            "tests": len(self.tests),
            "flaky": [t.to_dict() for t in self.flaky],
            "failing": [t.to_dict() for t in self.failing],
        }


def analyse(history: list[TestRun], min_runs: int = 3, flip_threshold: float = 0.3) -> FlakyReport:
    by_test: dict[str, list[TestRun]] = defaultdict(list)
    run_ids: set[str] = set()
    for r in history:
        by_test[r.test].append(r)
        run_ids.add(r.run or r.time or "")
    results = [_health(test, runs, min_runs, flip_threshold) for test, runs in by_test.items()]
    rank = {"flaky": 0, "failing": 1, "new": 2, "healthy": 3}
    results.sort(key=lambda t: (rank[t.status], -t.score, -t.fails, t.test))
    return FlakyReport(results, len(run_ids))


def _health(test: str, rows: list[TestRun], min_runs: int, flip_threshold: float) -> TestHealth:
    # Group attempts by run, keeping first-seen order (the history file is append-only, so this is time order).
    runs: dict[str, list[TestRun]] = {}
    for i, r in enumerate(rows):
        runs.setdefault(r.run or r.time or f"#{i}", []).append(r)

    finals: list[TestRun] = []
    retried = 0
    per_commit: dict[str, set[str]] = defaultdict(set)
    for attempts in runs.values():
        attempts.sort(key=lambda r: r.attempt)
        final = attempts[-1]
        finals.append(final)
        if final.outcome == "passed" and any(a.failed for a in attempts[:-1]):
            retried += 1
        if final.commit:
            for a in attempts:
                if a.outcome != "skipped":
                    per_commit[final.commit].add("fail" if a.failed else "pass")

    decided = [f for f in finals if f.outcome != "skipped"]
    passes = sum(1 for f in decided if not f.failed)
    fails = len(decided) - passes
    flips = sum(1 for a, b in zip(decided, decided[1:], strict=False) if a.failed != b.failed)
    flip_rate = flips / (len(decided) - 1) if len(decided) > 1 else 0.0
    conflicts = sum(1 for outcomes in per_commit.values() if len(outcomes) == 2)
    durations = [f.duration for f in decided if f.duration]

    evidence: list[str] = []
    score = 0.0
    if conflicts:
        evidence.append(f"passed and failed on the same commit ({conflicts} commit{'s' if conflicts > 1 else ''})")
        score = max(score, min(1.0, 0.85 + 0.05 * conflicts))
    if retried:
        evidence.append(f"failed then passed on retry in {retried} run{'s' if retried > 1 else ''}")
        score = max(score, min(0.95, 0.75 + 0.05 * retried))
    if flips and passes and fails:
        evidence.append(f"result changed {flips} time{'s' if flips > 1 else ''} in {len(decided)} runs")
        score = max(score, min(0.8, flip_rate * 1.5))

    tail = decided[-min(3, len(decided)) :]
    if conflicts or retried:
        status = "flaky"
    elif len(decided) < min_runs:
        status = "new"
    elif tail and all(t.failed for t in tail) and len(tail) >= min(3, min_runs):
        status = "failing"
        evidence.append(f"failed the last {len(tail)} runs in a row")
    elif fails and passes and flips >= 2 and flip_rate >= flip_threshold:
        status = "flaky"
    else:
        status = "healthy"
        score = min(score, 0.3)
    if status in {"failing", "new"}:
        score = min(score, 0.4)

    return TestHealth(
        test=test,
        status=status,
        score=score,
        runs=len(decided),
        passes=passes,
        fails=fails,
        skips=len(finals) - len(decided),
        flips=flips,
        same_commit_conflicts=conflicts,
        passed_on_retry=retried,
        last_outcome=finals[-1].outcome if finals else "unknown",
        avg_duration=sum(durations) / len(durations) if durations else 0.0,
        evidence=evidence,
    )
