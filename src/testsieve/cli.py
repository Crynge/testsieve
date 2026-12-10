"""Command line interface: ``testsieve select | explain | map | flaky | ingest | stats``."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

from . import __version__, gitutil
from .config import load_config
from .flaky import FlakyReport, analyse
from .history import History, read_junit
from .impact import ImpactMap, Selection


def _root() -> Path:
    return gitutil.toplevel(".") or Path.cwd()


def _secs(s: float) -> str:
    s = int(round(s))
    return f"{s // 60}m {s % 60:02d}s" if s >= 60 else f"{s}s"


# -- select ----------------------------------------------------------------------------------------------------
def render_selection(sel: Selection, fmt: str) -> str:
    if fmt == "json":
        return json.dumps(sel.to_dict(), indent=2)
    if fmt == "pytest":
        return " ".join(sel.pytest_args())
    if fmt == "github":
        args = " ".join(sel.pytest_args())
        out = [f"run_all={'true' if sel.run_all else 'false'}", f"count={len(sel.tests)}", f"total={sel.total_tests}", f"pytest_args={args}"]
        return "\n".join(out)
    lines = []
    if sel.run_all:
        lines.append(f"Run every test: {sel.reason}.")
    else:
        saved = f" (about {_secs(sel.seconds_saved)} saved)" if sel.seconds_saved >= 1 else ""
        lines.append(f"Run {len(sel.tests)} of {sel.total_tests} tests{saved}.")
        for f, tests in sel.because.items():
            lines.append(f"  {f}: {len(tests)} test{'s' if len(tests) != 1 else ''}")
        for f in sel.test_files:
            if f not in sel.because:
                lines.append(f"  {f}: new or changed test file, run whole")
        if sel.untested:
            lines.append(f"No test runs: {', '.join(sel.untested)}")
        if sel.unknown:
            lines.append(f"Not tracked (skipped by config): {', '.join(sel.unknown)}")
    if sel.ignored:
        lines.append(f"Ignored: {', '.join(sel.ignored)}")
    return "\n".join(lines)


def cmd_select(a: argparse.Namespace) -> int:
    root = _root()
    cfg = load_config(root)
    imap = ImpactMap.load_or_empty(a.map or root / cfg.map_path)
    changed = a.files if a.files else gitutil.changed_files(root, a.base, include_uncommitted=not a.committed)
    sel = imap.select(changed, cfg)
    text = render_selection(sel, a.format)
    if a.format == "github" and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print(render_selection(sel, "text"))
    else:
        print(text)
    return 0


def cmd_explain(a: argparse.Namespace) -> int:
    root = _root()
    imap = ImpactMap.load_or_empty(a.map or root / load_config(root).map_path)
    for f in a.files:
        tests = imap.covering(f)
        print(f"{f}: {len(tests)} test{'s' if len(tests) != 1 else ''}")
        for t in tests[: a.limit]:
            print(f"  {t}")
        if len(tests) > a.limit:
            print(f"  … and {len(tests) - a.limit} more")
    return 0


def cmd_map(a: argparse.Namespace) -> int:
    root = _root()
    path = a.map or root / load_config(root).map_path
    if not Path(path).exists():
        print(f"No impact map at {path}. Build one with: pytest --testsieve-record", file=sys.stderr)
        return 1
    imap = ImpactMap.load(path)
    fan = sorted(((len(v), k) for k, v in imap.index.items() if k not in imap.test_files), reverse=True)
    data = {
        "path": str(path),
        "commit": imap.commit,
        "created": imap.created,
        "tests": len(imap.tests),
        "test_files": len(imap.test_files),
        "source_files": len(imap.files) - len(imap.test_files & set(imap.files)),
        "total_seconds": round(sum(e.duration for e in imap.tests.values()), 2),
        "most_depended_on": [{"file": k, "tests": n} for n, k in fan[:10]],
    }
    if a.format == "json":
        print(json.dumps(data, indent=2))
        return 0
    print(f"Impact map {data['path']}")
    print(f"  commit {str(data['commit'])[:12]}  built {data['created']}")
    print(f"  {data['tests']} tests in {data['test_files']} files, tracking {data['source_files']} source files")
    print(f"  full run takes about {_secs(data['total_seconds'])}")
    if fan:
        print("  most depended-on files:")
        for d in data["most_depended_on"]:
            print(f"    {d['tests']:>5}  {d['file']}")
    return 0


# -- flaky -----------------------------------------------------------------------------------------------------
def render_flaky(rep: FlakyReport, fmt: str, show_all: bool = False) -> str:
    if fmt == "json":
        return json.dumps(rep.to_dict(), indent=2)
    flaky, failing = rep.flaky, rep.failing
    if fmt == "markdown":
        out = [f"### Testsieve: {len(flaky)} flaky, {len(failing)} failing ({rep.runs} runs analysed)", ""]
        if flaky:
            out += ["| Test | Score | Fail rate | Evidence |", "| --- | ---: | ---: | --- |"]
            out += [f"| `{t.test}` | {t.score:.2f} | {t.fail_rate:.0%} | {'; '.join(t.evidence)} |" for t in flaky]
            out.append("")
        if failing:
            out += ["**Consistently failing**", ""] + [f"- `{t.test}`" for t in failing] + [""]
        if not flaky and not failing:
            out.append("No flaky or failing tests found.")
        return "\n".join(out)
    out = [f"{len(flaky)} flaky, {len(failing)} failing across {rep.runs} runs ({len(rep.tests)} tests)"]
    if flaky:
        out.append("")
        out.append("Flaky")
        for t in flaky:
            out.append(f"  {t.score:.2f}  {t.test}")
            out.append(f"        {'; '.join(t.evidence)}; fails {t.fail_rate:.0%} of {t.runs} runs")
    if failing:
        out.append("")
        out.append("Failing every recent run (probably broken, not flaky)")
        for t in failing:
            out.append(f"        {t.test}")
    if show_all:
        out.append("")
        for t in rep.tests:
            if t.status in {"healthy", "new"}:
                out.append(f"  {t.status:<8} {t.test} ({t.passes} passed, {t.fails} failed)")
    return "\n".join(out)


def cmd_flaky(a: argparse.Namespace) -> int:
    root = _root()
    cfg = load_config(root)
    rows = History(a.history or root / cfg.history_path).read()
    if not rows:
        print("No history yet. Record some with: pytest --testsieve-history (or testsieve ingest junit.xml)", file=sys.stderr)
        return 1
    rep = analyse(rows, a.min_runs or cfg.min_runs)
    print(render_flaky(rep, a.format, a.all))
    if a.quarantine:
        qpath = root / cfg.quarantine_path if a.quarantine == "-" else Path(a.quarantine)
        tests = rep.quarantine(a.min_score)
        qpath.parent.mkdir(parents=True, exist_ok=True)
        qpath.write_text("# Flaky tests quarantined by testsieve. Run with --testsieve-quarantine.\n" + "".join(f"{t}\n" for t in tests))
        print(f"\nWrote {len(tests)} test{'s' if len(tests) != 1 else ''} to {qpath}", file=sys.stderr)
    if a.fail_on_flaky and rep.flaky:
        return 3
    return 0


def cmd_ingest(a: argparse.Namespace) -> int:
    root = _root()
    cfg = load_config(root)
    hist = History(a.history or root / cfg.history_path)
    commit = a.commit or os.environ.get("GITHUB_SHA") or gitutil.code_state(root)
    total = 0
    for f in a.files:
        runs = read_junit(f, commit=commit, run=a.run_id)
        total += hist.append(runs)
    print(f"Added {total} results from {len(a.files)} file{'s' if len(a.files) != 1 else ''} to {hist.path}")
    if a.keep_runs:
        dropped = hist.compact(a.keep_runs)
        if dropped:
            print(f"Dropped {dropped} old results, keeping the newest {a.keep_runs} runs")
    return 0


def cmd_stats(a: argparse.Namespace) -> int:
    root = _root()
    cfg = load_config(root)
    rows = History(a.history or root / cfg.history_path).read()
    if not rows:
        print("No history yet.", file=sys.stderr)
        return 1
    rep = analyse(rows, cfg.min_runs)
    slow = sorted(rep.tests, key=lambda t: -t.avg_duration)[: a.top]
    outcomes = Counter(r.outcome for r in rows)
    if a.format == "json":
        print(json.dumps({"runs": rep.runs, "results": len(rows), "outcomes": outcomes, "slowest": [{"test": t.test, "avg_seconds": round(t.avg_duration, 3)} for t in slow]}, indent=2))
        return 0
    print(f"{rep.runs} runs, {len(rows)} results: " + ", ".join(f"{v} {k}" for k, v in outcomes.most_common()))
    print(f"Slowest {len(slow)} tests (average)")
    for t in slow:
        print(f"  {t.avg_duration:8.2f}s  {t.test}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="testsieve", description="Run only the tests your change can affect, and find the flaky ones.")
    p.add_argument("--version", action="version", version=f"testsieve {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("select", help="List the tests affected by a change")
    s.add_argument("--base", default="origin/main", help="Git ref to compare against (default origin/main)")
    s.add_argument("--committed", action="store_true", help="Ignore uncommitted changes")
    s.add_argument("--files", nargs="*", help="Use these changed files instead of asking git")
    s.add_argument("--map", help="Impact map path")
    s.add_argument("--format", choices=["text", "json", "pytest", "github"], default="text")
    s.set_defaults(func=cmd_select)

    e = sub.add_parser("explain", help="Show which tests run a file")
    e.add_argument("files", nargs="+")
    e.add_argument("--map")
    e.add_argument("--limit", type=int, default=20)
    e.set_defaults(func=cmd_explain)

    m = sub.add_parser("map", help="Summarise the impact map")
    m.add_argument("--map")
    m.add_argument("--format", choices=["text", "json"], default="text")
    m.set_defaults(func=cmd_map)

    f = sub.add_parser("flaky", help="Find flaky tests in the history")
    f.add_argument("--history")
    f.add_argument("--min-runs", type=int)
    f.add_argument("--format", choices=["text", "json", "markdown"], default="text")
    f.add_argument("--all", action="store_true", help="Also list healthy tests")
    f.add_argument("--quarantine", nargs="?", const="-", help="Write flaky tests to the quarantine file (or this path)")
    f.add_argument("--min-score", type=float, default=0.5, help="Lowest flakiness score to quarantine (default 0.5)")
    f.add_argument("--fail-on-flaky", action="store_true", help="Exit with code 3 when any test is flaky")
    f.set_defaults(func=cmd_flaky)

    i = sub.add_parser("ingest", help="Add results from JUnit XML (any language or runner)")
    i.add_argument("files", nargs="+")
    i.add_argument("--commit", help="Code version these results ran (default GITHUB_SHA or git HEAD)")
    i.add_argument("--run-id")
    i.add_argument("--history")
    i.add_argument("--keep-runs", type=int, help="Drop all but the newest N runs afterwards")
    i.set_defaults(func=cmd_ingest)

    st = sub.add_parser("stats", help="Slowest tests and outcome counts")
    st.add_argument("--history")
    st.add_argument("--top", type=int, default=10)
    st.add_argument("--format", choices=["text", "json"], default="text")
    st.set_defaults(func=cmd_stats)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (gitutil.GitError, ValueError, OSError) as e:
        print(f"testsieve: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
