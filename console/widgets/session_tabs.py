"""Session tab strip (OpenCode-style): one label per open thread + a '+' tab.

Tabs are views over persisted sessions; clicking switches via the app's
existing session-switch flow (holder swap + checkpoint replay). The strip
itself holds no state beyond what the app hands it via `refresh_tabs`.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Static

_MAX_LABEL = 24


def _truncate(label: str) -> str:
    label = " ".join(str(label).split())
    return label if len(label) <= _MAX_LABEL else label[: _MAX_LABEL - 1] + "…"


class SessionTabs(Horizontal):
    def __init__(self, tabs=(), active_id=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._tabs: list[tuple[str, str]] = list(tabs)
        self._active = active_id
        self._ready = False
        self._gen = 0

    def compose(self) -> ComposeResult:
        yield from self._labels()

    def on_mount(self) -> None:
        self._ready = True

    def _labels(self):
        for thread_id, label in self._tabs:
            classes = "session-tab"
            if thread_id == self._active:
                classes += " session-tab-active"
            yield Static(_truncate(label), id=f"tab-{thread_id}", classes=classes)
        yield Static("+", id="tab-new", classes="session-tab-new")

    def refresh_tabs(self, tabs, active_id) -> None:
        self._tabs = list(tabs)
        self._active = active_id
        if not self._ready:
            return  # compose() will render the stored tabs on mount
        self._gen += 1
        self.run_worker(self._rebuild(self._gen), exclusive=False, name="session-tabs")

    async def _rebuild(self, gen: int) -> None:
        await self.remove_children()
        if gen != self._gen:
            return  # superseded by a newer refresh
        await self.mount_all(list(self._labels()))

    def on_click(self, event) -> None:
        cid = getattr(event.control, "id", "") or ""
        if cid == "tab-new":
            self.app._new_session()
            event.stop()
        elif cid.startswith("tab-"):
            self.app._switch_session(cid[len("tab-"):])
            event.stop()
