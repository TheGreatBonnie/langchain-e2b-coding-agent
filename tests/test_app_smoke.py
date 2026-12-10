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
    app = OperatorConsole(_factory, env={
        "E2B_API_KEY": "e", "NEBIUS_API_KEY": "k",
        "NEBIUS_MODEL": "m", "NEBIUS_BASE_URL": "https://x/v1",
    })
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
    app = OperatorConsole(lambda t: ScriptedRunner([]), env={
        "E2B_API_KEY": "e", "NEBIUS_API_KEY": "k",
        "NEBIUS_MODEL": "m", "NEBIUS_BASE_URL": "https://x/v1",
    })
    async with app.run_test() as pilot:
        app.query_one("#input").value = "x"
        await pilot.press("ctrl+enter")
        await pilot.press("ctrl+c")
        await pilot.pause()
        assert app.controller.status in (AgentStatus.IDLE, AgentStatus.FINISHED)


# --- Final fix wave ---

ENV_FULL = {
    "E2B_API_KEY": "e",
    "NEBIUS_API_KEY": "k",
    "NEBIUS_MODEL": "deepseek-ai/DeepSeek-V4-Pro-0813",
    "NEBIUS_BASE_URL": "https://api.tokenfactory.uk-south1.nebius.com/v1",
}


def _static_texts(app):
    from textual.widgets import Static
    texts = []
    try:
        widgets = list(app.screen.query(Static))
    except Exception:
        widgets = list(app.query(Static))
    for w in widgets:
        for attr in ("renderable", "_renderable", "content", "_content"):
            val = getattr(w, attr, None)
            if val is not None:
                texts.append(str(val))
                break
    return texts


class _NestedApprovalRunner:
    def __init__(self):
        self.resumes = []

    async def stream(self):
        yield AgentStarted("s", "t", "m")
        yield ApprovalRequested("i1", [{"name": "execute", "args": {"command": "ls"}}], [])

    async def resume(self, decision):
        self.resumes.append(decision)
        if len(self.resumes) == 1:
            yield ApprovalRequested("i2", [{"name": "execute", "args": {"command": "pwd"}}], [])
        else:
            yield AgentFinished("done")

    async def cancel(self):
        pass


@pytest.mark.asyncio
async def test_nested_approvals_are_pumped_recursively():
    runner = _NestedApprovalRunner()
    app = OperatorConsole(lambda t: runner, env=ENV_FULL)
    async with app.run_test() as pilot:
        app.query_one("#input").value = "do nested thing"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        await pilot.pause()
        assert isinstance(app.screen, ApprovalScreen), f"screen={app.screen!r} status={app.controller.status}"
        await pilot.press("a")
        await pilot.pause()
        await pilot.pause()
        assert isinstance(app.screen, ApprovalScreen), f"screen={app.screen!r} status={app.controller.status} resumes={runner.resumes}"
        await pilot.press("a")
        await pilot.pause()
        await pilot.pause()
        assert len(runner.resumes) == 2
        assert app.controller.status == AgentStatus.FINISHED


@pytest.mark.asyncio
async def test_submit_blocked_when_nebius_missing():
    calls = []

    def factory(task):
        calls.append(task)
        from console.runner import ScriptedRunner
        return ScriptedRunner([])

    app = OperatorConsole(factory, env={"E2B_API_KEY": "e"})
    async with app.run_test() as pilot:
        app.query_one("#input").value = "hello task"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert app.controller.status == AgentStatus.IDLE
        assert calls == []


@pytest.mark.asyncio
async def test_busy_agent_error_does_not_clobber_running():
    from console.app import AgentEventMessage
    from console.events import AgentError
    from console.runner import ScriptedRunner
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_FULL)
    async with app.run_test() as pilot:
        app.controller.status = AgentStatus.RUNNING
        app._apply(AgentEventMessage(AgentError("busy")))
        await pilot.pause()
        assert app.controller.status == AgentStatus.RUNNING


@pytest.mark.asyncio
async def test_agent_error_applies_and_notifies():
    from console.app import AgentEventMessage
    from console.events import AgentError
    from console.runner import ScriptedRunner
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_FULL)
    async with app.run_test() as pilot:
        app._apply(AgentEventMessage(AgentError("kaput")))
        await pilot.pause()
        assert app.controller.status == AgentStatus.ERROR
        assert app.controller.last_error == "kaput"


@pytest.mark.asyncio
async def test_help_command_pushes_first_run_screen():
    from console.runner import ScriptedRunner
    from console.widgets.welcome import FirstRunScreen
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_FULL)
    async with app.run_test() as pilot:
        app.query_one("#input").value = "/help"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert isinstance(app.screen, FirstRunScreen)


@pytest.mark.asyncio
async def test_diff_command_activates_diff_tab():
    from textual.widgets import TabbedContent
    from console.runner import ScriptedRunner
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_FULL)
    async with app.run_test() as pilot:
        app.query_one("#input").value = "/diff"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert app.query_one(TabbedContent).active == "diff"


@pytest.mark.asyncio
async def test_demo_command_notifies_without_crash():
    from console.runner import ScriptedRunner
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_FULL)
    async with app.run_test() as pilot:
        before = app.controller.status
        app.query_one("#input").value = "/demo"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert app.controller.status == before


@pytest.mark.asyncio
async def test_quit_command_exits_app():
    from console.runner import ScriptedRunner
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_FULL)
    async with app.run_test() as pilot:
        app.query_one("#input").value = "/quit"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        # Textual sets _exit=True (bool) on exit and is_running flips off.
        # Verified manually: _exit is False before /quit, True after.
        assert app._exit is True


@pytest.mark.asyncio
async def test_initial_task_prefills_input():
    from console.runner import ScriptedRunner
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_FULL, initial_task="hello")
    async with app.run_test() as pilot:
        await pilot.pause()
        assert app.query_one("#input").value == "hello"


@pytest.mark.asyncio
async def test_app_applies_agent_started_sandbox_id():
    from console.app import AgentEventMessage
    from console.runner import ScriptedRunner
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_FULL)
    async with app.run_test() as pilot:
        app._apply(AgentEventMessage(AgentStarted("s", "t", "m", sandbox_id="sb-123")))
        await pilot.pause()
        assert app.sandbox_id == "sb-123"


@pytest.mark.asyncio
async def test_approval_modal_shows_write_and_edit_previews():
    write_req = ApprovalRequested("i1", [{"name": "write_file", "args": {
        "file_path": "/home/user/projects/a.py", "content": "UNIQUE_WRITE_CONTENT_123\nsecond line"}}], [])
    edit_req = ApprovalRequested("i2", [{"name": "edit_file", "args": {
        "file_path": "/home/user/projects/a.py",
        "old_string": "UNIQUE_OLD_STRING_456", "new_string": "UNIQUE_NEW_STRING_789"}}], [])

    class AppW(App):
        def on_mount(self): self.push_screen(ApprovalScreen(write_req))

    class AppE(App):
        def on_mount(self): self.push_screen(ApprovalScreen(edit_req))

    app_w = AppW()
    async with app_w.run_test() as pilot:
        await pilot.pause()
        texts = _static_texts(app_w)
        assert any("UNIQUE_WRITE_CONTENT_123" in t for t in texts), texts

    app_e = AppE()
    async with app_e.run_test() as pilot:
        await pilot.pause()
        texts = _static_texts(app_e)
        assert any("UNIQUE_OLD_STRING_456" in t for t in texts), texts
        assert any("UNIQUE_NEW_STRING_789" in t for t in texts), texts


@pytest.mark.asyncio
async def test_plain_enter_submits_task():
    """Plain Enter in the input box submits (Input.Submitted), like Ctrl+Enter."""
    app = OperatorConsole(_factory, env={
        "E2B_API_KEY": "e", "NEBIUS_API_KEY": "k",
        "NEBIUS_MODEL": "m", "NEBIUS_BASE_URL": "https://x/v1",
    })
    async with app.run_test() as pilot:
        app.query_one("#input").value = "run ls"
        await pilot.press("enter")
        await pilot.pause()
        assert app.controller.status in (AgentStatus.FINISHED, AgentStatus.RUNNING)
        assert app.query_one("#input").value == ""
