"""Chat pane: settled history (RichLog) + live streaming area (Static).

The welcome card is cleared on the first run/message so it does not scroll
above every response forever. MessageDelta chunks render into the streaming
area; the completed Message finalizes the buffered text into history once.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import RichLog, Static
from rich.markdown import Markdown
from rich.text import Text

from console.events import AgentEvent, Message, MessageDelta, ToolCallResult
from console.widgets.welcome import welcome_text


class ChatPane(VerticalScroll):
    """Flowing transcript: history log + live strip in one scroll region.

    The strip sits directly after the last history line (not pinned to the
    pane bottom); the container auto-scrolls to the end on every write so
    streaming text grows in place like a normal chat transcript.
    """

    def __init__(self) -> None:
        super().__init__()
        self._welcomed = False
        self._stream_id: str | None = None
        self._stream_text = ""
        self._activity: str | None = None

    def compose(self) -> ComposeResult:
        yield RichLog(id="chat-log", auto_scroll=False, wrap=True, min_width=1)
        yield Static("", id="chat-stream")

    def _scroll_bottom(self) -> None:
        if self.is_mounted:
            self.scroll_end(animate=False)

    def _ensure_blank_line(self, force: bool = False) -> None:
        """Write a real blank row unless the last line is already blank.

        A single-space Text renders at full height (unlike write("")).
        `force` writes one even at transcript top (margin above first block)."""
        log = self._log()
        if force or (log.lines and getattr(log.lines[-1], "text", "").strip() not in ("", "▌")):
            log.write(Text(" "))

    def _log(self) -> RichLog:
        return self.query_one("#chat-log", RichLog)

    def _stream(self) -> Static:
        return self.query_one("#chat-stream", Static)

    def _reset_stream(self) -> None:
        self._stream_id = None
        self._stream_text = ""
        self._activity = None
        if self.is_mounted:
            self._stream().update("")

    def clear_welcome(self) -> None:
        """Discard the welcome card exactly once (first run/message)."""
        if self._welcomed:
            self._log().clear()
            self._welcomed = False

    def show_welcome(self, data: dict) -> None:
        self._reset_stream()
        log = self._log()
        log.clear()
        if "checks" in data:
            log.write(welcome_text(data["checks"], data.get("examples", [])))
        else:
            log.write(Markdown("# 👋 Welcome\n\nConnect a sandbox, then describe a task below."))
            for task in data.get("examples", []):
                log.write(f" • {task}")
        self._welcomed = True
        if self.is_mounted:
            self.scroll_home(animate=False)

    def add_user_message(self, text: str) -> None:
        """Render the operator's query as a padded block (accent bar + fill)."""
        self.clear_welcome()
        self._ensure_blank_line(force=True)
        width = self._log().size.width or 80

        def block_line(content_text: str) -> Text:
            content = Text()
            content.append("▌ ", style="bold #ff9f43")
            content.append(content_text.ljust(max(0, width - 4))[:max(0, width - 4)],
                           style="on #2b2b2b")
            return content

        self._log().write(block_line(""))
        for line in text.splitlines() or [text]:
            self._log().write(block_line(line))
        self._log().write(block_line(""))
        self._log().write(Text(" "))
        self._scroll_bottom()

    def add_event(self, event: AgentEvent) -> None:
        if isinstance(event, Message):
            self.clear_welcome()
            self._ensure_blank_line()
            if self._stream_text:
                # Finalize the streamed buffer exactly once; the completed
                # Message text is the same content, already rendered live.
                self._log().write(Markdown(self._stream_text))
                self._reset_stream()
            else:
                self._log().write(Markdown(event.text))
            self._scroll_bottom()

    def set_activity(self, text: str | None) -> None:
        """Show a thinking/activity line in the stream strip (when not streaming)."""
        self._activity = text
        if self._stream_text or not self.is_mounted:
            return
        self._stream().update(Text(text, style="dim italic") if text else "")
        self._scroll_bottom()

    def add_delta(self, event: MessageDelta) -> None:
        self._activity = None
        self.clear_welcome()
        if self._stream_id is not None and self._stream_id != event.id and self._stream_text:
            self._log().write(Markdown(self._stream_text))
            self._stream_text = ""
        self._stream_id = event.id
        self._stream_text += event.text
        if self.is_mounted:
            # Tail window: render only the latest lines so the strip always
            # shows current output (full buffer finalizes into history).
            tail = "\n".join(self._stream_text.splitlines()[-12:])
            self._stream().update(Markdown(tail))
            self._scroll_bottom()

    def add_tool_result(self, event: ToolCallResult) -> None:
        """Stepwise transcript line (mirrors headless tool panels, dimmed)."""
        self.clear_welcome()
        tail = (event.output_tail or "").strip()
        if not tail:
            return
        status = "ok" if event.ok else f"failed({event.exit_code})"
        self._log().write(Text(f"↳ {status}: {tail}", style="dim"))
        self._scroll_bottom()

    def write_catalog(self, lines: list[str]) -> None:
        log = self._log()
        log.write(Text("Available models", style="bold cyan"))
        for line in lines:
            log.write(Text(line))
        log.write("")
        self._scroll_bottom()
