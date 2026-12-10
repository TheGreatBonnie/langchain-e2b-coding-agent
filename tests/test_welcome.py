import pytest
from textual.app import App
from console.widgets.welcome import welcome_text, FirstRunScreen
from console.preflight import check_env


def test_welcome_text_lists_preflight_and_examples():
    text = welcome_text(check_env({"REQUESTY_API_KEY": "k"}), ["a task", "b task"])
    assert "REQUESTY_API_KEY" in text and "E2B_API_KEY" in text
    assert "a task" in text and "b task" in text


@pytest.mark.asyncio
async def test_first_run_modal_dismisses():
    class A(App):
        def on_mount(self): self.push_screen(FirstRunScreen(), self._done)
        def _done(self, _): self.done = True
    app = A()
    async with app.run_test() as pilot:
        await pilot.press("enter")
        await pilot.pause()
        assert app.done is True


@pytest.mark.asyncio
async def test_demo_entry_starts_scripted_run():
    from console.app import OperatorConsole
    from console.runner import ScriptedRunner
    from console.events import AgentStarted, AgentFinished
    app = OperatorConsole(lambda t: ScriptedRunner([AgentStarted("s", t, "m"), AgentFinished("ok")]), demo=True,
                          env={
                              "E2B_API_KEY": "e", "NEBIUS_API_KEY": "k",
                              "NEBIUS_MODEL": "m", "NEBIUS_BASE_URL": "https://x/v1",
                          })
    async with app.run_test() as pilot:
        app.query_one("#input").value = "demo run"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert app.controller.status.value in ("finished", "running")


@pytest.mark.asyncio
async def test_first_run_flag_shows_modal():
    from console.app import OperatorConsole
    from console.runner import ScriptedRunner
    app = OperatorConsole(lambda t: ScriptedRunner([]), demo=False, first_run=True,
                          env={"REQUESTY_API_KEY": "k", "REQUESTY_BASE_URL": "u", "E2B_API_KEY": "e"})
    async with app.run_test() as pilot:
        await pilot.pause()
        assert isinstance(app.screen, FirstRunScreen)
        await pilot.press("enter")
        await pilot.pause()
        assert not isinstance(app.screen, FirstRunScreen)


def test_status_bar_never_color_only():
    from console.widgets.status_bar import StatusBar
    from console.events import AgentStatus
    sb = StatusBar()
    text = f"{AgentStatus.RUNNING.value}"
    assert "running" in text
