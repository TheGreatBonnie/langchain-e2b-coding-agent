# tests/test_chat_streaming.py
"""Streaming chat: welcome clears on run start; token deltas render live."""
import pytest
from textual.widgets import RichLog, Static

from console.app import OperatorConsole
from console.events import AgentFinished, AgentStarted, AgentStatus, Message
from console.runner import ScriptedRunner

ENV = {
    "E2B_API_KEY": "e", "NEBIUS_API_KEY": "k",
    "NEBIUS_MODEL": "m", "NEBIUS_BASE_URL": "https://x/v1",
}


def history_text(app) -> str:
    try:
        log = app.query_one("#chat-log", RichLog)
    except Exception:
        from console.widgets.chat_pane import ChatPane
        log = app.query_one(ChatPane)
    return "\n".join(getattr(line, "text", "") or "" for line in log.lines)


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
async def test_welcome_cleared_when_run_starts():
    def factory(req):
        task = req.task if hasattr(req, "task") else req
        return ScriptedRunner([
            AgentStarted("s", task, "m"),
            Message("assistant", "hi there"),
            AgentFinished("done"),
        ])

    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert "Welcome" in history_text(app)
        app.query_one("#input").value = "hello"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert "Welcome" not in text
        assert "hi there" in text


@pytest.mark.asyncio
async def test_runner_emits_message_deltas_before_completion():
    from langchain_core.messages import AIMessage, AIMessageChunk

    from console.events import MessageDelta
    from console.runner import RealRunner

    class FakeGraph:
        async def astream(self, _input, stream_mode=None, config=None):
            yield ("messages", (AIMessageChunk(content="Hel", id="m1"), {}))
            yield ("messages", (AIMessageChunk(content="lo", id="m1"), {}))
            yield ("values", {"messages": [AIMessage(content="Hello", id="m1")]})

    class FakeBackend:
        async def aread(self, *a, **k): ...

    runner = RealRunner(model="fake", sandbox=object(), backend=FakeBackend(),
                        build_graph=False)
    runner._graph = FakeGraph()
    runner._task = "t"
    events = [e async for e in runner.stream()]
    deltas = [e for e in events if isinstance(e, MessageDelta)]
    messages = [e for e in events if isinstance(e, Message)]
    assert "".join(d.text for d in deltas) == "Hello"
    assert messages and messages[-1].text == "Hello"
    assert events.index(deltas[-1]) < events.index(messages[-1])


def test_build_chat_model_enables_streaming():
    from console.models import ModelSpec
    from console.runner import build_chat_model

    spec = ModelSpec(alias="deepseek-pro", model="m-1",
                     base_url="https://api.tokenfactory.uk-south1.nebius.com/v1")
    model = build_chat_model(spec, {"NEBIUS_API_KEY": "k"})
    assert getattr(model, "streaming", False) is True


@pytest.mark.asyncio
async def test_streamed_message_finalizes_once_in_history():
    from console.events import MessageDelta

    class StreamRunner:
        async def stream(self):
            yield AgentStarted("s", "t", "m")
            yield MessageDelta("m1", "Hel")
            yield MessageDelta("m1", "lo")
            yield Message("assistant", "Hello", id="m1")
            yield AgentFinished("done")

        async def resume(self, decision):
            if False:
                yield

        async def cancel(self):
            pass

    app = OperatorConsole(lambda req: StreamRunner(), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "hello"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert text.count("Hello") == 1
        assert "Welcome" not in text
        stream_widget = app.query_one("#chat-stream", Static)
        # Textual 8.2.8 Static stores content name-mangled; "" means cleared.
        assert str(getattr(stream_widget, "_Static__content", "")) == ""
        assert app.controller.status == AgentStatus.FINISHED


@pytest.mark.asyncio
async def test_tool_result_output_appears_in_chat():
    """Stepwise visibility like headless: tool output tails render in Chat."""
    from console.events import ToolCallResult, ToolCallStarted

    def factory(req):
        task = req.task if hasattr(req, "task") else req
        return ScriptedRunner([
            AgentStarted("s", task, "m"),
            ToolCallStarted("c1", "execute", "ls -la"),
            ToolCallResult("c1", True, exit_code=0, output_tail="file1 file2"),
            Message("assistant", "done listing"),
            AgentFinished("done"),
        ])

    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "list files"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert "file1 file2" in text
        assert "done listing" in text


@pytest.mark.asyncio
async def test_tool_results_render_structured_by_name():
    """AgentDisplay-style rendering: execute lines+exit, ✓ File saved, ✓ Phase complete."""
    from console.events import ToolCallResult, ToolCallStarted

    def factory(req):
        t = req.task if hasattr(req, "task") else req
        return ScriptedRunner([
            AgentStarted("s", t, "m"),
            ToolCallStarted("c1", "execute", "ls"),
            ToolCallResult("c1", True, exit_code=0, output_tail="out1\nout2", name="execute"),
            ToolCallStarted("c2", "write_file", "file_path=a.py"),
            ToolCallResult("c2", True, exit_code=None, output_tail="", name="write_file"),
            ToolCallStarted("c3", "task", "delegate"),
            ToolCallResult("c3", True, exit_code=None, output_tail="sub result", name="task"),
            AgentFinished("done"),
        ])

    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "do things"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert "| out1" in text and "| out2" in text
        assert "Command finished (exit: 0)" in text
        assert "File saved" in text
        assert "Phase complete" in text


@pytest.mark.asyncio
async def test_stream_strip_shows_tail_window_then_finalizes_full():
    """Long streams render their tail live; finalize writes the whole text."""
    import asyncio as _asyncio

    from console.events import MessageDelta

    gate = _asyncio.Event()
    long_text = "\n".join(f"L{i}" for i in range(1, 21))

    class GateRunner:
        async def stream(self):
            yield AgentStarted("s", "t", "m")
            yield MessageDelta("m1", long_text)
            await gate.wait()
            yield Message("assistant", long_text, id="m1")
            yield AgentFinished("done")

        async def resume(self, decision):
            if False:
                yield

        async def cancel(self):
            pass

    app = OperatorConsole(lambda req: GateRunner(), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "long answer"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        stream_widget = app.query_one("#chat-stream", Static)
        content = getattr(stream_widget, "_Static__content", "")
        live = getattr(content, "markup", None) or str(content)
        assert "L20" in live and "L1\n" not in live
        gate.set()
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert "L1" in text and "L20" in text
        assert text.count("L20") == 1


@pytest.mark.asyncio
async def test_user_query_shown_in_chat_before_response():
    def factory(req):
        task = req.task if hasattr(req, "task") else req
        return ScriptedRunner([
            AgentStarted("s", task, "m"),
            Message("assistant", "the answer"),
            AgentFinished("done"),
        ])

    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "list files please"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert "list files please" in text
        assert "the answer" in text
        assert text.index("list files please") < text.index("the answer")


@pytest.mark.asyncio
async def test_right_panes_are_sidebar_width():
    """Right column is a slim sidebar (~28%), chat takes the rest."""
    from console.widgets.chat_pane import ChatPane

    app = OperatorConsole(lambda req: ScriptedRunner([]), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        right = app.query_one("#right")
        chat = app.query_one(ChatPane)
        assert right.region.width <= 34
        assert chat.region.width >= 80


@pytest.mark.asyncio
async def test_sidebar_tabs_fill_full_height_no_tool_log():
    """Tool Log and Diff tabs removed: PlanPane owns 100% of sidebar height."""
    from textual.widgets import DataTable, TabbedContent

    from console.widgets.plan import PlanPane

    app = OperatorConsole(lambda req: ScriptedRunner([]), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        right = app.query_one("#right")
        assert len(right.query(DataTable)) == 0
        assert len(right.query(TabbedContent)) == 0
        assert app.query_one(PlanPane).region.height == right.region.height


@pytest.mark.asyncio
async def test_thinking_indicator_shows_until_first_message():
    import asyncio as _asyncio

    from textual.widgets import Static

    gate = _asyncio.Event()

    class GateRunner:
        async def stream(self):
            yield AgentStarted("s", "t", "m")
            await gate.wait()
            yield Message("assistant", "after thinking")
            yield AgentFinished("done")

        async def resume(self, decision):
            if False:
                yield

        async def cancel(self):
            pass

    app = OperatorConsole(lambda req: GateRunner(), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "hello"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        content = getattr(app.query_one("#chat-stream", Static), "_Static__content", "")
        live = getattr(content, "markup", None) or str(content or "")
        assert "Thinking" in live
        gate.set()
        await pilot.pause()
        await pilot.pause()
        content = getattr(app.query_one("#chat-stream", Static), "_Static__content", "")
        assert str(getattr(content, "markup", None) or content or "") == ""


@pytest.mark.asyncio
async def test_chat_log_has_left_padding():
    """Transcript is inset from the pane edge (like the prompt box)."""
    app = OperatorConsole(lambda req: ScriptedRunner([]), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        log = app.query_one("#chat-log")
        padding = log.styles.padding
        left = padding[3]
        assert int(left) == 2


@pytest.mark.asyncio
async def test_activity_spinner_animates_between_events():
    """While waiting (no events), the activity strip frames rotate like
    coding_agent.py's Rich Live spinner."""
    import asyncio as _asyncio

    from textual.widgets import Static

    gate = _asyncio.Event()

    class GateRunner:
        async def stream(self):
            yield AgentStarted("s", "t", "m")
            await gate.wait()
            yield AgentFinished("done")

        async def resume(self, decision):
            if False:
                yield

        async def cancel(self):
            pass

    app = OperatorConsole(lambda req: GateRunner(), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "hello"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        strip = app.query_one("#chat-stream", Static)

        def strip_text():
            c = getattr(strip, "_Static__content", "")
            return getattr(c, "markup", None) or str(c or "")

        first = strip_text()
        assert "Thinking" in first
        await _asyncio.sleep(0.35)
        await pilot.pause()
        second = strip_text()
        assert second != first and "Thinking" in second
        gate.set()


@pytest.mark.asyncio
async def test_input_box_within_chat_column():
    """Input spans only the chat column width, not the full terminal."""
    from console.widgets.chat_pane import ChatPane

    app = OperatorConsole(lambda req: ScriptedRunner([]), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        inp = app.query_one("#input")
        chat = app.query_one(ChatPane)
        # Input lives in #prompt-box inside the chat column (small side
        # margins), so it is slightly narrower than the column, not full-width.
        assert chat.region.width - 4 <= inp.region.width < chat.region.width
        assert inp.region.width < 120
        assert chat.region.x <= inp.region.x < chat.region.x + chat.region.width


@pytest.mark.asyncio
async def test_input_in_prompt_box_no_focus_border_with_bottom_margin():
    """OpenCode-style prompt: input inside filled #prompt-box, no tall focus
    border, model line inside the box, margin below the box."""
    from textual.widgets import Footer, Static

    app = OperatorConsole(lambda req: ScriptedRunner([]), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        inp = app.query_one("#input")
        assert "tall" not in str(inp.styles.border)
        box = app.query_one("#prompt-box")
        assert box.region.x <= inp.region.x
        assert box.region.y <= inp.region.y
        assert inp.region.x + inp.region.width <= box.region.x + box.region.width
        assert inp.region.y + inp.region.height <= box.region.y + box.region.height
        footer = app.query_one(Footer)
        assert footer.region.y - (box.region.y + box.region.height) >= 1
        model_line = app.query_one("#prompt-model", Static)
        assert "deepseek-pro" in str(getattr(model_line, "_Static__content", "") or "")


@pytest.mark.asyncio
async def test_prompt_box_hugs_content_not_half_the_column():
    """#prompt-box height:auto — box must not stretch with terminal height."""
    app = OperatorConsole(lambda req: ScriptedRunner([]), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 80)) as pilot:
        await pilot.pause()
        box = app.query_one("#prompt-box")
        assert box.region.height <= 8


@pytest.mark.asyncio
async def test_stream_strip_flows_after_history_not_pinned_bottom():
    """Stream strip sits directly after the last history line (transcript
    flow), not pinned to the pane bottom by a 1fr history log."""
    import asyncio as _asyncio

    from console.events import MessageDelta
    from console.widgets.chat_pane import ChatPane
    from textual.widgets import Static

    gate = _asyncio.Event()

    class FlowRunner:
        async def stream(self):
            yield AgentStarted("s", "t", "m")
            yield Message("assistant", "first answer")
            yield MessageDelta("m1", "STREAMING-NOW")
            await gate.wait()
            yield AgentFinished("done")

        async def resume(self, decision):
            if False:
                yield

        async def cancel(self):
            pass

    app = OperatorConsole(lambda req: FlowRunner(), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "hello"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        pane = app.query_one(ChatPane)
        log = app.query_one("#chat-log")
        strip = app.query_one("#chat-stream", Static)
        # strip immediately follows history content, well above pane bottom
        assert strip.region.y <= log.region.y + log.region.height
        assert strip.region.y < pane.region.y + pane.region.height - 5
        assert "STREAMING-NOW" in str(
            getattr(strip, "_Static__content", "") if not hasattr(
                getattr(strip, "_Static__content", ""), "markup") else strip._Static__content.markup)
        gate.set()


def _visible_blank(line) -> bool:
    """A blank row that actually renders (non-empty segments), unlike write('')."""
    return line.text.strip() in ("", "▌") and len(getattr(line, "_segments", [])) > 0


@pytest.mark.asyncio
async def test_turn_spacing_visible_blank_rows_between_turns():
    def factory(req):
        t = req.task if hasattr(req, "task") else req
        return ScriptedRunner([
            AgentStarted("s", t, "m"),
            Message("assistant", "the answer"),
            AgentFinished("done"),
        ])

    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "my question"
        await pilot.press("enter")
        await pilot.pause(); await pilot.pause()
        app.query_one("#input").value = "follow up"
        await pilot.press("enter")
        await pilot.pause(); await pilot.pause()
        lines = list(app.query_one("#chat-log").lines)
        texts = [getattr(l, "text", "") for l in lines]
        u1 = next(i for i, t in enumerate(texts) if "my question" in t)
        a1 = next(i for i, t in enumerate(texts) if "the answer" in t)
        u2 = next(i for i, t in enumerate(texts) if "follow up" in t)
        # top margin: a plain (unfilled) blank row before the first block
        assert _visible_blank(lines[0]) and texts[0].strip() == ""
        assert any(_visible_blank(l) for l in lines[u1 + 1:a1])
        assert any(_visible_blank(l) for l in lines[a1 + 1:u2])


@pytest.mark.asyncio
async def test_panes_have_no_border():
    from console.widgets.chat_pane import ChatPane
    from console.widgets.plan import PlanPane

    app = OperatorConsole(lambda req: ScriptedRunner([]), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        for widget in (app.query_one(ChatPane), app.query_one(PlanPane)):
            assert "round" not in str(widget.styles.border)


@pytest.mark.asyncio
async def test_chat_log_wraps_instead_of_horizontal_overflow():
    """Long lines wrap at pane width; no horizontal scroll range (virtual
    width never exceeds the log's own width)."""
    def factory(req):
        t = req.task if hasattr(req, "task") else req
        return ScriptedRunner([
            AgentStarted("s", t, "m"),
            Message("assistant", "x" * 300),
            AgentFinished("done"),
        ])

    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(100, 30)) as pilot:
        app.query_one("#input").value = "my question"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        log = app.query_one("#chat-log")
        # content viewport = size - padding(3) - vert scrollbar gutter(1);
        # RichLog wraps before the gutter appears (1-cell virtual overflow),
        # so the horizontal scrollbar is suppressed via scrollbar-size: 0 1.
        assert log.virtual_size.width <= log.size.width
        assert log.styles.scrollbar_size_horizontal == 0


@pytest.mark.asyncio
async def test_tool_call_line_in_chat_and_read_results_silent():
    """Started lines render in chat (headless parity); read/grep results
    don't dump raw content tails."""
    from console.events import ToolCallResult, ToolCallStarted

    def factory(req):
        t = req.task if hasattr(req, "task") else req
        return ScriptedRunner([
            AgentStarted("s", t, "m"),
            ToolCallStarted("c1", "read_file", "file_path=calc.py"),
            ToolCallResult("c1", True, exit_code=None, output_tail="RAWFILECONTENT", name="read_file"),
            ToolCallStarted("c2", "execute", "ls"),
            ToolCallResult("c2", True, exit_code=0, output_tail="out1", name="execute"),
            AgentFinished("done"),
        ])

    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "look at files"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert "read_file" in text and "calc.py" in text
        assert "RAWFILECONTENT" not in text
        assert "| out1" in text


@pytest.mark.asyncio
async def test_finished_summary_and_error_line_persist_in_chat():
    from console.events import AgentError, PlanUpdated

    def factory(req):
        t = req.task if hasattr(req, "task") else req
        return ScriptedRunner([
            AgentStarted("s", t, "m"),
            PlanUpdated([{"content": "step one", "status": "pending"},
                         {"content": "step two", "status": "pending"}]),
            AgentFinished(""),
        ])

    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "do the thing"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert "Finished" in text
        assert "incomplete" in text

    def err_factory(req):
        t = req.task if hasattr(req, "task") else req
        return ScriptedRunner([AgentStarted("s", t, "m"), AgentError(message="boom happened")])

    app2 = OperatorConsole(err_factory, env=ENV, session_store=SEEDED_STORE)
    async with app2.run_test(size=(120, 40)) as pilot:
        app2.query_one("#input").value = "boom please"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        assert "boom happened" in history_text(app2)
        from console.widgets.chat_pane import ChatPane
        assert app2.query_one(ChatPane)._activity is None  # spinner cleared on error


@pytest.mark.asyncio
async def test_status_bar_shows_running_duration():
    import asyncio as _asyncio

    from console.widgets.status_bar import StatusBar

    gate = _asyncio.Event()

    class GateRunner:
        async def stream(self):
            yield AgentStarted("s", "t", "m")
            await gate.wait()
            yield AgentFinished("done")

        async def resume(self, decision):
            if False:
                yield

        async def cancel(self):
            pass

    app = OperatorConsole(lambda req: GateRunner(), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "hello"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        bar = app.query_one(StatusBar)
        text = str(getattr(bar, "_Static__content", "") or "")
        assert "running" in text and "0s" in text
        gate.set()


@pytest.mark.asyncio
async def test_long_user_prompt_wraps_instead_of_truncating():
    """Long single-line queries wrap inside the block (tail stays visible)."""
    def factory(req):
        t = req.task if hasattr(req, "task") else req
        return ScriptedRunner([
            AgentStarted("s", t, "m"),
            Message("assistant", "the answer"),
            AgentFinished("done"),
        ])

    long_prompt = " ".join(f"w{i}" for i in range(60))
    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(100, 30)) as pilot:
        app.query_one("#input").value = long_prompt
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert "w59" in text
        assert "w0" in text


@pytest.mark.asyncio
async def test_plan_pane_colored_leaves_with_status_words():
    from console.widgets.plan import PlanPane

    app = OperatorConsole(lambda req: ScriptedRunner([]), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        pane = app.query_one(PlanPane)
        pane.render_todos([
            {"content": "Build skeleton", "status": "in_progress"},
            {"content": "Write tests", "status": "completed"},
            {"content": "Ship it", "status": "pending"},
        ])
        labels = [str(child.label) for child in pane.root.children]
        assert any("Build skeleton" in t and "[in_progress]" in t for t in labels)
        assert any("Write tests" in t and "[completed]" in t for t in labels)
        styles = {
            span.style
            for child in pane.root.children
            for span in getattr(child.label, "spans", [])
        }
        assert "yellow" in styles and "green" in styles


@pytest.mark.asyncio
async def test_chat_plan_block_once_and_planning_activity():
    import asyncio as _asyncio

    from console.events import PlanUpdated
    from textual.widgets import Static

    gate = _asyncio.Event()
    todos_v1 = [{"content": "Build skeleton", "status": "in_progress"},
                {"content": "Write tests", "status": "pending"}]

    class PlanRunner:
        async def stream(self):
            yield AgentStarted("s", "t", "m")
            yield PlanUpdated(list(todos_v1))
            yield PlanUpdated(list(todos_v1))  # duplicate snapshot: deduped in chat
            await gate.wait()
            yield Message("assistant", "after planning")
            yield AgentFinished("done")

        async def resume(self, decision):
            if False:
                yield

        async def cancel(self):
            pass

    app = OperatorConsole(lambda req: PlanRunner(), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "build it"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        text = history_text(app)
        assert text.count("📋 Plan") == 1
        assert "Build skeleton" in text and "[in_progress]" in text
        strip = app.query_one("#chat-stream", Static)
        content = getattr(strip, "_Static__content", "")
        live = getattr(content, "markup", None) or str(content or "")
        assert "Planning:" in live and "Build skeleton" in live
        gate.set()
        await pilot.pause()
        await pilot.pause()
