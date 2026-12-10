from console.events import AgentStarted, PlanUpdated, ToolCallResult
from console.render import preview, summarize_args, TOOL_ICONS


def test_event_dataclasses_carry_payloads():
    e = AgentStarted(session_id="s1", task="fix bug", model="m", sandbox_id=None)
    assert e.session_id == "s1" and e.sandbox_id is None
    assert PlanUpdated(todos=[{"content": "x", "status": "pending"}]).todos[0]["content"] == "x"
    assert ToolCallResult(id="c1", ok=False, exit_code=1, output_tail="boom").exit_code == 1


def test_preview_truncates_and_flags_truncation():
    assert preview("abc", 10) == "abc"
    out = preview("x" * 200, 50)
    assert out.endswith("…") and len(out) == 51


def test_summarize_args_execute_uses_command():
    assert summarize_args("execute", {"command": "pytest -q"}) == "pytest -q"
    assert "file_path" in summarize_args("write_file", {"file_path": "a.py"})


def test_tool_icons_cover_sandbox_tools():
    for name in ("execute", "read_file", "write_file", "edit_file", "glob", "grep", "ls"):
        assert name in TOOL_ICONS
