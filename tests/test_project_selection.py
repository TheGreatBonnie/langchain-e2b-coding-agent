# tests/test_project_selection.py
"""Per-project upload selection: only the chosen subtree reaches the sandbox."""
import pytest

from console.app import OperatorConsole
from console.events import AgentFinished, AgentStarted, AgentStatus
from console.models import ProjectSelection
from console.runner import ScriptedRunner
from console.widgets.home import HomeScreen
from console.widgets.project_select import ProjectSelectScreen

ENV = {
    "E2B_API_KEY": "e", "NEBIUS_API_KEY": "k",
    "NEBIUS_MODEL": "m", "NEBIUS_BASE_URL": "https://x/v1",
}
NAMES = ["calc", "hn-pipeline", "pipeline", "weather-cli"]


def _factory(task):
    return ScriptedRunner([AgentStarted("s", task, "m"), AgentFinished("done")])


def _live_nebius_store():
    import tempfile
    from pathlib import Path
    from console.models import ConnectionRecord
    from console.session_store import SessionStore
    store = SessionStore(Path(tempfile.mkdtemp()) / "sessions.db")
    store.save_connection(ConnectionRecord(
        "nebius", "Nebius Token Factory", "builtin",
        "https://api.tokenfactory.uk-south1.nebius.com/v1", "k"))
    store.replace_discovered("nebius", {
        "deepseek-pro": "https://api.tokenfactory.uk-south1.nebius.com/v1",
        "deepseek-flash": "https://api.tokenfactory.us-north1.nebius.com/v1",
    })
    return store


SEEDED_STORE = _live_nebius_store()


@pytest.mark.asyncio
async def test_home_project_picker_stays_on_home():
    holder = ProjectSelection()
    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE, start_home=True,
                          project_selection=holder, project_names=NAMES)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input").text = "/project"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert isinstance(app.screen, ProjectSelectScreen)
        # highlighted starts at first (calc); down x3 -> weather-cli
        await pilot.press("down", "down", "down")
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, HomeScreen)
        assert holder.name == "weather-cli"


@pytest.mark.asyncio
async def test_task_on_home_without_project_runs_against_empty_sandbox():
    """No /project selection: task runs anyway (empty projects/ in sandbox)."""
    holder = ProjectSelection()
    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE, start_home=True,
                          project_selection=holder, project_names=NAMES)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input").text = "fix the bug"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        await pilot.pause()
        assert holder.name is None
        assert not isinstance(app.screen, HomeScreen)
        assert app.controller.status == AgentStatus.FINISHED


@pytest.mark.asyncio
async def test_project_locked_after_sandbox_created():
    holder = ProjectSelection(name="calc", locked=True)
    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE, start_home=True,
                          project_selection=holder, project_names=NAMES)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input").text = "/project weather-cli"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert isinstance(app.screen, HomeScreen)
        assert holder.name == "calc"


def test_main_rejects_unknown_project(monkeypatch):
    import sys
    import console.__main__ as entry

    monkeypatch.setattr(sys, "argv", ["console", "--project", "nope", "--demo"])
    with pytest.raises(SystemExit) as exc:
        entry.main()
    assert exc.value.code == 2


def test_work_root_defaults_to_cwd(tmp_path):
    from console.__main__ import _work_root
    assert _work_root(None, tmp_path / "repo", cwd=tmp_path) == tmp_path


def test_work_root_project_subtree(tmp_path):
    from console.__main__ import _work_root
    assert _work_root("calc", tmp_path, cwd=tmp_path / "elsewhere") ==         tmp_path / "projects" / "calc"
