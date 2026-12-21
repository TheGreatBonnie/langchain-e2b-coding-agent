# tests/test_persistence.py
import pytest


@pytest.mark.asyncio
async def test_runner_counts_tokens_from_complete_messages_only():
    from langchain_core.messages import AIMessage, AIMessageChunk

    from console.events import AgentFinished
    from console.runner import RealRunner

    class FakeBackend:
        async def aread(self, *a, **k): ...

    class FakeGraph:
        async def astream(self, _input, **kwargs):
            yield {"type": "messages", "ns": [], "data": (
                AIMessageChunk(content="Hel", id="m1",
                               usage_metadata={"input_tokens": 999, "output_tokens": 999,
                                               "total_tokens": 1998}), {})}
            yield {"type": "values", "ns": [], "data": {"messages": [
                AIMessage(content="Hello", id="m1",
                          usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})]}}

    runner = RealRunner(model="fake", sandbox=object(), backend=FakeBackend(), build_graph=False)
    runner._graph = FakeGraph()
    runner._task = "t"
    events = [e async for e in runner.stream()]
    finished = events[-1]
    assert isinstance(finished, AgentFinished)
    assert (finished.input_tokens, finished.output_tokens) == (10, 5)  # chunk usage ignored


@pytest.mark.asyncio
async def test_steer_reuses_runner_via_continue_with():
    from console.controller import AgentController
    from console.events import AgentFinished, AgentStarted

    builds = []

    class Runner:
        def __init__(self): self.continued = []; self.cancelled = False
        async def stream(self):
            yield AgentStarted("s", "t", "m"); yield AgentFinished("done")
        async def continue_with(self, task):
            self.continued.append(task)
            yield AgentStarted("s", task, "m"); yield AgentFinished("done")
        async def resume(self, decision):
            if False: yield
        async def cancel(self): self.cancelled = True

    runner = Runner()
    def factory(task):
        builds.append(task)
        return runner

    ctrl = AgentController(factory)
    _ = [e async for e in ctrl.start("first")]
    _ = [e async for e in ctrl.steer("change direction")]
    assert builds == ["first"]            # no rebuild on steer
    assert runner.cancelled is True
    assert len(runner.continued) == 1 and "change direction" in runner.continued[0]


def _fake_e2b_modules(monkeypatch, connect_error=None):
    import sys, types
    record = {"connect": [], "create": 0, "pause": 0, "kill": 0, "uploads": []}
    class FakeCommands:
        @staticmethod
        def run(_cmd): return None
    class FakeSandbox:
        sandbox_id = "sb-fake"
        commands = FakeCommands
        @staticmethod
        def create(timeout=None):
            record["create"] += 1
            return FakeSandbox()
        @staticmethod
        def connect(sandbox_id, timeout=None):
            record["connect"].append(sandbox_id)
            if connect_error: raise RuntimeError(connect_error)
            return FakeSandbox()
        def pause(self, keep_memory=True): record["pause"] += 1
        def kill(self): record["kill"] += 1
    class FakeBackend:
        def __init__(self, sandbox=None, workdir=None): pass
        def upload_files(self, files): record["uploads"].extend(files); return []
    fake_e2b = types.ModuleType("e2b"); fake_e2b.Sandbox = FakeSandbox
    pkg = types.ModuleType("langchain_e2b"); pkg.E2BSandbox = FakeBackend
    monkeypatch.setitem(sys.modules, "e2b", fake_e2b)
    monkeypatch.setitem(sys.modules, "langchain_e2b", pkg)
    return record


def test_lease_resume_connects_and_skips_uploads(monkeypatch):
    from console.__main__ import _SandboxLease, _default_sandbox_creator
    from console.models import ProjectSelection
    rec = _fake_e2b_modules(monkeypatch)
    lease = _SandboxLease(creator=lambda: _default_sandbox_creator(
        project_selection=ProjectSelection(name="calc"), resume_sandbox_id="sb-old"))
    lease.get_or_create()
    assert rec["connect"] == ["sb-old"] and rec["create"] == 0
    assert rec["uploads"] == []


def test_lease_resume_connect_failure_falls_back_to_fresh(monkeypatch):
    from console.__main__ import _SandboxLease, _default_sandbox_creator
    from console.models import ProjectSelection
    rec = _fake_e2b_modules(monkeypatch, connect_error="gone")
    lease = _SandboxLease(creator=lambda: _default_sandbox_creator(
        project_selection=ProjectSelection(name="calc"),
        resume_sandbox_id=lease.resume_sandbox_id))
    lease.resume_sandbox_id = "sb-old"
    lease.get_or_create()
    assert rec["connect"] == ["sb-old"]
    assert rec["create"] == 1
    assert lease.last_resume_warning


def test_pause_and_close_pauses_not_kills(monkeypatch):
    from console.__main__ import _SandboxLease, _default_sandbox_creator
    rec = _fake_e2b_modules(monkeypatch)
    lease = _SandboxLease(creator=lambda: _default_sandbox_creator())
    lease.get_or_create()
    lease.pause_and_close()
    assert rec["pause"] == 1 and rec["kill"] == 0


@pytest.mark.asyncio
async def test_sessions_palette_resumes_selected_thread(tmp_path):
    from console.app import OperatorConsole
    from console.events import AgentFinished, AgentStarted, Message
    from console.runner import ScriptedRunner
    from console.session_store import SessionStore
    from test_chat_streaming import ENV

    store = SessionStore(tmp_path / "s.db")
    store.create_or_update("thread-old", title="build wordfreq",
                           model_alias="deepseek-pro", project_name=None,
                           sandbox_id="sb-old")
    builds = []
    def factory(task):
        builds.append(task)
        return ScriptedRunner([AgentStarted("s", task, "m"), Message("assistant", "hi"), AgentFinished("done")])
    holder = {"thread_id": "thread-new", "sandbox_id": None}
    app = OperatorConsole(factory, env=ENV, session_store=store, session_holder=holder)
    async with app.run_test(size=(110, 35)) as pilot:
        app.query_one("#input").value = "/sessions"
        await pilot.press("enter"); await pilot.pause()
        await pilot.press("enter"); await pilot.pause(); await pilot.pause()
        assert holder["thread_id"] == "thread-old"
        assert holder["sandbox_id"] == "sb-old"
    store.close()


@pytest.mark.asyncio
async def test_new_resets_thread_and_finish_writes_tokens(tmp_path):
    from console.app import OperatorConsole
    from console.events import AgentFinished, AgentStarted
    from console.runner import ScriptedRunner
    from console.session_store import SessionStore
    from test_chat_streaming import ENV

    store = SessionStore(tmp_path / "s.db")
    from console.models import ConnectionRecord
    store.save_connection(ConnectionRecord(
        "nebius", "Nebius Token Factory", "builtin",
        "https://api.tokenfactory.uk-south1.nebius.com/v1", "k"))
    store.replace_discovered("nebius", {
        "deepseek-pro": "https://api.tokenfactory.uk-south1.nebius.com/v1"})
    holder = {"thread_id": "thread-a", "sandbox_id": None}
    def factory(task):
        return ScriptedRunner([AgentStarted("s", task, "m", sandbox_id="sb-9"),
                               AgentFinished("done", input_tokens=120, output_tokens=30)])
    app = OperatorConsole(factory, env=ENV, session_store=store, session_holder=holder)
    async with app.run_test(size=(110, 35)) as pilot:
        app.query_one("#input").value = "hello"
        await pilot.press("enter")
        for _ in range(4): await pilot.pause()
        row = store.get("thread-a")
        assert row["sandbox_id"] == "sb-9"
        assert (row["input_tokens"], row["output_tokens"]) == (120, 30)
        app.query_one("#input").value = "/new"
        await pilot.press("enter"); await pilot.pause()
        assert holder["thread_id"] != "thread-a"
    store.close()


def test_fmt_tokens_compact():
    from console.render import fmt_tokens
    assert fmt_tokens(999) == "999"
    assert fmt_tokens(12345) == "12.3k"
    assert fmt_tokens(1_200_000) == "1.2M"


def test_real_runner_uses_holder_thread_and_saver(monkeypatch, tmp_path):
    from console.__main__ import _real_runner
    from console.models import ConnectionRecord
    from console.session_store import SessionStore
    captured = {}
    import console.runner as runner_mod
    class FakeRunner:
        def __init__(self, model, sandbox, backend, **kw):
            captured.update(kw)
        def __getattr__(self, name):
            return object()
    monkeypatch.setattr(runner_mod, "RealRunner", FakeRunner)
    monkeypatch.setattr(runner_mod, "build_chat_model",
                        lambda spec, env: object())
    holder = {"thread_id": "thread-xyz", "sandbox_id": None}
    class FakeLease:
        resume_sandbox_id = None
        last_resume_warning = None
        def get_or_create(self, *a, **k): return object(), object()
    monkeypatch.setenv("NEBIUS_API_KEY", "k")
    store = SessionStore(tmp_path / "s.db")
    store.save_connection(ConnectionRecord(
        "nebius", "Nebius Token Factory", "builtin", "https://x/v1", "k"))
    store.replace_discovered("nebius", {"deepseek-pro": "https://x/v1"})
    _real_runner("t", "nebius/deepseek-pro", lease=FakeLease(), holder=holder,
                 saver="SAVER", store=store)
    assert captured["session_id"] == "thread-xyz"
    assert captured["checkpointer"] == "SAVER"


def test_continue_flag_resumes_latest_session(monkeypatch, tmp_path):
    import sys
    import console.__main__ as entry
    from console.session_store import SessionStore

    monkeypatch.setenv("CODING_AGENT_HOME", str(tmp_path))
    store = SessionStore(tmp_path / "sessions.db")
    store.create_or_update("thread-latest", title="build wordfreq",
                           sandbox_id="sb-paused")
    store.close()
    captured = {}
    class FakeConsole:
        def __init__(self, factory, **kwargs):
            captured.update(kwargs)
        def run(self):
            pass
    monkeypatch.setattr(entry, "OperatorConsole", FakeConsole)
    monkeypatch.setattr(sys, "argv", ["console", "--continue"])
    entry.main()
    assert captured["start_home"] is False
    assert captured["initial_session_title"] == "build wordfreq"
    assert captured["session_holder"]["thread_id"] == "thread-latest"
    assert captured["session_holder"]["sandbox_id"] == "sb-paused"


@pytest.mark.asyncio
async def test_home_sessions_pick_resumes_without_crash(tmp_path):
    """Regression: picking a session from home crashed with NoMatches
    (StatusBar) because _refresh_status ran before ConsoleScreen mounted."""
    from textual.widgets import TextArea

    from console.app import ConsoleScreen, OperatorConsole
    from console.events import AgentFinished, AgentStarted
    from console.runner import ScriptedRunner
    from console.session_store import SessionStore
    from test_chat_streaming import ENV, history_text

    store = SessionStore(tmp_path / "s.db")
    store.create_or_update("thread-old", title="build wordfreq",
                           sandbox_id="sb-old")
    holder = {"thread_id": "thread-new", "sandbox_id": None}
    def factory(task):
        return ScriptedRunner([AgentStarted("s", task, "m"), AgentFinished("done")])
    app = OperatorConsole(factory, env=ENV, start_home=True,
                          session_store=store, session_holder=holder)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input", TextArea).text = "/sessions"
        await pilot.press("ctrl+enter")
        await pilot.pause(); await pilot.pause()
        await pilot.press("enter")
        for _ in range(5):
            await pilot.pause()
        assert holder["thread_id"] == "thread-old"
        assert holder["sandbox_id"] == "sb-old"
        assert isinstance(app.screen, ConsoleScreen)
        assert "Resumed session: build wordfreq" in history_text(app)
    store.close()


@pytest.mark.asyncio
async def test_home_new_submit_does_not_crash(tmp_path):
    from textual.widgets import TextArea

    from console.app import ConsoleScreen, OperatorConsole
    from console.events import AgentFinished, AgentStarted
    from console.runner import ScriptedRunner
    from console.session_store import SessionStore
    from test_chat_streaming import ENV

    store = SessionStore(tmp_path / "s.db")
    holder = {"thread_id": "thread-a", "sandbox_id": None}
    def factory(task):
        return ScriptedRunner([AgentStarted("s", task, "m"), AgentFinished("done")])
    app = OperatorConsole(factory, env=ENV, start_home=True,
                          session_store=store, session_holder=holder)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input", TextArea).text = "/new"
        await pilot.press("ctrl+enter")
        for _ in range(5):
            await pilot.pause()
        assert holder["thread_id"] != "thread-a"
        from console.widgets.home import HomeScreen
        assert isinstance(app.screen, HomeScreen)  # /new lands on home, not welcome card
    store.close()


def _seed_checkpoint(store, thread_id, messages, todos=None):
    from langgraph.checkpoint.base import Checkpoint, CheckpointMetadata

    cfg = {"configurable": {"thread_id": thread_id, "checkpoint_ns": "", "checkpoint_id": "1"}}
    ckpt = Checkpoint(v=1, id="1", ts="2026-12-17T00:00:00Z",
                      channel_values={"messages": messages, "todos": todos or []},
                      channel_versions={}, versions_seen={}, updated_channels=[])
    meta = CheckpointMetadata(source="loop", step=0, writes={}, parents={})
    store.saver.put(cfg, ckpt, meta, {})


@pytest.mark.asyncio
async def test_home_pick_replays_checkpoint_history(tmp_path):
    from textual.widgets import TextArea

    from langchain_core.messages import AIMessage, HumanMessage

    from console.app import ConsoleScreen, OperatorConsole
    from console.events import AgentFinished, AgentStarted
    from console.runner import ScriptedRunner
    from console.session_store import SessionStore
    from test_chat_streaming import ENV, history_text

    store = SessionStore(tmp_path / "s.db")
    store.create_or_update("thread-old", title="build wordfreq", sandbox_id="sb-old")
    _seed_checkpoint(store, "thread-old", [
        HumanMessage(content="build a wordfreq cli", id="h1"),
        AIMessage(content="I will build it with tests", id="a1"),
    ], todos=[{"content": "Write CLI", "status": "in_progress"}])
    holder = {"thread_id": "thread-new", "sandbox_id": None}
    def factory(task):
        return ScriptedRunner([AgentStarted("s", task, "m"), AgentFinished("done")])
    app = OperatorConsole(factory, env=ENV, start_home=True,
                          session_store=store, session_holder=holder)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input", TextArea).text = "/sessions"
        await pilot.press("ctrl+enter")
        await pilot.pause(); await pilot.pause()
        await pilot.press("enter")
        for _ in range(5):
            await pilot.pause()
        assert isinstance(app.screen, ConsoleScreen)
        text = history_text(app)
        assert "build a wordfreq cli" in text
        assert "I will build it with tests" in text
        assert app.controller.todos == [{"content": "Write CLI", "status": "in_progress"}]
    store.close()


@pytest.mark.asyncio
async def test_runner_seed_seen_skips_history_on_next_turn(tmp_path):
    from langchain_core.messages import AIMessage

    from console.events import Message
    from console.runner import RealRunner
    from console.session_store import SessionStore

    store = SessionStore(tmp_path / "s.db")
    _seed_checkpoint(store, "t-seed", [AIMessage(content="old reply", id="m1")])

    class FakeBackend:
        async def aread(self, *a, **k): ...

    class FakeGraph:
        async def astream(self, _input, **kwargs):
            yield {"messages": [
                AIMessage(content="old reply", id="m1"),
                AIMessage(content="fresh reply", id="m2"),
            ]}

    runner = RealRunner(model="fake", sandbox=object(), backend=FakeBackend(),
                        build_graph=False, session_id="t-seed",
                        checkpointer=store.saver)
    runner._graph = FakeGraph()
    runner._task = "again"
    events = [e async for e in runner.continue_with("again please")]
    texts = [e.text for e in events if isinstance(e, Message)]
    assert texts == ["fresh reply"]  # history seeded into _seen, not re-emitted
    store.close()
