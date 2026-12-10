"""Small wrappers around git."""

from __future__ import annotations

import subprocess
from pathlib import Path


class GitError(RuntimeError):
    pass


def _git(cwd: str | Path, *args: str) -> str:
    try:
        out = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    except FileNotFoundError as e:
        raise GitError("git is not installed") from e
    except subprocess.CalledProcessError as e:
        raise GitError(f"git {' '.join(args)} failed: {e.stderr.strip() or e.stdout.strip()}") from e
    return out.stdout


def toplevel(cwd: str | Path = ".") -> Path | None:
    try:
        return Path(_git(cwd, "rev-parse", "--show-toplevel").strip())
    except GitError:
        return None


def head_sha(cwd: str | Path = ".") -> str | None:
    try:
        return _git(cwd, "rev-parse", "HEAD").strip()
    except GitError:
        return None


def merge_base(cwd: str | Path, base: str) -> str:
    try:
        return _git(cwd, "merge-base", base, "HEAD").strip()
    except GitError:
        # Shallow clones often lack the merge base: fall back to diffing against the ref itself.
        return _git(cwd, "rev-parse", base).strip()


def changed_files(cwd: str | Path, base: str, include_uncommitted: bool = True) -> list[str]:
    """Files changed between the merge base with ``base`` and the working tree (or HEAD).

    Renames list both the old and the new path, so tests that covered the old file still run.
    """
    mb = merge_base(cwd, base)
    args = ["diff", "--name-status", "-M", "--no-color", mb]
    if not include_uncommitted:
        args.append("HEAD")
    files: list[str] = []
    for line in _git(cwd, *args).splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            files.extend(parts[1:])
    if include_uncommitted:
        files.extend(_git(cwd, "ls-files", "--others", "--exclude-standard").splitlines())
    seen: dict[str, None] = {}
    for f in files:
        if f:
            seen.setdefault(f.strip(), None)
    return list(seen)


def code_state(cwd: str | Path = ".") -> str | None:
    """An id for the exact code under test: the HEAD commit, plus a hash of any uncommitted changes.

    Two runs share a code state only when they ran the same code, which is what flaky detection needs.
    """
    sha = head_sha(cwd)
    if sha is None:
        return None
    try:
        diff = _git(cwd, "diff", "HEAD", "--no-color", "--no-ext-diff")
        untracked = _git(cwd, "ls-files", "--others", "--exclude-standard").splitlines()
    except GitError:
        return sha
    untracked = [u for u in untracked if not u.startswith(".testsieve/")]
    if not diff and not untracked:
        return sha
    import hashlib

    h = hashlib.sha256(diff.encode())
    for u in sorted(untracked):
        p = Path(cwd) / u
        h.update(u.encode())
        if p.is_file():
            h.update(p.read_bytes())
    return f"{sha}+{h.hexdigest()[:10]}"
