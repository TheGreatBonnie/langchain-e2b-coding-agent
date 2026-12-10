import pytest
from console.events import AgentStarted, ApprovalRequested, AgentFinished
from console.runner import ScriptedRunner, ApprovalDecision


@pytest.mark.asyncio
async def test_scripted_runner_yields_events_in_order():
    evs = [AgentStarted("s", "t", "m"), ApprovalRequested("i1", [], []), AgentFinished("done")]
    runner = ScriptedRunner(evs)
    got = [e async for e in runner.stream()]
    assert got == evs


@pytest.mark.asyncio
async def test_resume_records_decision():
    runner = ScriptedRunner([AgentFinished("x")])
    got = [e async for e in runner.resume(ApprovalDecision(approve=False, reason="no"))]
    assert got == [] and runner.decisions[0].approve is False


@pytest.mark.asyncio
async def test_cancel_sets_flag():
    runner = ScriptedRunner([])
    await runner.cancel()
    assert runner.cancelled is True
