"""Home screen: true root screen shown before the main console (switch_screen).

UI layer: no langchain/deepagents/e2b imports. Submitting switches to the
main ConsoleScreen via OperatorConsole._enter_console; Esc switches empty.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Input, Static

from console.preflight import Check


class HomeScreen(Screen):
    """Centered startup screen: logo, environment checks, task input."""

    AUTO_FOCUS = "#home-input"
    BINDINGS = [("escape", "cancel", "Skip to console")]

    def __init__(self, checks: list[Check], model_alias: str, examples: list[str]):
        super().__init__()
        self.checks = checks
        self.model_alias = model_alias
        self.examples = examples

    def compose(self) -> ComposeResult:
        with Vertical(id="home"):
            yield Static("coding-agent", classes="logo")
            for c in self.checks:
                marker = "✓" if c.ok else "✗"
                yield Static(f"{marker} {c.label}  {c.detail}", classes="muted")
            yield Static(
                f"model: {self.model_alias}   sandbox: not connected (created on first run)",
                classes="muted",
            )
            yield Input(placeholder="Describe a task…", id="home-input")
            for example in self.examples:
                yield Static(f"• {example}", classes="muted")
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

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.app._enter_console(event.value.strip())

    def action_cancel(self) -> None:
        self.app._enter_console("")
