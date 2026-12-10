import pytest
from console.controller import AgentController
from console.events import AgentFinished, ApprovalRequested, ToolCallStarted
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
async def test_steer_brief_contains_sections():
    ctrl, _ = make_controller([AgentFinished("x")])
    _ = [e async for e in ctrl.start("original")]
    got = [e async for e in ctrl.steer("use pytest")]
    assert "use pytest" in ctrl.instruction_history[-1]
    assert ctrl.last_brief is not None and "ORIGINAL TASK: original" in ctrl.last_brief
    assert "NEW INSTRUCTION: use pytest" in ctrl.last_brief
