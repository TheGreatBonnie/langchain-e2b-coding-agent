import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.types import Command
from console.events import (
    AgentError, AgentFinished, ApprovalRequested, DiffProduced, Message,
    PlanUpdated, ToolCallResult, ToolCallStarted,
)
from console.runner import (
    _snapshot_to_events, _resume_command, RealRunner, GATED_TOOLS,
    ApprovalDecision, SessionRunner,
)


class _FakeGraph:
    def __init__(self, snapshots=None, error=None):
        self._snapshots = snapshots or []
        self._error = error

    async def astream(self, *args, **kwargs):
        if self._error is not None:
            raise self._error
        for snapshot in self._snapshots:
            yield snapshot


class _DummyModel:
    model_name = "dummy"


def _runner_with_graph(graph):
    runner = RealRunner(_DummyModel(), object(), object(), build_graph=False)
    runner._graph = graph
    runner._task = "task"
    return runner


def test_gated_tools_are_the_risky_ones_plus_reads():
    # Superset for rule-driven enforcement: risky writers + reads interrupt
    # so the runner can auto-resume allow / auto-reject deny without UI.
    assert GATED_TOOLS == {"execute": True, "write_file": True,
                           "edit_file": True, "read_file": True}


def test_snapshot_normalizes_messages_plan_and_tool_calls():
    snapshot = {"messages": [
        {"type": "ai", "content": "hello", "tool_calls": [
            {"id": "c1", "name": "execute", "args": {"command": "pytest"}}]},
    ], "todos": [{"content": "step", "status": "pending"}]}
    events = _snapshot_to_events(snapshot, seen_ids=set())
    kinds = [type(e).__name__ for e in events]
    assert "Message" in kinds and "PlanUpdated" in kinds and "ToolCallStarted" in kinds
    tc = next(e for e in events if isinstance(e, ToolCallStarted))
    assert tc.id == "c1" and "pytest" in tc.args_preview


def test_interrupt_snapshot_becomes_approval_requested():
    snapshot = {"__interrupt__": [{"id": "i1", "value": {
        "action_requests": [{"name": "execute", "args": {"command": "rm -rf /"}, "description": "d"}],
        "review_configs": [{"action_name": "execute", "allowed_decisions": ["approve", "reject"]}]}}]}
    events = _snapshot_to_events(snapshot, seen_ids=set())
    ar = next(e for e in events if isinstance(e, ApprovalRequested))
    assert ar.interrupt_id == "i1" and ar.actions[0]["name"] == "execute"


def test_resume_command_approve_and_reject():
    approve = _resume_command(True, "")
    assert isinstance(approve, Command) and approve.resume == {"decisions": [{"type": "approve"}]}
    reject = _resume_command(False, "use pytest")
    assert reject.resume["decisions"][0]["type"] == "reject"
    assert reject.resume["decisions"][0]["message"] == "use pytest"


def test_resume_command_count_matches_parallel_calls():
    approve2 = _resume_command(True, "", count=2)
    assert approve2.resume == {"decisions": [{"type": "approve"}, {"type": "approve"}]}
    reject3 = _resume_command(False, "nope", count=3)
    decisions = reject3.resume["decisions"]
    assert len(decisions) == 3
    assert all(d["type"] == "reject" and d["message"] == "nope" for d in decisions)


@pytest.mark.asyncio
async def test_real_runner_records_pending_count_and_resumes_all():
    class RecordingGraph:
        def __init__(self):
            self.commands = []

        async def astream(self, input_arg, **kwargs):
            self.commands.append(input_arg)
            if not self.commands or len(self.commands) == 1:
                yield {"__interrupt__": [{"id": "i1", "value": {
                    "action_requests": [
                        {"name": "execute", "args": {"command": "ls"}},
                        {"name": "write_file", "args": {"file_path": "x", "content": "y"}},
                    ], "review_configs": []}}]}
            else:
                yield {"messages": [{"id": "m9", "type": "ai", "content": "ok"}]}

    graph = RecordingGraph()
    runner = _runner_with_graph(graph)
    events = [e async for e in runner.stream()]
    approval = next(e for e in events if isinstance(e, ApprovalRequested))
    assert len(approval.actions) == 2
    assert runner._pending_count == 2
    resumed = [e async for e in runner.resume(ApprovalDecision(True))]
    assert isinstance(resumed[-1], AgentFinished)
    cmd = graph.commands[-1]
    assert cmd.resume == {"decisions": [{"type": "approve"}, {"type": "approve"}]}


@pytest.mark.asyncio
async def test_agent_started_has_no_sandbox_id():
    class FakeSandbox:
        sandbox_id = "sb-123"

    runner = RealRunner(_DummyModel(), FakeSandbox(), object(), build_graph=False)
    runner._graph = _FakeGraph(snapshots=[{"messages": [{"id": "m1", "type": "ai", "content": "hi"}]}])
    runner._task = "t"
    events = [e async for e in runner.stream()]
    started = next(e for e in events if type(e).__name__ == "AgentStarted")
    assert started.sandbox_id is None  # local mode: no sandbox to carry


def test_block_list_content_becomes_message():
    msg = AIMessage(content=[{"type": "text", "text": "hi"}], id="m-block")
    events = _snapshot_to_events({"messages": [msg]}, seen_ids=set())
    texts = [e.text for e in events if isinstance(e, Message)]
    assert texts == ["hi"]


def test_block_str_and_object_content_becomes_message():
    class Block:
        text = "obj "

    class FakeMsg:
        id = "m-fake"
        type = "ai"
        content = ["str ", Block()]
        tool_calls = []

    events = _snapshot_to_events({"messages": [FakeMsg()]}, seen_ids=set())
    texts = [e.text for e in events if isinstance(e, Message)]
    assert texts == ["str obj "]


def test_tool_message_result_correlates_with_tool_call():
    msg = ToolMessage(content=[{"type": "text", "text": "out"}], tool_call_id="c1", id="m1", status="error")
    events = _snapshot_to_events({"messages": [msg]}, seen_ids=set())
    result = next(e for e in events if isinstance(e, ToolCallResult))
    assert result.id == "c1" and result.ok is False and "out" in result.output_tail


def test_dict_tool_message_error_status_and_fallback_id():
    snap = {"messages": [
        {"id": "m2", "type": "tool", "tool_call_id": "c2", "content": "oops", "status": "error"},
        {"id": "m3", "type": "tool", "content": "fine", "status": "success"},
    ]}
    events = _snapshot_to_events(snap, seen_ids=set())
    results = [e for e in events if isinstance(e, ToolCallResult)]
    assert [(r.id, r.ok) for r in results] == [("c2", False), ("m3", True)]


def test_interrupt_snapshot_keeps_messages_then_all_approvals():
    snapshot = {
        "messages": [{"id": "m1", "type": "ai", "content": "hello", "tool_calls": [
            {"id": "c1", "name": "execute", "args": {"command": "pytest"}}]}],
        "__interrupt__": [
            {"id": "i1", "value": {"action_requests": [{"name": "execute"}], "review_configs": []}},
            {"id": "i2", "value": {"action_requests": [{"name": "write_file"}], "review_configs": []}},
        ],
    }
    seen: set[str] = set()
    events = _snapshot_to_events(snapshot, seen_ids=seen)
    assert [type(e).__name__ for e in events] == [
        "Message", "ToolCallStarted", "ApprovalRequested", "ApprovalRequested"]
    assert [e.interrupt_id for e in events if isinstance(e, ApprovalRequested)] == ["i1", "i2"]
    assert "m1" in seen  # co-carried message marked seen, not re-emitted after resume


@pytest.mark.asyncio
async def test_stream_cancel_stops_after_first_snapshot():
    graph = _FakeGraph(snapshots=[
        {"messages": [{"id": "m1", "type": "ai", "content": "one"}]},
        {"messages": [{"id": "m2", "type": "ai", "content": "two"}]},
    ])
    runner = _runner_with_graph(graph)
    gen = runner.stream()
    first = await anext(gen)
    second = await anext(gen)
    assert type(first).__name__ == "AgentStarted"
    assert isinstance(second, Message) and second.text == "one"
    await runner.cancel()
    rest = [e async for e in gen]
    assert rest == []


@pytest.mark.asyncio
async def test_resume_cancelled_before_loop_yields_nothing():
    runner = _runner_with_graph(_FakeGraph(snapshots=[{"messages": []}]))
    await runner.cancel()
    assert [e async for e in runner.resume(ApprovalDecision(True))] == []


@pytest.mark.asyncio
async def test_resume_error_becomes_agent_error():
    runner = _runner_with_graph(_FakeGraph(error=RuntimeError("boom")))
    events = [e async for e in runner.resume(ApprovalDecision(True))]
    errors = [e for e in events if isinstance(e, AgentError)]
    assert len(errors) == 1 and "boom" in errors[0].message
    assert not any(isinstance(e, AgentFinished) for e in events)


@pytest.mark.asyncio
async def test_resume_without_graph_becomes_agent_error():
    runner = RealRunner(_DummyModel(), object(), object(), build_graph=False)
    events = [e async for e in runner.resume(ApprovalDecision(True))]
    assert len(events) == 1 and isinstance(events[0], AgentError)


@pytest.mark.asyncio
async def test_stream_yields_agent_finished_on_natural_completion():
    graph = _FakeGraph(snapshots=[{"messages": [{"id": "m1", "type": "ai", "content": "done"}]}])
    runner = _runner_with_graph(graph)
    events = [e async for e in runner.stream()]
    assert isinstance(events[-1], AgentFinished) and events[-1].text == ""


@pytest.mark.asyncio
async def test_resume_yields_agent_finished_on_natural_completion():
    graph = _FakeGraph(snapshots=[{"messages": [{"id": "m1", "type": "ai", "content": "done"}]}])
    runner = _runner_with_graph(graph)
    events = [e async for e in runner.resume(ApprovalDecision(True))]
    assert isinstance(events[-1], AgentFinished) and events[-1].text == ""


@pytest.mark.asyncio
async def test_stream_interrupt_returns_without_agent_finished():
    graph = _FakeGraph(snapshots=[{"__interrupt__": [
        {"id": "i1", "value": {"action_requests": [{"name": "execute"}], "review_configs": []}}]}])
    runner = _runner_with_graph(graph)
    events = [e async for e in runner.stream()]
    assert isinstance(events[-1], ApprovalRequested)
    assert not any(isinstance(e, AgentFinished) for e in events)


def test_real_runner_subclasses_session_runner_and_stores_sandbox():
    sentinel = object()
    runner = RealRunner(_DummyModel(), sentinel, object(), build_graph=False)
    assert SessionRunner in RealRunner.__mro__
    assert runner._sandbox is sentinel


def test_handle_diff_is_backend_callback():
    runner = RealRunner(_DummyModel(), object(), object(), build_graph=False)
    assert runner.backend._on_diff == runner._handle_diff
    runner.backend._on_diff(DiffProduced(path="x.txt", unified_diff="d"))
    drained = runner._drain_diffs()
    assert len(drained) == 1 and isinstance(drained[0], DiffProduced)


def test_real_runner_builds_with_fake_backend():
    from console.runner import RealRunner

    class FakeSandbox:
        sandbox_id = "sandbox-1"
    class FakeBackend:
        async def aread(self, *a, **k): ...
    r = RealRunner(model="fake-model", sandbox=FakeSandbox(), backend=FakeBackend(), build_graph=False)
    assert r.backend is not None


@pytest.mark.asyncio
async def test_runner_streams_v2_messages_with_subgraphs():
    """Canonical LangChain streaming: v2 dict chunks + subgraphs=True."""
    from langchain_core.messages import AIMessage, AIMessageChunk

    from console.events import Message, MessageDelta
    from console.runner import RealRunner

    class FakeGraphV2:
        def __init__(self): self.kwargs = {}
        async def astream(self, _input, **kwargs):
            self.kwargs = kwargs
            yield {"type": "messages", "ns": [],
                   "data": (AIMessageChunk(content="Hel", id="m1"), {"langgraph_node": "model"})}
            yield {"type": "messages", "ns": [],
                   "data": (AIMessageChunk(content="lo", id="m1"), {})}
            yield {"type": "messages", "ns": ["tools:researcher"],
                   "data": (AIMessageChunk(content="sub", id="s1"), {})}
            yield {"type": "values", "ns": [],
                   "data": {"messages": [AIMessage(content="Hello", id="m1")]}}

    class FakeBackend:
        async def aread(self, *a, **k): ...

    graph = FakeGraphV2()
    runner = RealRunner(model="fake", sandbox=object(), backend=FakeBackend(), build_graph=False)
    runner._graph = graph
    runner._task = "t"
    events = [e async for e in runner.stream()]
    assert graph.kwargs.get("subgraphs") is True
    assert graph.kwargs.get("version") == "v2"
    deltas = [e for e in events if isinstance(e, MessageDelta)]
    main_deltas = "".join(d.text for d in deltas if d.id == "m1")
    assert main_deltas == "Hello"
    sub_deltas = [d for d in deltas if "tools:researcher" in d.id]
    assert sub_deltas and sub_deltas[0].text == "sub"
    messages = [e for e in events if isinstance(e, Message)]
    assert messages and messages[-1].text == "Hello"


@pytest.mark.asyncio
async def test_runner_no_early_tool_call_started_from_chunks():
    """(a) tool_call_chunks emit NO ToolCallStarted (the early row duplicated
    the values-snapshot line in chat); the values snapshot emits the single
    started event with full args. Updates-mode results are still consumed;
    stream_mode includes updates."""
    from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage

    from console.events import ToolCallStarted
    from console.runner import RealRunner

    class FakeGraph:
        def __init__(self): self.kwargs = {}
        async def astream(self, _input, **kwargs):
            self.kwargs = kwargs
            yield {"type": "messages", "ns": [], "data": (
                AIMessageChunk(content="", id="m1", tool_call_chunks=[
                    {"name": "execute", "id": "c1", "args": "{\"com", "index": 0, "type": "tool_call_chunk"}]), {})}
            yield {"type": "updates", "ns": [], "data": {"tools": {"messages": [
                ToolMessage(content="ok-output", tool_call_id="c1", name="execute", id="t1")]}}}
            yield {"type": "values", "ns": [], "data": {"messages": [
                AIMessage(content="", id="m1", tool_calls=[{"id": "c1", "name": "execute", "args": {"command": "ls"}}]),
                ToolMessage(content="ok-output", tool_call_id="c1", name="execute", id="t1")]}}

    class FakeBackend:
        async def aread(self, *a, **k): ...

    graph = FakeGraph()
    runner = RealRunner(model="fake", sandbox=object(), backend=FakeBackend(), build_graph=False)
    runner._graph = graph
    runner._task = "t"
    events = [e async for e in runner.stream()]
    assert "updates" in graph.kwargs.get("stream_mode", [])
    started = [e for e in events if isinstance(e, ToolCallStarted)]
    assert len(started) == 1 and started[0].id == "c1" and started[0].name == "execute"
    assert "ls" in started[0].args_preview  # full args from the values snapshot


@pytest.mark.asyncio
async def test_tool_message_chunks_do_not_become_deltas():
    """Messages-mode ToolMessage tokens must not pollute the text stream
    (they render via ToolCallResult, not MessageDelta)."""
    from langchain_core.messages import AIMessage, ToolMessage

    from console.events import MessageDelta, ToolCallResult
    from console.runner import RealRunner

    class FakeGraph:
        async def astream(self, _input, **kwargs):
            yield {"type": "messages", "ns": [], "data": (
                ToolMessage(content="tool-output-text", tool_call_id="c1", name="execute", id="t1"), {})}
            yield {"type": "values", "ns": [], "data": {"messages": [
                AIMessage(content="final", id="m1"),
                ToolMessage(content="tool-output-text", tool_call_id="c1", name="execute", id="t1")]}}

    class FakeBackend:
        async def aread(self, *a, **k): ...

    runner = RealRunner(model="fake", sandbox=object(), backend=FakeBackend(), build_graph=False)
    runner._graph = FakeGraph()
    runner._task = "t"
    events = [e async for e in runner.stream()]
    deltas = [e for e in events if isinstance(e, MessageDelta)]
    assert all("tool-output" not in d.text for d in deltas)
    results = [e for e in events if isinstance(e, ToolCallResult)]
    assert results and results[0].name == "execute"
