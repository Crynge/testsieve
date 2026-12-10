from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class Project:
    """A tiny git repository with a package and tests, for end-to-end runs."""

    def __init__(self, root: Path):
        self.root = root

    def write(self, rel: str, text: str) -> None:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text).lstrip())

    def commit(self, msg: str = "change") -> None:
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", msg)

    def pytest(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
        import os

        e = {**os.environ, **(env or {})}
        e["PYTHONDONTWRITEBYTECODE"] = "1"  # edits within the same second must not reuse stale .pyc files
        e.pop("GITHUB_RUN_ID", None)
        e.pop("PYTEST_ADDOPTS", None)
        return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args], cwd=self.root, capture_output=True, text=True, env=e)

    def cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", "testsieve", *args], cwd=self.root, capture_output=True, text=True)


@pytest.fixture
def project(tmp_path: Path) -> Project:
    root = tmp_path / "proj"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "T")
    p = Project(root)
    p.write("pyproject.toml", """
        [tool.pytest.ini_options]
        pythonpath = ["."]
        testpaths = ["tests"]
    """)
    p.write(".gitignore", ".testsieve/\n__pycache__/\n")
    p.write("README.md", "# demo\n")
    p.write("pkg/__init__.py", "")
    p.write("pkg/calc.py", """
        def add(a, b):
            return a + b

        def mul(a, b):
            return a * b
    """)
    p.write("pkg/text.py", """
        def shout(s):
            return s.upper() + "!"
    """)
    p.write("pkg/limits.py", "LIMIT = 10\n")
    p.write("pkg/unused.py", "def nothing():\n    return None\n")
    p.write("tests/test_calc.py", """
        from pkg.calc import add, mul

        def test_add():
            assert add(1, 2) == 3

        def test_mul():
            assert mul(2, 3) == 6
    """)
    p.write("tests/test_text.py", """
        import pytest
        from pkg.text import shout

        @pytest.mark.parametrize("word", ["hi", "yo"])
        def test_shout(word):
            assert shout(word).endswith("!")
    """)
    p.write("tests/test_limits.py", """
        from pkg.limits import LIMIT

        def test_limit_is_positive():
            assert LIMIT > 0
    """)
    p.commit("initial")
    return p
