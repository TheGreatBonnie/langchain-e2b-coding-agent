"""Home screen: true root screen shown before the main console (switch_screen).

UI layer: no langchain/deepagents/e2b imports. Submitting switches to the
main ConsoleScreen via OperatorConsole._enter_console; Esc switches empty.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Input, Static

from console import commands
from console.events import AgentStatus
from console.models import region_of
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
        # OpenCode-style home: wordmark only above the input; the model line
        # and everything else sit underneath it.
        with Vertical(id="home"):
            yield Static("coding-agent", classes="logo")
            yield Input(placeholder="Describe a task…", id="home-input")
            yield Static(
                f"model: {self.model_alias}   sandbox: not connected (created on first run)",
                classes="muted", id="home-model",
            )
            yield Static("", id="home-catalog")
            for c in self.checks:
                marker = "✓" if c.ok else "✗"
                yield Static(f"{marker} {c.label}  {c.detail}", classes="muted")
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

    def set_model(self, alias: str) -> None:
        self.model_alias = alias
        self.query_one("#home-model", Static).update(
            f"model: {alias}   sandbox: not connected (created on first run)")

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

    def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        cmd = commands.parse(text, AgentStatus.IDLE)
        if cmd.kind == "model":
            # Stay on home: picker pushes over home and pops back on dismiss;
            # direct alias applies in place. No root switch.
            self.app._change_model(cmd.arg)
            return
        if cmd.kind == "models":
            self._show_catalog()
            return
        self.app._enter_console(text)

    def action_cancel(self) -> None:
        self.app._enter_console("")
