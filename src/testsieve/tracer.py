"""Record which project files a piece of code runs.

On Python 3.12+ this uses ``sys.monitoring`` (PEP 669): each code object reports once per test and is then
disabled, so the overhead is close to zero. On 3.11 it falls back to ``sys.settrace`` with call events only.
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

_TOOL_NAME = "testsieve"


class FileTracer:
    def __init__(self, root: str | os.PathLike[str], exclude: tuple[str, ...] = ()):
        self.root = str(Path(root).resolve()) + os.sep
        self.exclude = tuple(str(Path(e).resolve()) for e in exclude)
        self._seen: set[str] = set()
        self._verdict: dict[str, str | None] = {}
        self._tool_id: int | None = None
        self._active = False

    # -- path filter -------------------------------------------------------------------------------------------
    def _relevant(self, filename: str) -> str | None:
        v = self._verdict.get(filename, False)
        if v is not False:
            return v  # type: ignore[return-value]
        result: str | None = None
        if filename and not filename.startswith("<"):
            full = os.path.realpath(filename)
            if full.startswith(self.root) and not any(full.startswith(e) for e in self.exclude):
                parts = full[len(self.root) :].split(os.sep)
                if not any(p in {".venv", "venv", "site-packages", "node_modules", ".tox", ".nox"} for p in parts):
                    result = full[len(self.root) :].replace(os.sep, "/")
        self._verdict[filename] = result
        return result

    # -- sys.monitoring (3.12+) --------------------------------------------------------------------------------
    def _on_start(self, code, offset):  # noqa: ARG002 - signature fixed by sys.monitoring
        rel = self._relevant(code.co_filename)
        if rel:
            self._seen.add(rel)
        return sys.monitoring.DISABLE

    # -- sys.settrace fallback ---------------------------------------------------------------------------------
    def _trace(self, frame, event, arg):  # noqa: ARG002
        if event == "call":
            rel = self._relevant(frame.f_code.co_filename)
            if rel:
                self._seen.add(rel)
        return None

    def start(self) -> None:
        if self._active:
            return
        self._seen = set()
        mon = getattr(sys, "monitoring", None)
        if mon is not None:
            if self._tool_id is None:
                for tid in (4, 3, 2, 1):  # 0 debugger, 1 coverage, 2 profiler, 5 optimizer: prefer free slots
                    if mon.get_tool(tid) is None:
                        mon.use_tool_id(tid, _TOOL_NAME)
                        self._tool_id = tid
                        break
            if self._tool_id is not None:
                mon.register_callback(self._tool_id, mon.events.PY_START, self._on_start)
                mon.set_events(self._tool_id, mon.events.PY_START)
                mon.restart_events()
                self._active = True
                return
        sys.settrace(self._trace)
        threading.settrace(self._trace)
        self._active = True

    def stop(self) -> set[str]:
        if not self._active:
            return set(self._seen)
        mon = getattr(sys, "monitoring", None)
        if mon is not None and self._tool_id is not None:
            mon.set_events(self._tool_id, 0)
            mon.register_callback(self._tool_id, mon.events.PY_START, None)
        else:
            sys.settrace(None)
            threading.settrace(None)  # type: ignore[arg-type]
        self._active = False
        return set(self._seen)

    def close(self) -> None:
        self.stop()
        mon = getattr(sys, "monitoring", None)
        if mon is not None and self._tool_id is not None:
            mon.free_tool_id(self._tool_id)
            self._tool_id = None

    def __enter__(self) -> FileTracer:
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()
