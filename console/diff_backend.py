"""Backend proxy that emits unified diffs for file tool operations."""
from __future__ import annotations
import difflib
from typing import Callable

from console.events import DiffProduced


def _make_diff(path: str, old: str, new: str) -> tuple[str, int, int]:
    old_lines = old.splitlines(keepends=True)
    new_lines = new.splitlines(keepends=True)
    diff = list(difflib.unified_diff(old_lines, new_lines, fromfile=path, tofile=path))
    added = sum(1 for line in diff if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in diff if line.startswith("-") and not line.startswith("---"))
    return "".join(diff), added, removed


class DiffTrackingBackend:
    """Wraps a deepagents backend; caches reads and emits diffs on writes/edits."""

    def __init__(self, inner: object, on_diff: Callable[[DiffProduced], None]):
        self._inner = inner
        self._on_diff = on_diff
        self._cache: dict[str, str] = {}

    def __getattr__(self, name):  # proxy everything else (execute, glob, grep, ...)
        return getattr(self._inner, name)

    async def aread(self, file_path: str, offset: int = 0, limit: int = 2000):
        result = await self._inner.aread(file_path, offset=offset, limit=limit)
        text = getattr(result, "text", None)
        if isinstance(text, str):
            self._cache[file_path] = text
        return result

    def _emit(self, path: str, old: str, new: str) -> None:
        try:
            diff, added, removed = _make_diff(path, old, new)
            self._on_diff(DiffProduced(path=path, unified_diff=diff, added=added, removed=removed))
        except Exception:
            pass  # diff failures are non-fatal

    async def awrite(self, file_path: str, content: str):
        old = self._cache.get(file_path, "")
        self._emit(file_path, old, content)
        self._cache[file_path] = content
        return await self._inner.awrite(file_path, content)

    async def aedit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False):
        old = self._cache.get(file_path, "")
        new = old.replace(old_string, new_string) if isinstance(old, str) else old
        self._emit(file_path, old, new)
        if isinstance(old, str):
            self._cache[file_path] = new
        return await self._inner.aedit(file_path, old_string, new_string, replace_all=replace_all)
