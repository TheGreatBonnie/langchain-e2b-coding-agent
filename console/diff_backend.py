"""Backend proxy that emits unified diffs for file tool operations."""
from __future__ import annotations
import difflib
import logging
from typing import Callable

from console.events import DiffProduced

logger = logging.getLogger(__name__)


def _make_diff(path: str, old: str, new: str) -> tuple[str, int, int]:
    old_lines = old.splitlines(keepends=True)
    new_lines = new.splitlines(keepends=True)
    diff = list(difflib.unified_diff(old_lines, new_lines, fromfile=path, tofile=path))
    added = 0
    removed = 0
    for idx, line in enumerate(diff):
        # Only the first two lines (---/+++ headers) are headers, by position.
        # Content lines starting with "++"/"--" render as "+++..."/"---..."
        # later in the diff and must still be counted.
        if idx == 0 and line.startswith("---"):
            continue
        if idx == 1 and line.startswith("+++"):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return "".join(diff), added, removed


class DiffTrackingBackend:
    """Wraps a deepagents backend; caches reads and emits diffs on writes/edits."""

    def __init__(self, inner: object, on_diff: Callable[[DiffProduced], None]):
        self._inner = inner
        self._on_diff = on_diff
        self._cache: dict[str, str] = {}

    def __getattr__(self, name):
        if name == "_inner":
            raise AttributeError(name)
        if name == "default":  # CompositeBackend shape expected by middleware
            return getattr(self._inner, "default", self._inner)
        if name == "routes":
            return getattr(self._inner, "routes", {})
        if name == "artifacts_root":
            return getattr(self._inner, "artifacts_root", "/")
        return getattr(self._inner, name)

    async def aread(self, file_path: str, offset: int = 0, limit: int = 2000):
        result = await self._inner.aread(file_path, offset=offset, limit=limit)
        text = getattr(result, "text", None)
        if isinstance(text, str) and offset == 0 and (limit is None or len(text.splitlines()) < limit):
            self._cache[file_path] = text
        else:
            # Partial/truncated (or non-text) read: never cache a slice as
            # if it were the whole file; drop any prior entry instead.
            self._cache.pop(file_path, None)
        return result

    def _emit(self, path: str, old: str, new: str) -> None:
        if old == new:
            return  # no-op: nothing to emit
        try:
            diff, added, removed = _make_diff(path, old, new)
            self._on_diff(DiffProduced(path=path, unified_diff=diff, added=added, removed=removed))
        except Exception:
            logger.exception("failed to compute diff for %s", path)
            # diff failures are non-fatal

    async def awrite(self, file_path: str, content: str):
        old = self._cache.get(file_path, "")
        result = await self._inner.awrite(file_path, content)
        if getattr(result, "error", None):  # failed write: no diff, no cache update
            return result
        # Only emit + update cache after the inner operation succeeds.
        self._emit(file_path, old, content)
        self._cache[file_path] = content
        return result

    async def aedit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False):
        old = self._cache.get(file_path, "")
        if isinstance(old, str):
            new = old.replace(old_string, new_string) if replace_all else old.replace(old_string, new_string, 1)
        else:
            new = old
        result = await self._inner.aedit(file_path, old_string, new_string, replace_all=replace_all)
        if getattr(result, "error", None):  # failed edit: no diff, no cache update
            return result
        # Only emit + update cache after the inner operation succeeds.
        self._emit(file_path, old, new)
        if isinstance(old, str):
            self._cache[file_path] = new
        return result


# FilesystemMiddleware hides the `execute` tool from the model unless the
# backend passes isinstance(..., SandboxBackendProtocol) via
# supports_execution(). This proxy delegates everything via __getattr__ but
# does not inherit the protocol, so register it as a virtual subclass —
# without this the live agent silently has no shell tool at all. (Permission
# rules are deliberately NOT used on subagent specs: FilesystemMiddleware
# rejects permissions combined with execution backends, and composite route
# scoping would strip absolute E2B paths before delegating.)
try:
    from deepagents.backends.protocol import SandboxBackendProtocol as _SandboxProtocol

    _SandboxProtocol.register(DiffTrackingBackend)
except Exception:  # noqa: BLE001 - protocol shape changed; tests will catch it
    pass
