import pytest
from console.controller import AgentController
from console.events import AgentError, AgentFinished, ApprovalRequested, ToolCallStarted, UserMessage
from console.runner import ScriptedRunner, ApprovalDecision
from console.events import AgentStatus


def make_controller(events):
    created = {}
    def factory(task):
        created["task"] = task
        return ScriptedRunner(events)
    return AgentController(factory), created


@pytest.mark.asyncio
async def test_start_sets_running_and_emits_events():
    ctrl, created = make_controller([ToolCallStarted("c1", "execute", "ls"), AgentFinished("ok")])
    got = [e async for e in ctrl.start("fix bug")]
    assert created["task"] == "fix bug"
    assert any(isinstance(e, ToolCallStarted) for e in got)
    assert ctrl.status == AgentStatus.FINISHED


@pytest.mark.asyncio
async def test_start_refused_when_busy():
    ctrl, _ = make_controller([])
    ctrl.status = AgentStatus.RUNNING
    got = [e async for e in ctrl.start("x")]
    assert got and got[0].message == "busy"


@pytest.mark.asyncio
async def test_approval_request_transitions_and_approve():
    ctrl, _ = make_controller([ApprovalRequested("i1", [], [])])
    _ = [e async for e in ctrl.start("t")]
    assert ctrl.status == AgentStatus.AWAITING_APPROVAL
    _ = [e async for e in ctrl.approve(True)]
    assert ctrl.status in (AgentStatus.RUNNING, AgentStatus.FINISHED)


@pytest.mark.asyncio
async def test_start_factory_exception_becomes_agent_error():
    def boom_factory(task):
        raise RuntimeError("boom")

    ctrl = AgentController(boom_factory)
    got = [e async for e in ctrl.start("x")]
    # User echo is emitted BEFORE the factory runs (immediate feedback);
    # factory failure then surfaces as the second event.
    assert len(got) == 2 and isinstance(got[0], UserMessage)
    assert isinstance(got[1], AgentError) and "boom" in got[1].message
    assert ctrl.status == AgentStatus.ERROR
    assert ctrl.last_error is not None and "boom" in ctrl.last_error


@pytest.mark.asyncio
async def test_factory_runs_off_the_event_loop_thread():
    """Sync factories (real = E2B create + uploads) must not block the loop."""
    import threading

    main_ident = threading.get_ident()
    seen = {}

    def factory(task):
        seen["ident"] = threading.get_ident()
        return ScriptedRunner([AgentFinished("ok")])

    ctrl = AgentController(factory)
    _ = [e async for e in ctrl.start("x")]
    assert seen["ident"] != main_ident


@pytest.mark.asyncio
async def test_start_stream_exception_becomes_agent_error():
    class BadRunner:
        async def stream(self):
            raise RuntimeError("stream boom")
            yield  # pragma: no cover
        async def resume(self, decision):
            return
            yield  # pragma: no cover
        async def cancel(self):
            pass

    ctrl = AgentController(lambda t: BadRunner())
    got = [e async for e in ctrl.start("x")]
    assert any(isinstance(e, AgentError) and "stream boom" in e.message for e in got)
    assert ctrl.status == AgentStatus.ERROR
    assert ctrl.last_error is not None and "stream boom" in ctrl.last_error


@pytest.mark.asyncio
async def test_steer_factory_exception_becomes_agent_error():
    calls = {"n": 0}

    def factory(task):
        calls["n"] += 1
        if calls["n"] > 1:
            raise RuntimeError("steer boom")
        return ScriptedRunner([AgentFinished("x")])

    ctrl = AgentController(factory)
    _ = [e async for e in ctrl.start("original")]
    got = [e async for e in ctrl.steer("more")]
    assert any(isinstance(e, AgentError) and "steer boom" in e.message for e in got)
    assert ctrl.status == AgentStatus.ERROR


@pytest.mark.asyncio
async def test_approve_resume_exception_becomes_agent_error():
    class BadResume:
        async def stream(self):
            yield ApprovalRequested("i1", [], [])
        async def resume(self, decision):
            raise RuntimeError("resume boom")
            yield  # pragma: no cover
        async def cancel(self):
            pass

    ctrl = AgentController(lambda t: BadResume())
    _ = [e async for e in ctrl.start("t")]
    assert ctrl.status == AgentStatus.AWAITING_APPROVAL
    got = [e async for e in ctrl.approve(True)]
    assert any(isinstance(e, AgentError) and "resume boom" in e.message for e in got)
    assert ctrl.status == AgentStatus.ERROR


@pytest.mark.asyncio
async def test_start_clears_instruction_history():
    ctrl, _ = make_controller([AgentFinished("x")])
    ctrl.instruction_history = ["old instruction"]
    _ = [e async for e in ctrl.start("fresh")]
    assert ctrl.instruction_history == []


@pytest.mark.asyncio
async def test_steer_brief_contains_sections():
    ctrl, _ = make_controller([AgentFinished("x")])
    _ = [e async for e in ctrl.start("original")]
    got = [e async for e in ctrl.steer("use pytest")]
    assert "use pytest" in ctrl.instruction_history[-1]
    assert ctrl.last_brief is not None and "ORIGINAL TASK: original" in ctrl.last_brief
    assert "NEW INSTRUCTION: use pytest" in ctrl.last_brief


@pytest.mark.asyncio
async def test_start_emits_user_message_first():
    from console.events import UserMessage

    ctrl, _ = make_controller([AgentFinished("ok")])
    got = [e async for e in ctrl.start("fix bug")]
    assert isinstance(got[0], UserMessage) and got[0].text == "fix bug"
    assert isinstance(got[-1], AgentFinished)


@pytest.mark.asyncio
async def test_steer_emits_user_message_with_instruction():
    from console.events import AgentFinished as AF, UserMessage

    ctrl, _ = make_controller([AF("x")])
    _ = [e async for e in ctrl.start("original")]
    got = [e async for e in ctrl.steer("use pytest instead")]
    users = [e for e in got if isinstance(e, UserMessage)]
    assert users and users[0].text == "use pytest instead"


@pytest.mark.asyncio
async def test_progress_events_emitted_during_factory_build():
    """Factory emit_progress() calls surface as ProgressMessage events in order."""
    from console.events import AgentFinished as AF, ProgressMessage, UserMessage
    from console.progress import emit_progress

    def factory(task):
        emit_progress("Creating sandbox…")
        emit_progress("Uploading config (tarball)…")
        return ScriptedRunner([AF("ok")])

    ctrl = AgentController(factory)
    got = [e async for e in ctrl.start("x")]
    kinds = [type(e).__name__ for e in got]
    assert kinds[0] == "UserMessage"
    progress = [e for e in got if isinstance(e, ProgressMessage)]
    assert [p.text for p in progress] == ["Creating sandbox…", "Uploading config (tarball)…"]
    assert isinstance(got[-1], AF)
