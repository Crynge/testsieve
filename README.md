<div align="center">

<img src="docs/assets/logo.svg" width="96" alt="Testsieve logo" />

# Testsieve

### Run only the tests your change can affect. Find the flaky ones.

Testsieve records which files every test actually runs, then uses your git diff to pick the tests a pull request can break. It also keeps a history of results and finds **flaky tests** by the strongest evidence there is: the same code passing and failing. Works as a **pytest plugin**, a **CLI** and a **GitHub Action**, and reads **JUnit XML from any language**.

[![CI](https://github.com/Crynge/testsieve/actions/workflows/ci.yml/badge.svg)](https://github.com/Crynge/testsieve/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%20|%203.12%20|%203.13-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![pytest plugin](https://img.shields.io/badge/pytest-plugin-0A9EDC?logo=pytest&logoColor=white)](src/testsieve/plugin.py)
[![xdist](https://img.shields.io/badge/pytest--xdist-supported-22c55e)](docs/how-it-works.md#the-impact-map)
[![JUnit XML](https://img.shields.io/badge/JUnit%20XML-any%20language-f59e0b)](#-flaky-tests-in-any-language)
[![License: MIT](https://img.shields.io/badge/license-MIT-22c55e)](LICENSE)

[Quick start](#-quick-start) · [How it works](docs/how-it-works.md) · [CI setup](#-in-github-actions) · [Configuration](#%EF%B8%8F-configuration)

<img src="docs/assets/hero.svg" alt="Illustration: changed files go through the impact map, 41 of 1,862 tests run, and two flaky tests are listed with their evidence" width="100%" />

</div>

---

## Why

Test suites grow until every pull request waits 20 minutes for tests that could not possibly have been affected. Then a few tests start failing at random, people learn to press "re-run", and real failures slip through.

The usual answers are blunt: split the suite by folder, or retry everything three times. Testsieve answers both problems from data:

- **Test impact analysis.** Each test is linked to the exact files it runs, so a change to `billing/tax.py` runs the tests that touch tax code and nothing else.
- **Flaky test detection.** Every result is stored with the exact code it ran against. A test that passed and failed on identical code is flaky, full stop. Retries that eventually passed and frequent flips add evidence.
- **Quarantine without hiding.** Flaky tests keep running and keep being recorded, but stop blocking merges until they're fixed.

### Who it's for

- Python teams whose pytest suite has grown until every pull request waits on tests it could not possibly break.
- Maintainers who want test impact analysis in GitHub Actions without a hosted service or a rewrite of their CI.
- Teams in any language who have JUnit XML and want evidence-based flaky test detection instead of blanket retries.

## ✨ Features

| | |
| --- | --- |
| 🎯 **Precise selection** | Per-test file tracing with `sys.monitoring` (PEP 669) on 3.12+, `sys.settrace` on 3.11. Import-time dependencies included. |
| 🛟 **Safe by default** | Config, lockfile, requirements and `conftest.py` changes run everything. Unknown non-Python files run everything. New tests always run. Renames count both paths. |
| 🧪 **Flaky detection** | Same-code conflicts, passed-on-retry and flip rate, each with a score and plain-English evidence. Broken tests are reported apart from flaky ones. |
| 🚧 **Quarantine** | `testsieve flaky --quarantine` writes a list; `--testsieve-quarantine` runs those tests without failing the build. |
| ⚡ **Fail fast** | `--testsieve-order` runs recently failing tests first. |
| 🌐 **Any language** | `testsieve ingest junit.xml` reads Jest, Vitest, Go, Maven Surefire (with retry elements), Gradle and .NET results. |
| 🧵 **pytest-xdist** | Workers record partial maps that are merged automatically. |
| 🤖 **CI ready** | Composite GitHub Action with `run_all`, `count` and `pytest_args` outputs, and a flaky report in the job summary. |
| 🪶 **Small** | Pure Python, standard library only. The only dependency is pytest itself. |

## 🚀 Quick start

```bash
pip install "git+https://github.com/Crynge/testsieve"

# 1. Build the impact map on your main branch (one full run).
pytest --testsieve-record

# 2. On a branch, run only what your change can affect.
pytest --testsieve-select main
```

```text
================================ testsieve =================================
ran 12 of 340 tests affected by 3 changed files, about 4m 12s saved
```

Ask questions without running anything:

```bash
testsieve select --base main        # which tests, and why
testsieve explain src/billing/tax.py  # which tests run this file
testsieve map                       # size of the map and the most depended-on files
```

## 🧪 Flaky tests

```bash
pytest --testsieve-history          # append results every time you run (CI does this best)
testsieve flaky                     # list flaky and consistently failing tests
testsieve flaky --quarantine        # write .testsieve/quarantine.txt
pytest --testsieve-quarantine       # quarantined tests run, but can't fail the build
```

```text
2 flaky, 1 failing across 120 runs (1862 tests)

Flaky
  0.95  tests/test_checkout.py::test_payment_webhook
        passed and failed on the same commit (3 commits); fails 9% of 118 runs
  0.80  tests/test_search.py::test_autocomplete
        failed then passed on retry in 2 runs; fails 3% of 120 runs

Failing every recent run (probably broken, not flaky)
        tests/test_export.py::test_pdf_fonts
```

Local runs with uncommitted edits are keyed by the commit **plus a hash of your changes**, so editing a test between runs is never mistaken for flakiness.

### Flaky tests in any language

```bash
npx jest --ci --reporters=jest-junit
testsieve ingest junit.xml --keep-runs 200
testsieve flaky --format markdown
```

## 🔁 In GitHub Actions

The simplest setup caches `.testsieve/` from `main` and restores it on pull requests:

```yaml
- uses: actions/checkout@v4
  with: { fetch-depth: 0 }
- uses: actions/cache/restore@v4
  with: { path: .testsieve, key: "testsieve-${{ github.sha }}", restore-keys: testsieve- }

- if: github.event_name == 'pull_request'
  run: pytest --testsieve-select "origin/${{ github.base_ref }}" --testsieve-quarantine --testsieve-order

- if: github.event_name == 'push'
  run: pytest --testsieve-record --testsieve-history --testsieve-quarantine
```

The full workflow, with the cache save step and a flaky report in the job summary, is in [examples/github-workflow.yml](examples/github-workflow.yml).

The repository is also a composite action. Use it when you only need the decision, for example to skip a slow job:

```yaml
- uses: Crynge/testsieve@main
  id: sieve
- if: steps.sieve.outputs.run_all == 'true' || steps.sieve.outputs.count != '0'
  run: pytest --testsieve-select "origin/${{ github.base_ref }}"
```

## ⚙️ Configuration

All optional, in `pyproject.toml`:

```toml
[tool.testsieve]
unknown = "all"                          # or "skip": changed files no test touches
extra_run_all_on = ["settings/*.yaml"]   # added to the safe defaults
extra_ignore = ["notebooks/**"]
always_run = ["tests/smoke/"]            # node id prefixes that always run
min_runs = 3
```

| pytest option | What it does |
| --- | --- |
| `--testsieve-record` | Trace each test and update `.testsieve/map.json` |
| `--testsieve-select BASE` | Run only tests affected since the merge base with `BASE` |
| `--testsieve-history` | Append results to `.testsieve/history.jsonl` |
| `--testsieve-quarantine` | Run tests in `.testsieve/quarantine.txt` as non-strict xfail |
| `--testsieve-order` | Run recently failing tests first |
| `--testsieve-dir PATH` | Keep Testsieve's files somewhere else |
| `--testsieve-commit ID` | Override the code version stored in history |

## 🔍 How it works, briefly

1. **Record.** While each test runs (and while its module is imported), Testsieve notes every file in your repository whose code executes. It stores that with the test's duration.
2. **Diff.** It asks git what changed since the merge base, including uncommitted and untracked files.
3. **Select.** Ignored files are dropped, run-all files trigger everything, test files run whole, and other files pull in the tests that ran them.

[docs/how-it-works.md](docs/how-it-works.md) covers the details and the limits, such as session fixtures and data files read at runtime.

## ❓ FAQ

### How do I run only the tests affected by my change?

Record once on your main branch with `pytest --testsieve-record`, then run `pytest --testsieve-select main` on a branch. Testsieve traces which files each test actually runs and intersects that map with your git diff.

### Is test selection safe? What if I change config or dependencies?

Safe by default: config, lockfile, requirements and `conftest.py` changes run everything, unknown non-Python files run everything, and new tests always run. See the limits in [docs/how-it-works.md](docs/how-it-works.md), including session fixtures and data files read at runtime.

### How does it tell a flaky test from a broken one?

By evidence. A test that passed and failed on identical code is flaky; passed-on-retry and flip rate add to the score. Tests failing every recent run are reported separately as probably broken.

### Does flaky detection work outside Python?

Yes. `testsieve ingest junit.xml` reads JUnit XML from Jest, Vitest, Go, Maven Surefire, Gradle and .NET, and the same history and flaky reports apply.

### Does it work with pytest-xdist?

Yes — workers record partial impact maps that are merged automatically.

## 🛠️ Development

```bash
pip install -e ".[dev]" pytest-xdist
pytest -q          # unit tests plus end-to-end runs in throwaway git repositories
ruff check .
```

## License

[MIT](LICENSE)

## Related projects

- [echotrace](https://github.com/Crynge/echotrace) — record, replay and regression-test AI agents, for the tests that call a model.

If Testsieve saves your CI minutes or names the flaky test everyone was re-running, a star or fork helps other Python teams find it.
