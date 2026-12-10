from langgraph.types import Command
from console.events import ApprovalRequested, Message, PlanUpdated, ToolCallStarted
from console.runner import _snapshot_to_events, _resume_command, RealRunner, GATED_TOOLS


def test_gated_tools_are_the_three_risky_ones():
    assert GATED_TOOLS == {"execute": True, "write_file": True, "edit_file": True}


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
