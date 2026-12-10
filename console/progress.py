"""Progress reporting from synchronous factory/creator code running in a
thread into the async controller, via a context variable.

The controller sets a callback (a thread-safe queue's `put`) before calling
the factory in a worker thread (`asyncio.to_thread` copies the context);
long-running setup code calls `emit_progress("...")` and the controller
yields those as ProgressMessage events while the build is in flight.
"""
from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar

_progress_cb: ContextVar[Callable[[str], None] | None] = ContextVar(
    "coding_agent_progress_cb", default=None)


def set_progress_callback(cb: Callable[[str], None] | None):
    return _progress_cb.set(cb)


def reset_progress_callback(token) -> None:
    _progress_cb.reset(token)


def emit_progress(message: str) -> None:
    cb = _progress_cb.get()
    if cb is not None:
        cb(message)
