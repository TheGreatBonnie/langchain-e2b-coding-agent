"""Home screen: true root screen shown before the main console (switch_screen).

UI layer: no langchain/deepagents/e2b imports. Submitting switches to the
main ConsoleScreen via OperatorConsole._enter_console; Esc switches empty.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Static, TextArea

from rich.text import Text

from console import commands
from console.events import AgentStatus
from console.models import region_of
from console.preflight import Check


# 3-row pixel font (block glyphs): terminals have fixed cells, so a "large
# font" is drawn from █ cells — cf. OpenCode's block-letter wordmark.
FONT = {
    "c": [" ██ ", "█  █", "█   ", "█  █", " ██ "],
    "o": [" ██ ", "█  █", "█  █", "█  █", " ██ "],
    "d": ["  ██", " █ █", "█  █", "█  █", "████"],
    "i": ["███ ", " █  ", " █  ", " █  ", "███ "],
    "n": ["█  █", "██ █", "█ █ ", "█  █", "█  █"],
    "g": [" ██ ", "█  █", "█   ", "█ ██", " ██ "],
    "-": ["    ", "    ", "████", "    ", "    "],
    "a": [" ██ ", "█  █", "████", "█  █", "█  █"],
    "e": ["████", "█   ", "████", "█   ", "████"],
    "t": ["████", " █  ", " █  ", " █  ", " █  "],
}

_MIN_PIXEL_WIDTH = 72


def wordmark_text(word: str = "coding-agent", split: int = 7) -> Text:
    """Render `word` as two-tone pixel-block text ('coding-' grey, rest white)."""
    glyph_w = len(next(iter(FONT.values()))[0])
    nrows = len(next(iter(FONT.values())))
    cell = glyph_w + 1  # glyph + one separating space
    rows = [""] * nrows
    for ch in word.lower():
        glyph = FONT[ch]
        for i in range(nrows):
            rows[i] += glyph[i].ljust(glyph_w) + " "
    split_cells = split * cell
    text = Text()
    for i, row in enumerate(rows):
        if i:
            text.append("\n")
        text.append(row[:split_cells], style="#9e9e9e")
        text.append(row[split_cells:], style="white")
    return text


class HomeScreen(Screen):
    """Centered startup screen: logo, environment checks, task input."""

    AUTO_FOCUS = "#home-input"
    BINDINGS = [Binding("enter", "submit_home", "Run", priority=True),
                Binding("ctrl+enter", "submit_home", "Run"),
                ("escape", "cancel", "Skip to console")]

    def __init__(self, checks: list[Check], model_alias: str, examples: list[str],
                 project_name: str | None = None):
        super().__init__()
        self.checks = checks
        self.model_alias = model_alias
        self.examples = examples
        self.project_name = project_name

    def compose(self) -> ComposeResult:
        # OpenCode-style home: wordmark only above the input; the model line
        # and everything else sit underneath it.
        with Vertical(id="home"):
            yield Static(self._logo_renderable(), classes="logo", id="home-logo")
            with Vertical(id="home-prompt"):
                yield TextArea("", id="home-input", placeholder="Describe a task…",
                             show_line_numbers=False, soft_wrap=True)
                yield Static(
                    self._model_line_text(),
                    classes="muted", id="home-model",
                )
            yield Static("", id="home-catalog")
            yield Static(
                "enter run · /model switch model · esc skip · ctrl+q quit",
                classes="muted",
            )

    def on_mount(self) -> None:
        # Workaround (Textual 8.2.8): the default screen never receives a
        # result callback, but switch_screen unconditionally pops one from
        # the outgoing screen. Seed a dummy so home -> main switching works.
        callbacks = getattr(self, "_result_callbacks", None)
        if callbacks is not None and not callbacks:
            self._push_result_callback(self, None, None)

    def _logo_renderable(self, width: int | None = None):
        w = width if width is not None else (self.size.width if self.is_mounted else 0)
        if w and w < _MIN_PIXEL_WIDTH:
            return "coding-agent"
        return wordmark_text()

    def on_resize(self, event) -> None:
        try:
            logo = self.query_one("#home-logo", Static)
        except Exception:  # noqa: BLE001 - resize before compose completes
            return
        logo.update(self._logo_renderable(event.size.width))

    def _model_line_text(self) -> str:
        return f"model: {self.model_alias} · project: {self.project_name or '(empty)'}"

    def _refresh_model_line(self) -> None:
        self.query_one("#home-model", Static).update(self._model_line_text())

    def set_model(self, alias: str) -> None:
        self.model_alias = alias
        self._refresh_model_line()

    def set_project(self, name: str) -> None:
        self.project_name = name
        self._refresh_model_line()

    def _show_catalog(self) -> None:
        app = self.app
        models = getattr(app, "models", {}) or {}
        if not models:
            text = "No Nebius models configured — set NEBIUS_* in .env"
        else:
            lines = []
            for alias, spec in sorted(models.items()):
                marker = "●" if alias == getattr(app, "current_alias", None) else "○"
                lines.append(f"{marker} {alias:<20} {spec.model}  [{region_of(spec.base_url)}]")
            text = "\n".join(lines)
        self.query_one("#home-catalog", Static).update(text)

    def _submit_text(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        cmd = commands.parse(text, AgentStatus.IDLE)
        if cmd.kind == "model":
            # Stay on home: picker pushes over home and pops back on dismiss;
            # direct alias applies in place. No root switch.
            self.app._change_model(cmd.arg)
            return
        if cmd.kind == "models":
            self._show_catalog()
            return
        if cmd.kind == "project":
            self.app._change_project(cmd.arg)
            return
        self.app._enter_console(text)

    def action_submit_home(self) -> None:
        self._submit_text(self.query_one("#home-input", TextArea).text)

    def action_cancel(self) -> None:
        self.app._enter_console("")
