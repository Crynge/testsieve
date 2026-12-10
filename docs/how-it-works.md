# How Testsieve works

## The impact map

`pytest --testsieve-record` watches each test and writes down every file **in your repository** whose code ran:

- **During the test**, from setup through teardown, including fixtures.
- **While its module was imported**, so constants and module-level code count too.

On Python 3.12 and later it uses `sys.monitoring` (PEP 669). Each function reports once per test and is then switched off, so recording costs very little. On 3.11 it falls back to `sys.settrace` with call events only.

Files under virtual environments and `site-packages` are left out. Paths are stored relative to the git root, together with each test's duration, in `.testsieve/map.json`.

With pytest-xdist, each worker writes a partial map and the controller merges them at the end of the session.

## Selecting tests

`pytest --testsieve-select <base>` (or `testsieve select --base <base>`) diffs the working tree against the merge base with `<base>`, including uncommitted and untracked files. Each changed file is then handled in this order:

1. **Ignored** (`*.md`, `docs/**`, images…): skipped.
2. **Run-all** (`conftest.py`, `pyproject.toml`, lockfiles, requirements, workflow files…): every test runs.
3. **A test file**, changed or new: the whole file runs, so new tests in it are included.
4. **A file the map knows**: every test that ran it is selected.
5. **A Python file no test runs**: nothing to select. It is listed as untested in the summary.
6. **Anything else** (data, templates, SQL…): every test runs by default. Set `unknown = "skip"` to change that.

The plugin also keeps **any collected test the map has never seen**, so a new test never gets skipped by accident.

Renames count as both the old and the new path. If nothing affected is left, pytest exits 0 instead of "no tests collected".

## Limits worth knowing

- **Session fixtures.** A session-scoped fixture's setup is credited to the first test that uses it. If such a fixture lives in `conftest.py`, changes to it run everything anyway.
- **Non-Python inputs.** Data files, templates and SQL read at runtime aren't traced. That's why unknown files run everything by default.
- **Dynamic imports.** Code chosen through configuration or `importlib` at runtime is tracked once it actually runs.
- **Stale maps.** Rebuild the map on your main branch regularly, for example on every push, as in [examples/github-workflow.yml](../examples/github-workflow.yml).

## Flaky tests

`--testsieve-history` appends one line per result to `.testsieve/history.jsonl`. Each line records:

- the **code state**: the commit plus a hash of any local changes, so two runs only count as "same code" when they really were.
- the **run id**: `GITHUB_RUN_ID` plus the attempt number on GitHub Actions.
- the **attempt number**, for pytest-rerunfailures retries.

`testsieve ingest` reads JUnit XML from any runner, including Surefire's `flakyFailure` and `rerunFailure` retries.

`testsieve flaky` scores each test:

| Evidence | Score | Status |
| --- | --- | --- |
| Passed and failed on the same code state | 0.85 to 1.0 | flaky |
| Failed, then passed on a retry in the same run | 0.75 to 0.95 | flaky |
| Result flips often across runs (2+ flips, flip rate 30%+) | up to 0.8 | flaky |
| Failed the last 3 runs in a row | up to 0.4 | failing (probably broken, not flaky) |
| Fewer than `min_runs` results | up to 0.4 | new |

`testsieve flaky --quarantine` writes tests scoring 0.5 or more to `.testsieve/quarantine.txt`. `pytest --testsieve-quarantine` then runs them as non-strict xfail. They still run and their real result is still recorded, so a fixed test leaves the list the next time you regenerate it.

## Ordering

`--testsieve-order` runs tests that failed last time first, then tests the history hasn't seen, then the rest ordered by fail rate and duration. Pair it with `-x` or `--maxfail` for the fastest possible feedback.
