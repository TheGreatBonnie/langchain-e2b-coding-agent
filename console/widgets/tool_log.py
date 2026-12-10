from textual.widgets import DataTable
from console.events import ToolCallResult, ToolCallStarted
from console.render import TOOL_ICONS


class ToolLogPane(DataTable):
    def on_mount(self) -> None:
        # Explicit keys: Textual 8.2.8 update_cell locates columns by key, not label.
        self.add_columns(("", ""), ("Tool", "Tool"), ("Args", "Args"), ("Status", "Status"))

    def upsert_started(self, e: ToolCallStarted) -> None:
        self.add_row(TOOL_ICONS.get(e.name, "⚙️"), e.name, e.args_preview, "running", key=e.id)

    def upsert_result(self, e: ToolCallResult) -> None:
        if e.id:
            try:
                self.update_cell(e.id, "Status", "ok" if e.ok else f"failed({e.exit_code})")
            except Exception:
                pass
