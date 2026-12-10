import importlib
import sys

import pytest
from conftest import git

from testsieve import gitutil
from testsieve.tracer import FileTracer


@pytest.mark.parametrize("backend", ["monitoring", "settrace"])
def test_tracer_records_project_files_only(tmp_path, monkeypatch, backend):
    if backend == "settrace":
        monkeypatch.delattr(sys, "monitoring", raising=False)
    elif not hasattr(sys, "monitoring"):
        pytest.skip("sys.monitoring needs Python 3.12+")
    (tmp_path / "mod_a.py").write_text("def f():\n    import json\n    return json.dumps(g())\n\nfrom mod_b import g\n")
    (tmp_path / "mod_b.py").write_text("def g():\n    return 1\n")
    (tmp_path / "mod_c.py").write_text("def h():\n    return 2\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    for m in ("mod_a", "mod_b", "mod_c"):
        sys.modules.pop(m, None)
    mod_a = importlib.import_module("mod_a")
    importlib.import_module("mod_c")
    tracer = FileTracer(tmp_path)
    try:
        with tracer:
            mod_a.f()
        assert tracer.stop() == {"mod_a.py", "mod_b.py"}
        # A second window starts clean and sees code again even though it already reported once.
        with tracer:
            mod_a.f()
        assert tracer.stop() == {"mod_a.py", "mod_b.py"}
    finally:
        tracer.close()


def test_changed_files_include_renames_and_untracked(project):
    root = project.root
    git(root, "checkout", "-q", "-b", "feature")
    git(root, "mv", "pkg/text.py", "pkg/words.py")
    project.write("pkg/calc.py", "def add(a, b):\n    return b + a\n\ndef mul(a, b):\n    return a * b\n")
    project.commit("rename and edit")
    project.write("pkg/new.py", "X = 1\n")
    project.write("pkg/limits.py", "LIMIT = 11\n")
    changed = gitutil.changed_files(root, "main")
    assert set(changed) == {"pkg/text.py", "pkg/words.py", "pkg/calc.py", "pkg/new.py", "pkg/limits.py"}
    committed = gitutil.changed_files(root, "main", include_uncommitted=False)
    assert set(committed) == {"pkg/text.py", "pkg/words.py", "pkg/calc.py"}


def test_code_state_tracks_local_changes(project):
    clean = gitutil.code_state(project.root)
    assert clean == gitutil.head_sha(project.root)
    project.write("pkg/calc.py", "# edited\n")
    dirty = gitutil.code_state(project.root)
    assert dirty.startswith(clean + "+")
    assert gitutil.code_state(project.root) == dirty
    project.write("pkg/calc.py", "# edited again\n")
    assert gitutil.code_state(project.root) != dirty
