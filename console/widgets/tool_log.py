import time

from textual.widgets import DataTable

from console.events import ToolCallResult, ToolCallStarted
from console.render import TOOL_ICONS


class ToolLogPane(DataTable):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._started_ids: set[str] = set()
        self._started_at: dict[str, float] = {}

    def on_mount(self) -> None:
        # Explicit keys: Textual 8.2.8 update_cell locates columns by key, not label.
        self.add_columns(("", ""), ("Tool", "Tool"), ("Args", "Args"),
                         ("Status", "Status"), ("Elapsed", "Elapsed"))

    def upsert_started(self, e: ToolCallStarted) -> None:
        icon = TOOL_ICONS.get(e.name, "⚙️")
        if e.id and e.id in self._started_ids:
            # Early tool_call_chunk row exists: refresh with fuller args.
            try:
                self.update_cell(e.id, "Tool", e.name)
                self.update_cell(e.id, "Args", e.args_preview)
            except Exception:
                pass
            return
        if e.id:
            self._started_ids.add(e.id)
            self._started_at[e.id] = time.monotonic()
        self.add_row(icon, e.name, e.args_preview, "running", "", key=e.id or None)

    def upsert_result(self, e: ToolCallResult) -> None:
        if e.id:
            try:
                self.update_cell(e.id, "Status", "ok" if e.ok else f"failed({e.exit_code})")
            except Exception:
                pass
            started = self._started_at.pop(e.id, None)
            if started is not None:
                try:
                    self.update_cell(e.id, "Elapsed", f"{time.monotonic() - started:.1f}s")
                except Exception:
                    pass
