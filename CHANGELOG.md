# Changelog

## 0.1.0

First release.

- pytest plugin: `--testsieve-record` builds a per-test impact map with `sys.monitoring` (3.12+) or `sys.settrace` (3.11), including import-time dependencies, and merges pytest-xdist workers.
- `--testsieve-select BASE` runs only tests affected by the diff against the merge base, plus changed and new test files and any test the map hasn't seen.
- Safe defaults: config, lockfile and conftest changes run everything; docs are ignored; unknown non-Python files run everything unless configured.
- `--testsieve-history`, `--testsieve-quarantine` and `--testsieve-order`.
- Flaky detection from same-code conflicts, retries and flip rate; JUnit XML ingest for any language, including Surefire retry elements.
- CLI: `select`, `explain`, `map`, `flaky`, `ingest`, `stats`. Composite GitHub Action.
