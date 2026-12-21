"""Diffs render FULL inline in the chat at the edit point (OpenCode-style);
the Diff tab is gone — the sidebar is Plan only."""
import pytest

from console.app import OperatorConsole
from console.events import (
    AgentFinished, AgentStarted, DiffProduced, ToolCallResult, ToolCallStarted,
)
from console.runner import ScriptedRunner
from test_chat_streaming import ENV, history_text

PATH = "/home/user/projects/wordfreq/wordfreq.py"


def _factory_with(events):
    def factory(req):
        task = req.task if hasattr(req, "task") else req
        return ScriptedRunner([AgentStarted("s", task, "m"), *events])
    return factory


ADD_DIFF = ("--- a\n+++ b\n@@ -0,0 +1,60 @@\n"
            + "".join(f"+line {i}\n" for i in range(60)))

EDIT_DIFF = ("--- a\n+++ b\n@@ -3,3 +3,3 @@\n ctx_one\n-old_line\n+new_line\n ctx_two\n")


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
async def test_full_diff_inline_in_chat_no_tab_no_checkmark():
    factory = _factory_with([
        ToolCallStarted("c1", "write_file", f"file_path={PATH}"),
        DiffProduced(PATH, ADD_DIFF, 60, 0),
        ToolCallResult("c1", True, output_tail=f"Updated file {PATH}",
                       name="write_file", path=PATH),
        AgentFinished("done"),
    ])
    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 50)) as pilot:
        app.query_one("#input").value = "build it"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert PATH in text and "+60" in text
        assert "+line 0" in text or "line 0" in text
        assert "line 59" in text  # FULL diff: beyond any preview cap
        assert "more lines" not in text
        assert "✓ File saved" not in text


@pytest.mark.asyncio
async def test_edit_diff_context_removed_added_inline():
    factory = _factory_with([
        DiffProduced(PATH, EDIT_DIFF, 1, 1),
        ToolCallResult("c1", True, output_tail="Edited", name="edit_file", path=PATH),
        AgentFinished("done"),
    ])
    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "edit it"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert "ctx_one" in text and "old_line" in text and "new_line" in text
        assert "+1" in text and "-1" in text
        assert "✓ File saved" not in text


@pytest.mark.asyncio
async def test_result_without_diff_keeps_file_saved():
    factory = _factory_with([
        ToolCallResult("c1", True, output_tail="Updated", name="write_file", path=PATH),
        AgentFinished("done"),
    ])
    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "build it"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        assert "✓ File saved" in history_text(app)


def test_runner_result_carries_path_from_tool_call_args():
    from console.runner import _snapshot_to_events

    snap = {"messages": [
        {"id": "m1", "type": "ai", "content": "", "tool_calls": [
            {"id": "c1", "name": "write_file",
             "args": {"file_path": PATH, "content": "x"}}]},
        {"id": "t1", "type": "tool", "tool_call_id": "c1",
         "content": f"Updated file {PATH}", "status": "success"},
    ]}
    events = _snapshot_to_events(snap, seen_ids=set())
    result = next(e for e in events if isinstance(e, ToolCallResult))
    assert result.path == PATH
    assert result.name == "write_file"


@pytest.mark.asyncio
async def test_sidebar_is_plan_only_no_tabs():
    from textual.widgets import TabbedContent

    from console.widgets.plan import PlanPane

    app = OperatorConsole(lambda req: ScriptedRunner([]), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert len(app.query(TabbedContent)) == 0
        right = app.query_one("#right")
        plan = app.query_one(PlanPane)
        assert plan.region.height == right.region.height


@pytest.mark.asyncio
async def test_diff_command_points_at_inline_chat():
    app = OperatorConsole(lambda req: ScriptedRunner([]), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "/diff"
        await pilot.press("enter")
        await pilot.pause()
        assert "inline" in history_text(app)
