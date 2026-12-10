"""pytest plugin: record the impact map and history, select affected tests, quarantine and reorder."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

from . import gitutil
from .config import load_config
from .flaky import analyse
from .history import History, TestRun, now
from .impact import ImpactMap, Selection
from .tracer import FileTracer

PLUGIN_NAME = "testsieve-session"


def pytest_addoption(parser: pytest.Parser) -> None:
    g = parser.getgroup("testsieve", "Testsieve: test impact analysis and flaky test detection")
    g.addoption("--testsieve-record", action="store_true", help="Trace each test and update the impact map.")
    g.addoption("--testsieve-select", metavar="BASE", help="Run only tests affected by changes since BASE (a git ref, e.g. origin/main).")
    g.addoption("--testsieve-history", action="store_true", help="Append test outcomes to the history file.")
    g.addoption("--testsieve-quarantine", action="store_true", help="Run quarantined tests without letting them fail the build.")
    g.addoption("--testsieve-order", action="store_true", help="Run recently failing tests first.")
    g.addoption("--testsieve-dir", metavar="PATH", help="Where Testsieve keeps its files (default .testsieve).")
    g.addoption("--testsieve-commit", metavar="ID", help="Code version to record in history (default: git HEAD plus a hash of local changes).")


def pytest_configure(config: pytest.Config) -> None:
    opts = ("testsieve_record", "testsieve_select", "testsieve_history", "testsieve_quarantine", "testsieve_order")
    if any(config.getoption(o) for o in opts):
        config.pluginmanager.register(TestsievePlugin(config), PLUGIN_NAME)


def _fmt_seconds(s: float) -> str:
    s = int(round(s))
    return f"{s // 60}m {s % 60:02d}s" if s >= 60 else f"{s}s"


class TestsievePlugin:
    __test__ = False  # not a pytest test class

    def __init__(self, config: pytest.Config):
        self.config = config
        self.root: Path = gitutil.toplevel(config.rootpath) or config.rootpath
        self.cfg = load_config(config.rootpath if (config.rootpath / "pyproject.toml").exists() else self.root)
        if config.getoption("testsieve_dir"):
            self.cfg.dir = config.getoption("testsieve_dir")
        self.dir = self.root / self.cfg.dir
        self.worker: str | None = getattr(config, "workerinput", {}).get("workerid")
        self.record = bool(config.getoption("testsieve_record"))
        self.base = config.getoption("testsieve_select")
        self.history_on = bool(config.getoption("testsieve_history"))
        self.quarantine_on = bool(config.getoption("testsieve_quarantine"))
        self.order_on = bool(config.getoption("testsieve_order"))
        self.tracer = FileTracer(self.root, exclude=(str(self.dir),)) if self.record else None
        self.module_deps: dict[str, set[str]] = {}
        self.test_deps: dict[str, set[str]] = {}
        self.durations: dict[str, float] = {}
        self.files: dict[str, str] = {}
        self.attempts: dict[str, int] = {}
        self.runs: list[TestRun] = []
        self.quarantined: set[str] = set()
        self.selection: Selection | None = None
        self.selected_count = 0
        self.deselected_count = 0
        self.notes: list[str] = []
        self.run_id = os.environ.get("TESTSIEVE_RUN_ID") or (
            f"gh-{os.environ['GITHUB_RUN_ID']}-{os.environ.get('GITHUB_RUN_ATTEMPT', '1')}-{os.environ.get('GITHUB_JOB', '')}"
            if os.environ.get("GITHUB_RUN_ID")
            else uuid.uuid4().hex[:12]
        )
        self.commit = config.getoption("testsieve_commit") or gitutil.code_state(self.root)

    # -- helpers ----------------------------------------------------------------------------------------------
    def rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:
            return path.as_posix()

    @property
    def map_path(self) -> Path:
        return self.root / self.cfg.map_path

    # -- collection --------------------------------------------------------------------------------------------
    @pytest.hookimpl(wrapper=True)
    def pytest_make_collect_report(self, collector: pytest.Collector):
        if self.tracer is None or not isinstance(collector, pytest.Module):
            return (yield)
        self.tracer.start()
        try:
            return (yield)
        finally:
            self.module_deps[self.rel(collector.path)] = self.tracer.stop()

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, session: pytest.Session, config: pytest.Config, items: list[pytest.Item]) -> None:
        for item in items:
            self.files[item.nodeid] = self.rel(item.path)

        if self.quarantine_on:
            qpath = self.root / self.cfg.quarantine_path
            if qpath.exists():
                self.quarantined = {ln.strip() for ln in qpath.read_text().splitlines() if ln.strip() and not ln.startswith("#")}
            for item in items:
                if item.nodeid in self.quarantined:
                    item.add_marker(pytest.mark.xfail(reason="quarantined as flaky by testsieve", strict=False))

        if self.base:
            self._select(config, items)

        if self.order_on:
            hist = History(self.root / self.cfg.history_path).read()
            if hist:
                health = {t.test: t for t in analyse(hist, self.cfg.min_runs).tests}

                def key(it: pytest.Item):
                    h = health.get(it.nodeid)
                    if h is None:
                        return (1, 0.0, 0.0)  # new tests early: they are the least proven
                    return (0 if h.last_outcome in {"failed", "error"} else 2, -h.fail_rate, h.avg_duration)

                items.sort(key=key)

    def _compute_selection(self) -> tuple[ImpactMap, Selection | None]:
        imap = ImpactMap.load_or_empty(self.map_path)
        try:
            changed = gitutil.changed_files(self.root, self.base)
        except gitutil.GitError as e:
            self.notes.append(f"could not diff against {self.base} ({e}); running every test")
            return imap, None
        self.selection = imap.select(changed, self.cfg)
        return imap, self.selection

    def _select(self, config: pytest.Config, items: list[pytest.Item]) -> None:
        imap, sel = self._compute_selection()
        if sel is None or sel.run_all:
            return
        wanted = set(sel.tests)
        files = set(sel.test_files)
        keep, drop = [], []
        for it in items:
            if it.nodeid in wanted or self.files[it.nodeid] in files or it.nodeid not in imap.tests:
                keep.append(it)
            else:
                drop.append(it)
        if drop:
            config.hook.pytest_deselected(items=drop)
        items[:] = keep
        self.selected_count, self.deselected_count = len(keep), len(drop)

    # -- running -----------------------------------------------------------------------------------------------
    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_protocol(self, item: pytest.Item, nextitem):
        if self.tracer is None:
            return (yield)
        self.tracer.start()
        try:
            return (yield)
        finally:
            self.test_deps[item.nodeid] = self.tracer.stop()

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self.durations[report.nodeid] = self.durations.get(report.nodeid, 0.0) + report.duration
        if not self.history_on or self.worker is not None:
            return
        if report.outcome == "rerun":  # pytest-rerunfailures
            n = self.attempts.get(report.nodeid, 0) + 1
            self.attempts[report.nodeid] = n
            self.runs.append(self._run(report, "failed", n))
            return
        outcome: str | None = None
        xfail = hasattr(report, "wasxfail")
        quarantined = report.nodeid in self.quarantined
        if report.when == "setup" and report.outcome != "passed":
            outcome = "skipped" if report.skipped and not (xfail and quarantined) else "error"
        elif report.when == "call":
            if xfail:
                outcome = ("failed" if report.skipped else "passed") if quarantined else "skipped"
            else:
                outcome = report.outcome
        elif report.when == "teardown" and report.failed:
            outcome = "error"
        if outcome is None:
            return
        attempt = self.attempts.get(report.nodeid, 0) + 1
        if report.when == "teardown" and self.runs and self.runs[-1].test == report.nodeid:
            self.runs[-1].outcome = "error"
            return
        self.runs.append(self._run(report, outcome, attempt))

    def _run(self, report: pytest.TestReport, outcome: str, attempt: int) -> TestRun:
        return TestRun(report.nodeid, outcome, self.commit, self.run_id, now(), round(report.duration, 4), attempt)

    # -- finishing ---------------------------------------------------------------------------------------------
    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        if self.deselected_count and exitstatus == pytest.ExitCode.NO_TESTS_COLLECTED:
            session.exitstatus = pytest.ExitCode.OK  # nothing affected by the change is a pass, not an error
        if self.tracer is not None:
            self.tracer.close()
            self._save_map()
        if self.history_on and self.worker is None and self.runs:
            for r in self.runs:  # durations in the history are the whole test, not just the call phase
                if r.attempt == self.attempts.get(r.test, 0) + 1:
                    r.duration = round(self.durations.get(r.test, r.duration), 4)
            History(self.root / self.cfg.history_path).append(self.runs)

    def _save_map(self) -> None:
        part = ImpactMap()
        for nodeid, deps in self.test_deps.items():
            file = self.files.get(nodeid) or nodeid.split("::", 1)[0]
            part.record(nodeid, file, deps | self.module_deps.get(file, set()), self.durations.get(nodeid, 0.0))
        part.commit = gitutil.head_sha(self.root)
        if self.worker is not None:
            part.save(self.dir / f"map.part-{self.worker}.json")
            return
        imap = ImpactMap.load_or_empty(self.map_path)
        imap.merge(part)
        for p in sorted(self.dir.glob("map.part-*.json")):  # pytest-xdist workers
            imap.merge(ImpactMap.load(p))
            p.unlink()
        imap.commit = part.commit
        imap.created = None
        gone = {n for n, e in imap.tests.items() if not (self.root / e.file).exists()}
        imap.prune(set(imap.tests) - gone)
        imap.save(self.map_path)
        self.notes.append(f"impact map updated: {len(imap.tests)} tests, {len(imap.files)} files ({self.cfg.map_path})")

    def pytest_terminal_summary(self, terminalreporter) -> None:
        lines: list[str] = []
        if self.base and self.selection is None and self.config.pluginmanager.hasplugin("dsession"):
            self._compute_selection()  # pytest-xdist controller: the workers did the deselecting
            if self.selection is not None:
                self.selected_count = len(self.selection.tests)
                self.deselected_count = self.selection.total_tests - self.selected_count
        sel = self.selection
        if sel is not None:
            if sel.run_all:
                lines.append(f"running every test: {sel.reason}")
            else:
                saved = f", about {_fmt_seconds(sel.seconds_saved)} saved" if sel.seconds_saved >= 1 else ""
                lines.append(
                    f"ran {self.selected_count} of {self.selected_count + self.deselected_count} tests affected by "
                    f"{len(sel.changed)} changed file{'s' if len(sel.changed) != 1 else ''}{saved}"
                )
                if sel.untested:
                    lines.append(f"no test runs these changed files: {', '.join(sel.untested[:5])}")
        if self.quarantined:
            lines.append(f"{len(self.quarantined)} quarantined test(s) ran without blocking the build")
        if self.history_on and self.runs:
            lines.append(f"recorded {len(self.runs)} results in {self.cfg.history_path}")
        lines.extend(self.notes)
        if lines:
            terminalreporter.section("testsieve")
            for ln in lines:
                terminalreporter.write_line(ln)
