"""Error surfacing: sandbox/tool failures normalize, render red, never
masquerade as success; setup failures are stage-tagged; finishes explain
themselves. Also covers fixes (a) no early chunk-started duplicates and
(b) result-name inference from the started-call id map."""
import pytest

from console.events import (
    AgentFinished, AgentStarted, AgentStatus, Message, PlanUpdated,
    ToolCallResult, ToolCallStarted,
)
from console.runner import ScriptedRunner, _snapshot_to_events
from test_chat_streaming import ENV, history_text


# --- runner normalization ---------------------------------------------------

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


def test_execute_failure_exit_code_parsed_from_content():
    """Middleware execute results are status=success with the exit code only
    in the content text; normalization must still mark ok=False."""
    snap = {"messages": [
        {"id": "m1", "type": "ai", "content": "", "tool_calls": [
            {"id": "c1", "name": "execute", "args": {"command": "pytest"}}]},
        {"id": "t1", "type": "tool", "tool_call_id": "c1", "name": "execute",
         "content": "boom\n1 failed\n[Command failed with exit code 3]",
         "status": "success"},
    ]}
    events = _snapshot_to_events(snap, seen_ids=set())
    result = next(e for e in events if isinstance(e, ToolCallResult))
    assert result.ok is False
    assert result.exit_code == 3
    assert result.name == "execute"
    # error text keeps its lines (preview() would flatten them away)
    assert result.error.splitlines()[0] == "boom"
    assert "1 failed" in result.error


def test_tool_error_status_carries_error_text():
    snap = {"messages": [
        {"id": "t1", "type": "tool", "tool_call_id": "c1", "name": "write_file",
         "content": "File exists: /x.py", "status": "error"},
    ]}
    events = _snapshot_to_events(snap, seen_ids=set())
    result = next(e for e in events if isinstance(e, ToolCallResult))
    assert result.ok is False
    assert result.error == "File exists: /x.py"


@pytest.mark.asyncio
async def test_no_early_chunk_started_and_result_name_inferred_by_id():
    """(a) tool_call_chunks emit nothing; the values snapshot emits the one
    ToolCallStarted with full args. (b) A ToolMessage with no name inherits
    the name of its started call (by tool_call_id)."""
    from langchain_core.messages import AIMessageChunk

    from console.runner import RealRunner

    class FakeGraph:
        async def astream(self, _input, **kwargs):
            yield {"type": "messages", "ns": [], "data": (
                AIMessageChunk(content="", id="m1", tool_call_chunks=[
                    {"name": "write_file", "id": "c9", "args": "{\"file_pa",
                     "index": 0, "type": "tool_call_chunk"}]), {})}
            yield {"type": "values", "ns": [], "data": {"messages": [
                {"id": "m1", "type": "ai", "content": "", "tool_calls": [
                    {"id": "c9", "name": "write_file",
                     "args": {"file_path": "/x.py", "content": "y"}}]}]}}
            yield {"type": "values", "ns": [], "data": {"messages": [
                {"id": "t9", "type": "tool", "tool_call_id": "c9",
                 "content": "Updated file /x.py", "status": "success"}]}}

    class FakeBackend:
        async def aread(self, *a, **k): ...

    runner = RealRunner(model="fake", sandbox=object(), backend=FakeBackend(),
                        build_graph=False)
    runner._graph = FakeGraph()
    runner._task = "t"
    events = [e async for e in runner.stream()]

    started = [e for e in events if isinstance(e, ToolCallStarted)]
    assert len(started) == 1
    assert started[0].name == "write_file" and "/x.py" in started[0].args_preview

    results = [e for e in events if isinstance(e, ToolCallResult)]
    assert results and results[0].name == "write_file"  # inferred by id
    assert results[0].ok is True

    finished = events[-1]
    assert isinstance(finished, AgentFinished)
    assert finished.reason == "stopped_no_message"
    assert finished.tool_error_count == 0


@pytest.mark.asyncio
async def test_runner_finished_reason_completed_and_counts_tool_errors():
    from console.runner import RealRunner

    class FakeGraph:
        async def astream(self, _input, **kwargs):
            yield {"messages": [
                {"id": "m1", "type": "ai", "content": "", "tool_calls": [
                    {"id": "c1", "name": "read_file", "args": {"file_path": "/nope"}}]},
                {"id": "t1", "type": "tool", "tool_call_id": "c1",
                 "name": "read_file", "content": "Error: no such file",
                 "status": "error"},
                {"id": "m2", "type": "ai", "content": "It does not exist."},
            ]}

    class FakeBackend:
        async def aread(self, *a, **k): ...

    runner = RealRunner(model="fake", sandbox=object(), backend=FakeBackend(),
                        build_graph=False)
    runner._graph = FakeGraph()
    runner._task = "t"
    events = [e async for e in runner.stream()]
    finished = events[-1]
    assert isinstance(finished, AgentFinished)
    assert finished.reason == "completed"
    assert finished.tool_error_count == 1
    assert "read_file" in finished.last_error and "no such file" in finished.last_error


# --- diff backend: error results must not emit diffs / poison cache ---------

@pytest.mark.asyncio
async def test_error_write_and_edit_results_emit_no_diff_and_preserve_cache():
    from types import SimpleNamespace

    from console.diff_backend import DiffTrackingBackend

    class ErrBackend:
        async def aread(self, file_path, offset=0, limit=2000):
            return SimpleNamespace(text="x = 1\n", error=None)

        async def awrite(self, file_path, content):
            return SimpleNamespace(error="File exists", path=file_path)

        async def aedit(self, file_path, old_string, new_string, replace_all=False):
            return SimpleNamespace(error="old_string not found", path=file_path)

    events = []
    be = DiffTrackingBackend(ErrBackend(), events.append)
    await be.aread("/p/a.py")
    await be.awrite("/p/a.py", "x = 2\n")
    await be.aedit("/p/a.py", "x = 1\n", "x = 3\n")
    assert events == []
    assert be._cache["/p/a.py"] == "x = 1\n"


# --- UI rendering -------------------------------------------------------------

def _factory_with(events):
    def factory(req):
        task = req.task if hasattr(req, "task") else req
        return ScriptedRunner([AgentStarted("s", task, "m"), *events])
    return factory


@pytest.mark.asyncio
async def test_failed_tool_results_render_red_never_false_success():
    from console.app import OperatorConsole

    factory = _factory_with([
        ToolCallStarted("c1", "write_file", "file_path=/x.py"),
        ToolCallResult("c1", False, output_tail="File exists",
                       name="write_file", error="File exists: /x.py"),
        ToolCallStarted("c2", "read_file", "file_path=/nope"),
        ToolCallResult("c2", False, output_tail="Error: no such file",
                       name="read_file", error="Error: no such file\nsecond detail line"),
        ToolCallStarted("c3", "execute", "pytest"),
        ToolCallResult("c3", False, exit_code=1, output_tail="1 failed",
                       name="execute", error="1 failed\n[Command failed with exit code 1]"),
        Message("assistant", "I hit problems but recovered."),
        AgentFinished("done"),
    ])
    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "try things"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert "✗ write_file failed" in text and "File exists" in text
        assert "✓ File saved" not in text
        assert "✗ read_file failed" in text and "second detail line" in text
        assert "✗ execute failed" in text
        assert "✓ Command" not in text
        # recoverable tool errors do not fail the run
        assert app.controller.status == AgentStatus.FINISHED
        assert app.controller.tool_error_count == 3
        from console.widgets.status_bar import StatusBar
        bar = str(getattr(app.query_one(StatusBar), "_Static__content", "") or "")
        assert "errors: 3" in bar


@pytest.mark.asyncio
async def test_finished_summary_reports_tool_errors():
    from console.app import OperatorConsole

    factory = _factory_with([
        PlanUpdated([{"content": "step one", "status": "pending"}]),
        ToolCallResult("c1", False, output_tail="disk full",
                       name="write_file", error="disk full"),
        AgentFinished(""),
    ])
    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "write it"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert "⚠ Finished" in text and "incomplete" in text
        assert "1 tool error" in text
        assert "disk full" in text


@pytest.mark.asyncio
async def test_setup_failure_is_stage_tagged_and_sets_error_status():
    from console.app import OperatorConsole
    from console.sandbox import SandboxSetupError

    def factory(task):
        raise SandboxSetupError("upload_project", "tar exited 2: corrupt archive")

    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "build it"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert "Sandbox setup failed (upload_project)" in text
        assert "tar exited 2" in text
        assert app.controller.status == AgentStatus.ERROR
        assert app.controller.last_error == "tar exited 2: corrupt archive"


# --- (i) gated-tool results must survive every resume segment shape ---------

@pytest.mark.asyncio
async def test_interrupt_in_updates_mode_emits_approval_requested():
    """Real LangGraph v2 surfaces interrupts as updates chunks
    ({"__interrupt__": [...]}), NOT inside values snapshots. The pump must
    turn that into ApprovalRequested and pause (no AgentFinished) so the
    operator gets the approval screen; resume then executes the tool."""
    from console.runner import ApprovalDecision, RealRunner

    class FakeBackend:
        async def aread(self, *a, **k): ...

    ai_c1 = {"id": "m1", "type": "ai", "content": "", "tool_calls": [
        {"id": "c1", "name": "write_file",
         "args": {"file_path": "/x.py", "content": "y"}}]}
    tool_c1 = {"id": "t1", "type": "tool", "tool_call_id": "c1",
               "name": "write_file", "content": "Updated file /x.py",
               "status": "success"}

    class FakeGraph:
        def __init__(self): self.calls = 0
        async def astream(self, _input, **kwargs):
            self.calls += 1
            if self.calls == 1:
                yield {"type": "updates", "ns": [],
                       "data": {"model": {"messages": [ai_c1]}}}
                yield {"type": "updates", "ns": [], "data": {"__interrupt__": [
                    {"id": "i1", "value": {
                        "action_requests": [{"name": "write_file",
                                             "args": {"file_path": "/x.py"}}],
                        "review_configs": []}}]}}
            else:
                yield {"type": "updates", "ns": [],
                       "data": {"tools": {"messages": [tool_c1]}}}
                yield {"type": "values", "ns": [],
                       "data": {"messages": [ai_c1, tool_c1]}}

    runner = RealRunner(model="fake", sandbox=object(), backend=FakeBackend(),
                        build_graph=False)
    runner._graph = FakeGraph()
    runner._task = "t"
    first = [e async for e in runner.stream()]
    assert any(type(e).__name__ == "ApprovalRequested" for e in first)
    assert not any(isinstance(e, AgentFinished) for e in first)
    rest = [e async for e in runner.resume(ApprovalDecision(True))]
    results = [e for e in rest if isinstance(e, ToolCallResult)]
    assert len(results) == 1 and results[0].name == "write_file" and results[0].ok
    assert isinstance(rest[-1], AgentFinished)

_AI_WRITE = {"id": "m1", "type": "ai", "content": "", "tool_calls": [
    {"id": "c1", "name": "write_file", "args": {"file_path": "/x.py", "content": "y"}}]}
_TOOL_WRITE = {"id": "t1", "type": "tool", "tool_call_id": "c1", "name": "write_file",
               "content": "Updated file /x.py", "status": "success"}


def _gated_runner(resume_items):
    from console.runner import RealRunner

    class FakeBackend:
        async def aread(self, *a, **k): ...

    class FakeGraph:
        def __init__(self): self.calls = 0
        async def astream(self, _input, **kwargs):
            self.calls += 1
            if self.calls == 1:
                yield {"type": "values", "ns": [], "data": {"messages": [_AI_WRITE],
                       "__interrupt__": [{"id": "i1", "value": {
                           "action_requests": [{"name": "write_file"}],
                           "review_configs": []}}]}}
            else:
                for item in resume_items:
                    yield item

    runner = RealRunner(model="fake", sandbox=object(), backend=FakeBackend(),
                        build_graph=False)
    runner._graph = FakeGraph()
    runner._task = "t"
    return runner


async def _stream_and_approve(runner):
    from console.runner import ApprovalDecision

    first = [e async for e in runner.stream()]
    assert any(type(e).__name__ == "ApprovalRequested" for e in first)
    rest = [e async for e in runner.resume(ApprovalDecision(True))]
    return first + rest


@pytest.mark.asyncio
async def test_resume_list_shaped_updates_result_not_lost():
    """Updates payload whose node value is a bare message list (no values
    snapshot after) must still surface the gated tool's result."""
    runner = _gated_runner([
        {"type": "updates", "ns": [], "data": {"tools": [_TOOL_WRITE]}},
    ])
    events = await _stream_and_approve(runner)
    results = [e for e in events if isinstance(e, ToolCallResult)]
    assert len(results) == 1
    assert results[0].name == "write_file" and results[0].ok is True


@pytest.mark.asyncio
async def test_resume_messages_mode_toolmessage_becomes_result():
    """A ToolMessage arriving only as a messages-mode chunk renders as a
    ToolCallResult (never as a text delta)."""
    from langchain_core.messages import ToolMessage as TM

    runner = _gated_runner([
        {"type": "messages", "ns": [], "data": (
            TM(content="Updated file /x.py", name="write_file",
               tool_call_id="c1", id="t1", status="success"), {})},
    ])
    events = await _stream_and_approve(runner)
    from console.events import MessageDelta
    results = [e for e in events if isinstance(e, ToolCallResult)]
    assert len(results) == 1 and results[0].name == "write_file"
    assert all("Updated file" not in getattr(e, "text", "") for e in events
               if isinstance(e, MessageDelta))


@pytest.mark.asyncio
async def test_resume_result_emitted_exactly_once_across_modes():
    """Same ToolMessage in messages + updates + values yields one result."""
    from langchain_core.messages import ToolMessage as TM

    runner = _gated_runner([
        {"type": "messages", "ns": [], "data": (
            TM(content="Updated file /x.py", name="write_file",
               tool_call_id="c1", id="t1", status="success"), {})},
        {"type": "updates", "ns": [], "data": {"tools": {"messages": [_TOOL_WRITE]}}},
        {"type": "values", "ns": [], "data": {"messages": [_AI_WRITE, _TOOL_WRITE]}},
    ])
    events = await _stream_and_approve(runner)
    results = [e for e in events if isinstance(e, ToolCallResult)]
    assert len(results) == 1


# --- (ii) finish reason visible even when the plan is incomplete ------------

@pytest.mark.asyncio
async def test_finished_summary_shows_reason_when_plan_incomplete():
    from console.app import OperatorConsole

    factory = _factory_with([
        PlanUpdated([{"content": "step one", "status": "pending"}]),
        ToolCallResult("c1", False, output_tail="disk full",
                       name="write_file", error="disk full"),
        AgentFinished("", reason="stopped_no_message"),
    ])
    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(130, 40)) as pilot:
        app.query_one("#input").value = "write it"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        collapsed = " ".join(text.split())  # RichLog wraps long lines
        assert "incomplete" in collapsed
        assert "stopped without a final message" in collapsed
        assert "1 tool error" in collapsed


# --- (iii) one runner/checkpointer per session: follow-ups continue ---------

class _ContinuableRunner:
    def __init__(self):
        self.continued: list[str] = []
        self.streamed = 0

    async def stream(self):
        self.streamed += 1
        yield AgentStarted("s", "t", "m")
        yield Message("assistant", "first reply")
        yield AgentFinished("done")

    async def continue_with(self, task):
        self.continued.append(task)
        yield AgentStarted("s", task, "m")
        yield Message("assistant", "second reply")
        yield AgentFinished("done")

    async def resume(self, decision):
        if False:
            yield

    async def cancel(self):
        pass


@pytest.mark.asyncio
async def test_controller_reuses_runner_until_invalidated():
    from console.controller import AgentController

    builds = []
    runner = _ContinuableRunner()

    def factory(task):
        builds.append(task)
        return runner

    ctrl = AgentController(factory)
    _ = [e async for e in ctrl.start("first task")]
    _ = [e async for e in ctrl.start("continue")]
    assert builds == ["first task"]          # factory ran once
    assert runner.continued == ["continue"]  # same session continued
    ctrl.invalidate_runner()
    _ = [e async for e in ctrl.start("third task")]
    assert builds == ["first task", "third task"]


@pytest.mark.asyncio
async def test_real_runner_continue_with_same_graph_and_thread():
    from console.runner import RealRunner

    class FakeBackend:
        async def aread(self, *a, **k): ...

    class FakeGraph:
        def __init__(self): self.inputs = []
        async def astream(self, _input, **kwargs):
            self.inputs.append(_input)
            yield {"messages": [{"id": f"m{len(self.inputs)}", "type": "ai",
                                 "content": "ok"}]}

    runner = RealRunner(model="fake", sandbox=object(), backend=FakeBackend(),
                        build_graph=False)
    graph = FakeGraph()
    runner._graph = graph
    runner._task = "first"
    _ = [e async for e in runner.stream()]
    _ = [e async for e in runner.continue_with("second")]
    assert graph.inputs[0] == {"messages": [("user", "first")]}
    assert graph.inputs[1] == {"messages": [("user", "second")]}
    assert runner._config["configurable"]["thread_id"] == "session"


@pytest.mark.asyncio
async def test_followup_submit_continues_same_runner_in_ui():
    from console.app import OperatorConsole

    builds = []
    runner = _ContinuableRunner()

    def factory(task):
        builds.append(task)
        return runner

    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(130, 40)) as pilot:
        app.query_one("#input").value = "hello agent"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        app.query_one("#input").value = "continue"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert "first reply" in text and "second reply" in text
        assert builds == ["hello agent"]
