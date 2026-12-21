"""Session tabs: OpenCode-style tab bar over persisted sessions.

Tabs are views over SessionStore rows + the current thread; switching reuses
the /sessions pick flow (holder swap + checkpoint replay). One run at a time:
switching is blocked while a run is active.
"""
import pytest

from console.app import ConsoleScreen, OperatorConsole
from console.events import AgentFinished, AgentStarted
from console.runner import ScriptedRunner
from console.session_store import SessionStore
from test_chat_streaming import ENV, history_text


def _seed_checkpoint(store, thread_id, messages, todos=None):
    from langgraph.checkpoint.base import Checkpoint, CheckpointMetadata

    cfg = {"configurable": {"thread_id": thread_id, "checkpoint_ns": "", "checkpoint_id": "1"}}
    ckpt = Checkpoint(v=1, id="1", ts="2026-12-17T00:00:00Z",
                      channel_values={"messages": messages, "todos": todos or []},
                      channel_versions={}, versions_seen={}, updated_channels=[])
    meta = CheckpointMetadata(source="loop", step=0, writes={}, parents={})
    store.saver.put(cfg, ckpt, meta, {})


def _factory(req):
    task = req.task if hasattr(req, "task") else req
    return ScriptedRunner([AgentStarted("s", task, "m"), AgentFinished("done")])


def _two_session_app(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    store.create_or_update("thread-a", title="alpha task", sandbox_id="sb-a")
    store.create_or_update("thread-b", title="beta task", sandbox_id="sb-b")
    from console.models import ConnectionRecord
    store.save_connection(ConnectionRecord(
        "nebius", "Nebius Token Factory", "builtin",
        "https://api.tokenfactory.uk-south1.nebius.com/v1", "k"))
    store.replace_discovered("nebius", {
        "deepseek-pro": "https://api.tokenfactory.uk-south1.nebius.com/v1"})
    holder = {"thread_id": "thread-a", "sandbox_id": "sb-a"}
    app = OperatorConsole(_factory, env=ENV, session_store=store, session_holder=holder)
    app._open_threads = ["thread-a", "thread-b"]
    return app, store, holder


def _tab_texts(app):
    out = []
    for w in app.query(".session-tab"):
        val = getattr(w, "content", None)
        out.append(str(val) if val is not None else "")
    return out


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
async def test_tab_bar_shows_open_sessions_with_active_current(tmp_path):
    app, store, holder = _two_session_app(tmp_path)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        texts = _tab_texts(app)
        assert any("alpha task" in t for t in texts)
        assert any("beta task" in t for t in texts)
        active = app.query_one("#tab-thread-a")
        assert "session-tab-active" in active.classes
        inactive = app.query_one("#tab-thread-b")
        assert "session-tab-active" not in inactive.classes
    store.close()


@pytest.mark.asyncio
async def test_click_tab_switches_and_replays(tmp_path):
    from langchain_core.messages import AIMessage, HumanMessage

    app, store, holder = _two_session_app(tmp_path)
    _seed_checkpoint(store, "thread-b", [
        HumanMessage(content="beta hello", id="h1"),
        AIMessage(content="beta reply", id="a1"),
    ])
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        await pilot.click("#tab-thread-b")
        for _ in range(4):
            await pilot.pause()
        assert holder["thread_id"] == "thread-b"
        assert holder["sandbox_id"] == "sb-b"
        text = history_text(app)
        assert "beta hello" in text and "beta reply" in text
        assert "session-tab-active" in app.query_one("#tab-thread-b").classes
    store.close()


@pytest.mark.asyncio
async def test_plus_tab_creates_new_active_tab(tmp_path):
    app, store, holder = _two_session_app(tmp_path)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        before = holder["thread_id"]
        await pilot.click("#tab-new")
        await pilot.pause(); await pilot.pause()
        assert holder["thread_id"] != before
        from console.widgets.home import HomeScreen
        assert isinstance(app.screen, HomeScreen)
    store.close()


@pytest.mark.asyncio
async def test_switch_blocked_while_running(tmp_path):
    import asyncio as _asyncio

    from console.events import Message

    gate = _asyncio.Event()

    class GateRunner:
        async def stream(self):
            yield AgentStarted("s", "t", "m")
            await gate.wait()
            yield Message("assistant", "late reply")
            yield AgentFinished("done")
        async def resume(self, decision):
            if False:
                yield
        async def cancel(self):
            pass

    app, store, holder = _two_session_app(tmp_path)
    app.controller._factory = lambda req: GateRunner()
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        app.query_one("#input").value = "long task"
        await pilot.press("enter")
        await pilot.pause(); await pilot.pause()
        await pilot.click("#tab-thread-b")
        await pilot.pause()
        assert holder["thread_id"] == "thread-a"  # switch refused mid-run
        gate.set()
        for _ in range(4):
            await pilot.pause()
    store.close()


@pytest.mark.asyncio
async def test_ctrl_w_closes_tab_view_not_session(tmp_path):
    app, store, holder = _two_session_app(tmp_path)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        await pilot.click("#tab-thread-b")
        await pilot.pause(); await pilot.pause()
        assert holder["thread_id"] == "thread-b"
        await pilot.press("ctrl+w")
        await pilot.pause(); await pilot.pause()
        assert holder["thread_id"] == "thread-a"
        assert store.get("thread-b") is not None  # row survives closing the view
        assert len(app.query("#tab-thread-b")) == 0
    store.close()


@pytest.mark.asyncio
async def test_repeated_plus_reuses_unsaved_tab(tmp_path):
    """Clicking + twice must not pile up empty 'New session' tabs."""
    app, store, holder = _two_session_app(tmp_path)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        await pilot.click("#tab-new")
        await pilot.pause(); await pilot.pause()
        first_new = holder["thread_id"]
        # Back on main sync-free: second + via /new command
        from console.app import ConsoleScreen
        assert not isinstance(app.screen, ConsoleScreen)  # on home now
        app._new_session()
        await pilot.pause()
        assert holder["thread_id"] == first_new
        assert len([t for t in app._open_threads]) == 3  # a, b, one new
    store.close()


@pytest.mark.asyncio
async def test_plus_from_main_after_home_start_returns_home(tmp_path):
    """Live sequence: launch at home -> submit task (switch to main) ->
    click '+' -> should land on home screen again, responsively."""
    from textual.widgets import TextArea

    from console.app import OperatorConsole
    from console.widgets.home import HomeScreen
    from test_chat_streaming import ENV

    store = SessionStore(tmp_path / "s.db")
    from console.models import ConnectionRecord
    store.save_connection(ConnectionRecord(
        "nebius", "Nebius Token Factory", "builtin",
        "https://api.tokenfactory.uk-south1.nebius.com/v1", "k"))
    store.replace_discovered("nebius", {
        "deepseek-pro": "https://api.tokenfactory.uk-south1.nebius.com/v1"})
    holder = {"thread_id": "thread-a", "sandbox_id": None}
    app = OperatorConsole(_factory, env=ENV, start_home=True,
                          session_store=store, session_holder=holder)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input", TextArea).text = "run ls"
        await pilot.press("ctrl+enter")
        await pilot.pause(); await pilot.pause()
        from console.app import ConsoleScreen
        assert isinstance(app.screen, ConsoleScreen)
        await pilot.click("#tab-new")
        for _ in range(6):
            await pilot.pause()
        assert isinstance(app.screen, HomeScreen)
    store.close()


@pytest.mark.asyncio
async def test_after_plus_landing_home_is_typed_and_submittable(tmp_path):
    from textual.widgets import TextArea

    from console.app import ConsoleScreen, OperatorConsole
    from console.widgets.home import HomeScreen
    from test_chat_streaming import ENV

    store = SessionStore(tmp_path / "s.db")
    from console.models import ConnectionRecord
    store.save_connection(ConnectionRecord(
        "nebius", "Nebius Token Factory", "builtin",
        "https://api.tokenfactory.uk-south1.nebius.com/v1", "k"))
    store.replace_discovered("nebius", {
        "deepseek-pro": "https://api.tokenfactory.uk-south1.nebius.com/v1"})
    holder = {"thread_id": "thread-a", "sandbox_id": None}
    app = OperatorConsole(_factory, env=ENV, start_home=True,
                          session_store=store, session_holder=holder)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input", TextArea).text = "run ls"
        await pilot.press("ctrl+enter")
        await pilot.pause(); await pilot.pause()
        assert isinstance(app.screen, ConsoleScreen)
        await pilot.click("#tab-new")
        for _ in range(4):
            await pilot.pause()
        assert isinstance(app.screen, HomeScreen)
        # Console must be responsive: typing reaches the home prompt...
        for ch in "hi":
            await pilot.press(ch)
        await pilot.pause()
        area = app.screen.query_one("#home-input", TextArea)
        assert "hi" in area.text
        # ...and submitting from home returns to the main screen.
        area.text = "second task"
        await pilot.press("ctrl+enter")
        for _ in range(4):
            await pilot.pause()
        assert isinstance(app.screen, ConsoleScreen)
    store.close()


@pytest.mark.asyncio
async def test_typed_new_from_main_lands_home_and_types(tmp_path):
    from textual.widgets import TextArea

    from console.app import ConsoleScreen, OperatorConsole
    from console.widgets.home import HomeScreen
    from test_chat_streaming import ENV

    store = SessionStore(tmp_path / "s.db")
    from console.models import ConnectionRecord
    store.save_connection(ConnectionRecord(
        "nebius", "Nebius Token Factory", "builtin",
        "https://api.tokenfactory.uk-south1.nebius.com/v1", "k"))
    store.replace_discovered("nebius", {
        "deepseek-pro": "https://api.tokenfactory.uk-south1.nebius.com/v1"})
    holder = {"thread_id": "thread-a", "sandbox_id": None}
    app = OperatorConsole(_factory, env=ENV, start_home=True,
                          session_store=store, session_holder=holder)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input", TextArea).text = "run ls"
        await pilot.press("ctrl+enter")
        await pilot.pause(); await pilot.pause()
        assert isinstance(app.screen, ConsoleScreen)
        inp = app.query_one("#input")
        inp.focus()
        inp.value = "/new"
        await pilot.press("enter")
        for _ in range(5):
            await pilot.pause()
        assert isinstance(app.screen, HomeScreen)
        for ch in "ok":
            await pilot.press(ch)
        await pilot.pause()
        assert "ok" in app.screen.query_one("#home-input", TextArea).text
    store.close()


@pytest.mark.asyncio
async def test_second_cycle_home_submit_returns_to_main(tmp_path):
    """home -> main -> '+' home -> submit again -> main (no remount wedge)."""
    from textual.widgets import TextArea

    from console.app import ConsoleScreen, OperatorConsole
    from console.widgets.home import HomeScreen
    from test_chat_streaming import ENV

    store = SessionStore(tmp_path / "s.db")
    from console.models import ConnectionRecord
    store.save_connection(ConnectionRecord(
        "nebius", "Nebius Token Factory", "builtin",
        "https://api.tokenfactory.uk-south1.nebius.com/v1", "k"))
    store.replace_discovered("nebius", {
        "deepseek-pro": "https://api.tokenfactory.uk-south1.nebius.com/v1"})
    holder = {"thread_id": "thread-a", "sandbox_id": None}
    app = OperatorConsole(_factory, env=ENV, start_home=True,
                          session_store=store, session_holder=holder)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input", TextArea).text = "first task"
        await pilot.press("ctrl+enter")
        await pilot.pause(); await pilot.pause()
        assert isinstance(app.screen, ConsoleScreen)
        await pilot.click("#tab-new")
        await pilot.pause(); await pilot.pause()
        assert isinstance(app.screen, HomeScreen)
        app.screen.query_one("#home-input", TextArea).text = "second task"
        await pilot.press("ctrl+enter")
        for _ in range(5):
            await pilot.pause()
        assert isinstance(app.screen, ConsoleScreen)
        # Responsive after the second return to main: typing works.
        inp = app.query_one("#input")
        inp.focus()
        await pilot.press("x")
        await pilot.pause()
        assert "x" in inp.value
    store.close()


@pytest.mark.asyncio
async def test_status_bar_sits_in_footer_position():
    """OpenCode-style bookends: tabs top, status bar in the footer below
    the main area (just above the key-hints Footer)."""
    from textual.widgets import Footer

    from console.widgets.status_bar import StatusBar

    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        bar = app.query_one(StatusBar)
        main = app.query_one("#main")
        footer = app.query_one(Footer)
        assert bar.region.y >= main.region.bottom
        assert footer.region.y > bar.region.y
