# tests/test_app_smoke.py
import pytest
from textual.app import App, ComposeResult
from console.widgets.tool_log import ToolLogPane
from console.widgets.plan import PlanPane
from console.widgets.diff_pane import DiffPane
from console.events import ToolCallStarted, ToolCallResult, DiffProduced


class Harness(App):
    def compose(self) -> ComposeResult:
        yield ToolLogPane()
        yield PlanPane()
        yield DiffPane()


@pytest.mark.asyncio
async def test_tool_log_pane_upserts_rows():
    app = Harness()
    async with app.run_test() as pilot:
        pane = app.query_one(ToolLogPane)
        pane.upsert_started(ToolCallStarted("c1", "execute", "pytest"))
        pane.upsert_result(ToolCallResult("c1", True, exit_code=0))
        assert pane.row_count == 1


@pytest.mark.asyncio
async def test_plan_and_diff_panes_render():
    app = Harness()
    async with app.run_test() as pilot:
        app.query_one(PlanPane).render_todos([{"content": "step", "status": "in_progress"}])
        app.query_one(DiffPane).add_diff(DiffProduced("/p/a.py", "-a\n+b\n", 1, 1))
        assert app.query_one(PlanPane).root.children
