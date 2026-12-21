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


def test_creator_uploads_only_selected_project(monkeypatch):
    """_default_sandbox_creator uploads config + only projects/<selected>/."""
    import sys
    import types

    import console.__main__ as entry

    uploaded = []

    class FakeSandbox:
        sandbox_id = "sb-fake"
        class commands:
            @staticmethod
            def run(_cmd): return None
        @staticmethod
        def create(timeout=None): return FakeSandbox()

    class FakeBackend:
        def __init__(self, sandbox=None, workdir=None): pass
        def upload_files(self, files): uploaded.extend(files); return []

    fake_e2b = types.ModuleType("e2b")
    fake_e2b.Sandbox = FakeSandbox
    fake_pkg = types.ModuleType("langchain_e2b")
    fake_pkg.E2BSandbox = FakeBackend
    monkeypatch.setitem(sys.modules, "e2b", fake_e2b)
    monkeypatch.setitem(sys.modules, "langchain_e2b", fake_pkg)

    holder = ProjectSelection(name="calc")
    entry._default_sandbox_creator(project_selection=holder)

    project_uploads = [p for p, _ in uploaded if p.startswith("/home/user/projects/")]
    assert project_uploads and all(p.startswith("/home/user/projects/calc/") for p in project_uploads)
    assert holder.locked is True


def test_creator_with_no_selection_creates_empty_projects_dir(monkeypatch):
    """No selection: config uploads, projects/ created empty (scratch start)."""
    import sys
    import types

    import console.__main__ as entry

    uploaded = []
    commands = []

    class FakeSandbox:
        sandbox_id = "sb-fake"
        class commands:
            @staticmethod
            def run(cmd): commands.append(cmd); return None
        @staticmethod
        def create(timeout=None): return FakeSandbox()

    class FakeBackend:
        def __init__(self, sandbox=None, workdir=None): pass
        def upload_files(self, files): uploaded.extend(files); return []

    fake_e2b = types.ModuleType("e2b")
    fake_e2b.Sandbox = FakeSandbox
    fake_pkg = types.ModuleType("langchain_e2b")
    fake_pkg.E2BSandbox = FakeBackend
    monkeypatch.setitem(sys.modules, "e2b", fake_e2b)
    monkeypatch.setitem(sys.modules, "langchain_e2b", fake_pkg)

    holder = ProjectSelection()  # no name selected
    entry._default_sandbox_creator(project_selection=holder)

    assert not [p for p, _ in uploaded if p.startswith("/home/user/projects/")]
    assert any(p == "/home/user/.coding-agent-upload.tar.gz" for p, _ in uploaded)
    assert any("mkdir -p /home/user/projects" in c for c in commands)
    assert holder.locked is True


def test_main_rejects_unknown_project(monkeypatch):
    import sys
    import console.__main__ as entry

    monkeypatch.setattr(sys, "argv", ["console", "--project", "nope", "--demo"])
    with pytest.raises(SystemExit) as exc:
        entry.main()
    assert exc.value.code == 2


def _fake_e2b_modules(monkeypatch):
    import sys
    import types

    class FakeSandbox:
        sandbox_id = "sb-fake"
        class commands:
            @staticmethod
            def run(_cmd): return None
        @staticmethod
        def create(timeout=None): return FakeSandbox()

    class FakeBackend:
        def __init__(self, sandbox=None, workdir=None): pass
        def upload_files(self, files): return []

    fake_e2b = types.ModuleType("e2b")
    fake_e2b.Sandbox = FakeSandbox
    fake_pkg = types.ModuleType("langchain_e2b")
    fake_pkg.E2BSandbox = FakeBackend
    monkeypatch.setitem(sys.modules, "e2b", fake_e2b)
    monkeypatch.setitem(sys.modules, "langchain_e2b", fake_pkg)


def test_creator_progress_only_for_selected_project(monkeypatch):
    """Progress lines emit only when a project is selected (project execution)."""
    import console.__main__ as entry
    from console.progress import reset_progress_callback, set_progress_callback

    _fake_e2b_modules(monkeypatch)
    seen: list[str] = []
    token = set_progress_callback(seen.append)
    try:
        entry._default_sandbox_creator(project_selection=ProjectSelection(name="calc"))
        assert "Creating sandbox…" in seen
        assert any("calc" in m for m in seen)
        seen.clear()
        entry._default_sandbox_creator(project_selection=ProjectSelection())
        assert seen == []
    finally:
        reset_progress_callback(token)
