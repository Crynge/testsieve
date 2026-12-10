import pytest

pytest.importorskip("xdist")

import json


def test_xdist_record_merges(project):
    r = project.pytest("--testsieve-record", "-n", "2")
    assert r.returncode == 0, r.stdout + r.stderr
    data = json.loads((project.root / ".testsieve/map.json").read_text())
    assert len(data["tests"]) == 5, data["tests"].keys()
    assert not list((project.root / ".testsieve").glob("map.part-*"))
    project.write("pkg/text.py", "def shout(s):\n    return s.upper() + '?!'\n")
    r = project.pytest("--testsieve-select", "HEAD", "-n", "2", "--testsieve-history")
    assert "2 passed" in r.stdout and "ran 2 of 5 tests affected by 1 changed file" in r.stdout, r.stdout
    hist = (project.root / ".testsieve/history.jsonl").read_text().splitlines()
    assert len(hist) == 2, hist
