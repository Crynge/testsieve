"""Full runs of pytest with the plugin, in a throwaway git repository."""

import json


def record(project):
    r = project.pytest("--testsieve-record")
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads((project.root / ".testsieve/map.json").read_text())


def test_record_builds_an_accurate_map(project):
    data = record(project)
    files = data["files"]
    deps = {n: {files[i] for i in e["deps"]} for n, e in data["tests"].items()}
    assert deps["tests/test_calc.py::test_add"] >= {"pkg/calc.py", "tests/test_calc.py"}
    assert "pkg/text.py" not in deps["tests/test_calc.py::test_add"]
    assert deps["tests/test_text.py::test_shout[hi]"] >= {"pkg/text.py"}
    # Constants used only at import time are tracked through the module's collection.
    assert "pkg/limits.py" in deps["tests/test_limits.py::test_limit_is_positive"]
    assert "pkg/unused.py" not in files
    assert len(data["tests"]) == 5 and data["commit"]


def test_select_runs_only_affected_tests(project):
    record(project)
    project.write("pkg/text.py", "def shout(s):\n    return s.upper() + '!!'\n")
    r = project.pytest("--testsieve-select", "HEAD", "-vv")
    assert r.returncode == 0, r.stdout
    assert "test_shout[hi] PASSED" in r.stdout and "test_add" not in r.stdout
    assert "2 passed, 3 deselected" in r.stdout
    assert "ran 2 of 5 tests affected by 1 changed file" in r.stdout


def test_select_catches_a_real_regression(project):
    record(project)
    project.write("pkg/calc.py", "def add(a, b):\n    return a - b\n\ndef mul(a, b):\n    return a * b\n")
    r = project.pytest("--testsieve-select", "HEAD")
    assert r.returncode == 1
    assert "1 failed, 1 passed, 3 deselected" in r.stdout


def test_import_time_dependency_is_selected(project):
    record(project)
    project.write("pkg/limits.py", "LIMIT = 0\n")
    r = project.pytest("--testsieve-select", "HEAD")
    assert "1 failed, 4 deselected" in r.stdout


def test_new_test_files_and_new_tests_run(project):
    record(project)
    project.write("tests/test_extra.py", "def test_extra():\n    assert True\n")
    r = project.pytest("--testsieve-select", "HEAD", "-vv")
    assert "test_extra PASSED" in r.stdout and "1 passed, 5 deselected" in r.stdout


def test_docs_only_change_runs_nothing_and_passes(project):
    record(project)
    project.write("README.md", "# demo\n\nMore words.\n")
    r = project.pytest("--testsieve-select", "HEAD")
    assert r.returncode == 0, r.stdout
    assert "5 deselected" in r.stdout


def test_config_change_runs_everything(project):
    record(project)
    project.write("pyproject.toml", '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\naddopts = "-ra"\n')
    r = project.pytest("--testsieve-select", "HEAD")
    assert "5 passed" in r.stdout
    assert "running every test: pyproject.toml affects every test" in r.stdout


def test_cli_select_matches_plugin(project):
    record(project)
    project.write("pkg/calc.py", "def add(a, b):\n    return b + a\n\ndef mul(a, b):\n    return b * a\n")
    r = project.cli("select", "--base", "HEAD", "--format", "json")
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["tests"] == ["tests/test_calc.py::test_add", "tests/test_calc.py::test_mul"]
    assert data["pytest_args"] == ["tests/test_calc.py::test_add", "tests/test_calc.py::test_mul"]
    text = project.cli("select", "--base", "HEAD").stdout
    assert text.startswith("Run 2 of 5 tests") and "pkg/calc.py: 2 tests" in text
    assert "tests/test_calc.py::test_add" in project.cli("explain", "pkg/calc.py").stdout
    assert "5 tests in 3 files" in project.cli("map").stdout


FLAKY = """
import os, pathlib

def test_sometimes():
    p = pathlib.Path(os.environ["FLIP_FILE"])
    n = int(p.read_text()) if p.exists() else 0
    p.write_text(str(n + 1))
    assert n % 2 == 0

def test_always():
    assert True
"""


def test_history_finds_flaky_tests_and_quarantine_unblocks(project, tmp_path):
    project.write("tests/test_flip.py", FLAKY)
    project.commit("add flaky test")
    env = {"FLIP_FILE": str(tmp_path / "flip")}
    codes = [project.pytest("tests/test_flip.py", "--testsieve-history", env=env).returncode for _ in range(4)]
    assert codes == [0, 1, 0, 1]

    r = project.cli("flaky", "--format", "json", "--quarantine")
    assert r.returncode == 0, r.stderr
    report = json.loads(r.stdout)
    assert [t["test"] for t in report["flaky"]] == ["tests/test_flip.py::test_sometimes"]
    assert "same commit" in report["flaky"][0]["evidence"][0]
    quarantine = (project.root / ".testsieve/quarantine.txt").read_text()
    assert "tests/test_flip.py::test_sometimes" in quarantine

    # The fifth run fails, but the test is quarantined: the build passes and the failure is still recorded.
    (tmp_path / "flip").write_text("1")
    r = project.pytest("tests/test_flip.py", "--testsieve-history", "--testsieve-quarantine", env=env)
    assert r.returncode == 0, r.stdout
    assert "1 passed, 1 xfailed" in r.stdout
    last = json.loads((project.root / ".testsieve/history.jsonl").read_text().splitlines()[-2])
    assert last["test"].endswith("test_sometimes") and last["outcome"] == "failed"
    assert project.cli("flaky", "--fail-on-flaky").returncode == 3


def test_order_runs_recent_failures_first(project, tmp_path):
    project.write("tests/test_zz.py", "import os\n\ndef test_zz():\n    assert not os.environ.get('BREAK')\n")
    project.commit("add zz")
    project.pytest("--testsieve-history", env={"BREAK": "1"})
    r = project.pytest("--testsieve-order", "-vv")
    first = next(line for line in r.stdout.splitlines() if "PASSED" in line or "FAILED" in line)
    assert "test_zz" in first


def test_ingest_and_stats(project, tmp_path):
    junit = tmp_path / "j.xml"
    junit.write_text('<testsuite timestamp="t1"><testcase classname="a.B" name="c" time="2.5"/><testcase classname="a.B" name="d" time="0.1"><failure/></testcase></testsuite>')
    r = project.cli("ingest", str(junit), "--commit", "abc")
    assert "Added 2 results" in r.stdout
    assert "a.B::c" in project.cli("stats").stdout.split("Slowest")[1].splitlines()[1]


# Sanitised pytest 9.2 xunit2 reports from the same test source.
PYTEST_PASSING = """<?xml version='1.0' encoding='utf-8'?>
<testsuites name="pytest tests">
  <testsuite name="pytest" errors="0" failures="0" skipped="1" tests="3" time="0.01" timestamp="2026-01-01T00:00:00" hostname="example">
    <testcase classname="test_demo" name="test_stable" time="0.001" />
    <testcase classname="test_demo" name="test_intermittent" time="0.001" />
    <testcase classname="test_demo" name="test_skipped" time="0.001">
      <skipped type="pytest.skip" message="not applicable">test_demo.py:10: not applicable</skipped>
    </testcase>
  </testsuite>
</testsuites>"""

PYTEST_FAILING = """<?xml version='1.0' encoding='utf-8'?>
<testsuites name="pytest tests">
  <testsuite name="pytest" errors="0" failures="1" skipped="1" tests="3" time="0.01" timestamp="2026-01-01T00:00:01" hostname="example">
    <testcase classname="test_demo" name="test_stable" time="0.001" />
    <testcase classname="test_demo" name="test_intermittent" time="0.001">
      <failure message="AssertionError: simulated intermittent failure">AssertionError: simulated intermittent failure</failure>
    </testcase>
    <testcase classname="test_demo" name="test_skipped" time="0.001">
      <skipped type="pytest.skip" message="not applicable">test_demo.py:10: not applicable</skipped>
    </testcase>
  </testsuite>
</testsuites>"""

def test_ingest_pytest_xunit2_reports_detects_same_commit_flake(project, tmp_path):
    for run_id, report in (("pass", PYTEST_PASSING), ("fail", PYTEST_FAILING)):
        junit = tmp_path / f"{run_id}.xml"
        junit.write_text(report)
        result = project.cli("ingest", str(junit), "--commit", "abc", "--run-id", run_id)
        assert result.returncode == 0, result.stderr
        assert "Added 3 results" in result.stdout

    result = project.cli("flaky", "--format", "json", "--all")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert [t["test"] for t in report["flaky"]] == ["test_demo::test_intermittent"]
    assert "same commit" in report["flaky"][0]["evidence"][0]
