from testsieve.config import Config, load_config, matches
from testsieve.impact import ImpactMap


def build() -> ImpactMap:
    m = ImpactMap()
    m.record("tests/test_a.py::test_one", "tests/test_a.py", {"src/a.py", "src/util.py"}, 1.0)
    m.record("tests/test_a.py::test_two", "tests/test_a.py", {"src/a.py"}, 2.0)
    m.record("tests/test_b.py::test_b", "tests/test_b.py", {"src/b.py", "src/util.py"}, 4.0)
    return m


def test_selects_tests_that_touch_a_changed_file():
    sel = build().select(["src/a.py"])
    assert not sel.run_all
    assert sel.tests == ["tests/test_a.py::test_one", "tests/test_a.py::test_two"]
    assert sel.seconds_saved == 4.0
    assert sel.because == {"src/a.py": sel.tests}


def test_shared_dependency_selects_both():
    assert len(build().select(["src/util.py"]).tests) == 2


def test_changed_and_new_test_files_run_whole():
    sel = build().select(["tests/test_b.py", "tests/test_new.py"])
    assert sel.test_files == ["tests/test_b.py", "tests/test_new.py"]
    assert sel.tests == ["tests/test_b.py::test_b"]
    assert sel.pytest_args() == ["tests/test_b.py", "tests/test_new.py"]


def test_run_all_and_ignore_patterns():
    m = build()
    assert m.select(["conftest.py"]).run_all
    assert m.select(["tests/conftest.py"]).run_all
    assert m.select(["requirements-dev.txt"]).run_all
    sel = m.select(["README.md", "docs/guide.md"])
    assert not sel.run_all and sel.tests == [] and sel.ignored == ["README.md", "docs/guide.md"]
    assert sel.reason == "no test touches the changed files"


def test_unknown_files_run_everything_unless_configured():
    m = build()
    sel = m.select(["src/data/schema.json"])
    assert sel.run_all and "schema.json" in sel.reason
    sel = m.select(["src/data/schema.json"], Config(unknown="skip"))
    assert not sel.run_all and sel.unknown == ["src/data/schema.json"]


def test_untested_python_files_need_no_tests():
    sel = build().select(["src/orphan.py"])
    assert not sel.run_all and sel.tests == [] and sel.untested == ["src/orphan.py"]


def test_empty_map_runs_everything_and_always_run():
    assert ImpactMap().select(["src/a.py"]).run_all
    sel = build().select(["src/b.py"], Config(always_run=["tests/test_a.py::test_two"]))
    assert sel.tests == ["tests/test_a.py::test_two", "tests/test_b.py::test_b"]


def test_roundtrip_and_prune(tmp_path):
    m = build()
    m.commit = "abc"
    path = tmp_path / "map.json"
    m.save(path)
    loaded = ImpactMap.load(path)
    assert loaded.commit == "abc"
    assert loaded.tests["tests/test_b.py::test_b"].deps == {"src/b.py", "src/util.py", "tests/test_b.py"}
    assert loaded.covering("src/util.py") == ["tests/test_a.py::test_one", "tests/test_b.py::test_b"]
    assert loaded.prune({"tests/test_b.py::test_b"}) == 2
    assert loaded.covering("src/a.py") == []


def test_config_from_pyproject(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[tool.testsieve]\nunknown = "skip"\nextra_run_all_on = ["settings/*.yaml"]\nmin_runs = 5\n')
    cfg = load_config(tmp_path)
    assert cfg.unknown == "skip" and cfg.min_runs == 5
    assert matches("settings/prod.yaml", cfg.run_all_on)
    assert matches("pyproject.toml", cfg.run_all_on)
    assert not matches("src/pyproject_helper.py", cfg.run_all_on)
