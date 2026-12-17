"""Chat pane: settled history (RichLog) + live streaming area (Static).

The welcome card is cleared on the first run/message so it does not scroll
above every response forever. MessageDelta chunks render into the streaming
area; the completed Message finalizes the buffered text into history once.
"""
from __future__ import annotations

import re
import textwrap

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import RichLog, Static
from rich.markdown import Markdown
from rich.text import Text

from console.events import AgentEvent, Message, MessageDelta, ToolCallResult
from console.render import TODO_STATUS_COLORS, TODO_STATUS_ICONS, TOOL_ICONS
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
        self._tool_error_counts: dict[str, int] = {}
        self._stream_id: str | None = None
        self._stream_text = ""
        self._activity: str | None = None
        self._spinner_frame = 0
        self._spinner_timer = None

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
        self._stop_spinner()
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

    def clear_history(self) -> None:
        self._log().clear()
        self._reset_stream()
        self._welcomed = True

    def add_user_message(self, text: str) -> None:
        """Render the operator's query as a padded block (accent bar + fill)."""
        self._tool_error_counts.clear()
        self.clear_welcome()
        self._ensure_blank_line(force=True)
        width = self._log().size.width or 80

        def block_line(content_text: str) -> Text:
            content = Text()
            content.append("▌ ", style="bold #ff9f43")
            content.append(content_text.ljust(max(0, width - 6))[:max(0, width - 6)],
                           style="on #2b2b2b")
            return content

        self._log().write(block_line(""))
        for line in text.splitlines() or [text]:
            for chunk in textwrap.wrap(line, width=max(10, width - 6)) or [""]:
                self._log().write(block_line(chunk))
        self._log().write(block_line(""))
        self._log().write(Text(" "))
        self._scroll_bottom()

    def add_event(self, event: AgentEvent) -> None:
        if isinstance(event, Message):
            self.clear_welcome()
            self._activity = None
            self._stop_spinner()
            self._ensure_blank_line()
            if self._stream_text:
                # Finalize the streamed buffer exactly once; the completed
                # Message text is the same content, already rendered live.
                self._log().write(Markdown(self._stream_text))
                self._reset_stream()
            else:
                self._log().write(Markdown(event.text))
            self._scroll_bottom()

    _SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def _render_activity(self) -> None:
        if self._activity and not self._stream_text and self.is_mounted:
            frame = self._SPINNER_FRAMES[self._spinner_frame % len(self._SPINNER_FRAMES)]
            self._stream().update(Text(f"{frame} {self._activity}", style="dim italic"))

    def _start_spinner(self) -> None:
        if self._spinner_timer is None and self.is_mounted:
            self._spinner_timer = self.set_interval(0.1, self._tick_spinner)

    def _stop_spinner(self) -> None:
        if self._spinner_timer is not None:
            self._spinner_timer.stop()
            self._spinner_timer = None

    def _tick_spinner(self) -> None:
        if not self._activity or self._stream_text:
            self._stop_spinner()
            return
        self._spinner_frame += 1
        self._render_activity()

    def set_activity(self, text: str | None) -> None:
        """Show an animated thinking/activity line in the stream strip."""
        self._activity = text
        if self._stream_text:
            return
        if not text:
            self._stop_spinner()
            if self.is_mounted:
                self._stream().update("")
            return
        if not self.is_mounted:
            return
        self._render_activity()
        self._start_spinner()
        self._scroll_bottom()

    def add_delta(self, event: MessageDelta) -> None:
        self._activity = None
        self._stop_spinner()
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

    def add_progress(self, text: str) -> None:
        self.clear_welcome()
        self._log().write(Text(f"• {text}", style="dim"))
        self._scroll_bottom()

    def add_plan_block(self, todos: list[dict]) -> None:
        """Inline plan block in the transcript (mirrors AgentDisplay._render_todos)."""
        self.clear_welcome()
        log = self._log()
        log.write(Text("📋 Plan", style="bold white"))
        for todo in todos:
            status = str(todo.get("status", "pending"))
            color = TODO_STATUS_COLORS.get(status, "white")
            icon = TODO_STATUS_ICONS.get(status, "•")
            line = Text()
            line.append(f"{icon} {todo.get('content', '')}", style=color)
            line.append(f" [{status}]", style="dim")
            log.write(line)
        self._scroll_bottom()

    def add_tool_started(self, event) -> None:
        """One-liner at call time (mirrors AgentDisplay._render_tool_calls)."""
        self.clear_welcome()
        icon = TOOL_ICONS.get(event.name, "⚙️")
        line = Text()
        line.append(f"{icon} {event.name}", style="dim")
        if event.args_preview:
            line.append(f" {event.args_preview}", style="dim")
        self._log().write(line)
        self._scroll_bottom()

    def add_finished_summary(self, done: int, total: int, duration_s: float | None,
                             tool_error_count: int = 0, last_error: str = "",
                             reason: str = "", run_tokens: int = 0) -> None:
        from console.render import fmt_tokens

        dur = f" ({duration_s:.0f}s)" if duration_s is not None else ""
        tokens = f" · {fmt_tokens(run_tokens)} tokens" if run_tokens else ""
        err = ""
        if tool_error_count:
            noun = "tool error" if tool_error_count == 1 else "tool errors"
            err = f" · {tool_error_count} {noun}"
            if last_error:
                err += f" · last: {last_error[:120]}"
        if total and done < total:
            base = f"⚠ Finished · plan {done}/{total} incomplete"
            if reason == "stopped_no_message":
                base += " · stopped without a final message"
            text = Text(f"{base}{dur}{tokens}{err}", style="yellow")
        elif reason == "stopped_no_message":
            text = Text(f"⚠ Finished · stopped without a final message{dur}{tokens}{err}", style="yellow")
        else:
            text = Text(f"✓ Finished{dur}{tokens}{err}", style="green")
        self._log().write(text)
        self._scroll_bottom()

    def add_error_line(self, message: str) -> None:
        self._log().write(Text(f"✗ {message}", style="red"))
        self._scroll_bottom()

    _HUNK_RE = re.compile(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")

    def add_diff_block(self, event) -> None:
        """Full unified diff inline at the edit point (OpenCode-style):
        header with counts, per-line numbers from @@ hunks, tinted
        added/removed rows. Every line is shown (no preview cap)."""
        self.clear_welcome()
        log = self._log()
        header = Text(f"± {event.path}  ", style="bold white")
        header.append(f"+{event.added}", style="bold green")
        header.append(" ", style="bold white")
        header.append(f"-{event.removed}", style="bold red")
        log.write(header)
        old_no = new_no = None
        for raw in event.unified_diff.splitlines():
            if raw.startswith(("---", "+++")):
                continue
            m = self._HUNK_RE.match(raw)
            if m:
                old_no, new_no = int(m.group(1)), int(m.group(2))
                log.write(Text("┆", style="dim"))
                continue
            if raw[:1] in "+- ":
                sign, content = raw[0], raw[1:]
            else:
                sign, content = " ", raw
            if sign == "+":
                no, style = new_no, "#7ee787 on #0f2417"
                if new_no is not None:
                    new_no += 1
            elif sign == "-":
                no, style = old_no, "#ff7b72 on #2a1215"
                if old_no is not None:
                    old_no += 1
            else:
                no, style = new_no, "dim"
                if old_no is not None:
                    old_no += 1
                if new_no is not None:
                    new_no += 1
            line = Text()
            line.append(f"{no:>4} " if no is not None else "     ", style="dim")
            line.append(f"{sign} ", style=style)
            line.append(content[:300], style=style)
            log.write(line)
        self._scroll_bottom()

    def add_tool_result(self, event: ToolCallResult) -> None:
        """Structured rendering by tool name (mirrors AgentDisplay panels)."""
        self.clear_welcome()
        log = self._log()
        tail = event.output_tail or ""
        name = event.name or ""
        if not event.ok:
            # Failure first, for every tool: the agent recovers (or not) from
            # the same error text; the transcript must never claim success.
            detail = (getattr(event, "error", "") or "").strip() or tail.strip()
            if not detail:
                detail = f"exit code {event.exit_code}" if event.exit_code is not None else "failed"
            lines = detail.splitlines()
            label = name or "tool"
            log.write(Text(f"✗ {label} failed: {lines[0][:160]}", style="red"))
            for line in lines[1:20]:
                log.write(Text(f"  {line[:160]}", style="dim"))
            if len(lines) > 20:
                log.write(Text(f"  ... ({len(lines) - 20} more lines)", style="dim"))
            self._tool_error_counts[label] = self._tool_error_counts.get(label, 0) + 1
            if self._tool_error_counts[label] == 3:
                log.write(Text(f"⚠ {label} has failed 3 times this run", style="yellow"))
            self._scroll_bottom()
            return
        if name == "execute":
            lines = tail.strip().splitlines() if tail.strip() else []
            if not lines:
                log.write(Text("✓ Command executed", style="green"))
            else:
                for line in lines[:20]:
                    log.write(Text(f"| {line[:120]}", style="dim"))
                if len(lines) > 20:
                    log.write(Text(f"| ... ({len(lines) - 20} more lines)", style="dim"))
                style = "green" if event.ok else "red"
                log.write(Text(f"✓ Command finished (exit: {event.exit_code})", style=style))
        elif name in ("write_file", "edit_file"):
            log.write(Text("✓ File saved", style="green"))
        elif name == "write_todos":
            log.write(Text("✓ Plan updated", style="green"))
        elif name == "web_search":
            if "error" not in tail.lower()[:100]:
                log.write(Text("✓ Search complete", style="green"))
        elif name == "task":
            log.write(Text("✓ Phase complete", style="green"))
        elif name in ("ls", "read_file", "grep", "glob"):
            pass  # call line already rendered at start; no content dump
        elif tail.strip():
            status = "ok" if event.ok else f"failed({event.exit_code})"
            log.write(Text(f"↳ {status}: {tail.strip()}", style="dim"))
        self._scroll_bottom()

    def write_catalog(self, lines: list[str]) -> None:
        log = self._log()
        log.write(Text("Available models", style="bold cyan"))
        for line in lines:
            log.write(Text(line))
        log.write("")
        self._scroll_bottom()
