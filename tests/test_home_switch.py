# tests/test_home_switch.py
"""Home-as-root via switch_screen: start_home gates the home screen."""
import pytest

from console.app import ConsoleScreen, OperatorConsole
from console.events import AgentFinished, AgentStarted, AgentStatus
from console.runner import ScriptedRunner
from console.widgets.home import HomeScreen

ENV = {
    "E2B_API_KEY": "e", "NEBIUS_API_KEY": "k",
    "NEBIUS_MODEL": "m", "NEBIUS_BASE_URL": "https://x/v1",
}


def _factory(task):
    return ScriptedRunner([
        AgentStarted("s", task, "m"),
        AgentFinished("done"),
    ])


@pytest.mark.asyncio
async def test_start_home_shows_home_first():
    app = OperatorConsole(_factory, env=ENV, start_home=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, HomeScreen)
        assert app.screen.query_one("#home-input") is not None
        assert len(app.query("#input")) == 0  # main screen not mounted yet


@pytest.mark.asyncio
async def test_home_submit_switches_to_main_and_runs():
    app = OperatorConsole(_factory, env=ENV, start_home=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input").value = "run ls"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        assert isinstance(app.screen, ConsoleScreen)
        assert app.controller.status == AgentStatus.FINISHED


@pytest.mark.asyncio
async def test_home_escape_lands_on_main_idle():
    app = OperatorConsole(_factory, env=ENV, start_home=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        assert isinstance(app.screen, ConsoleScreen)
        assert app.controller.status == AgentStatus.IDLE
        assert app.query_one("#input") is not None


@pytest.mark.asyncio
async def test_initial_task_skips_home():
    app = OperatorConsole(_factory, env=ENV, start_home=True, initial_task="hello")
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert not isinstance(app.screen, HomeScreen)
        assert app.query_one("#input").value == "hello"


@pytest.mark.asyncio
async def test_default_no_home_legacy_main_screen():
    app = OperatorConsole(_factory, env=ENV)
    async with app.run_test(size=(120, 40)) as pilot:
        assert not isinstance(app.screen, HomeScreen)
        assert app.query_one("#input") is not None


@pytest.mark.asyncio
async def test_default_cli_task_does_not_skip_home():
    """Regression: `python -m console` with no task must show home, even
    though __main__ prefills the default explore task as initial_task."""
    app = OperatorConsole(
        _factory, env=ENV, start_home=True,
        initial_task="Explore the current codebase and suggest improvements",
        initial_task_explicit=False)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, HomeScreen)


def test_main_marks_initial_task_explicit_only_when_supplied(monkeypatch):
    import sys
    import console.__main__ as entry

    captured = {}

    class FakeConsole:
        def __init__(self, factory, **kwargs):
            captured.update(kwargs)

        def run(self):
            pass

    monkeypatch.setattr(entry, "OperatorConsole", FakeConsole)

    monkeypatch.setattr(sys, "argv", ["console", "--demo"])
    entry.main()
    assert captured["initial_task_explicit"] is False

    monkeypatch.setattr(sys, "argv", ["console", "--demo", "explicit task"])
    entry.main()
    assert captured["initial_task_explicit"] is True
    assert captured["initial_task"] == "explicit task"
