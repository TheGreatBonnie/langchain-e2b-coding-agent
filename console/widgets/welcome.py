from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static
from console.preflight import Check


def welcome_text(checks: list[Check], examples: list[str]) -> str:
    lines = ["👋 Welcome to the Coding Agent Console", "",
             "Environment:"]
    for c in checks:
        lines.append(f"  {'✓' if c.ok else '✗'} {c.label}  {c.detail}")
    lines += ["", "Try a task:"]
    lines += [f"  • {e}" for e in examples]
    lines += ["", "First run? Press F1 for the tour."]
    return "\n".join(lines)


class FirstRunScreen(ModalScreen[None]):
    BINDINGS = [("enter", "dismiss", "Got it"), ("escape", "dismiss", "Close")]

    def compose(self) -> ComposeResult:
        with Vertical(id="first-run"):
            yield Static("Welcome to the Operator Console", classes="title")
            yield Static("1. Connect a sandbox (ctrl+g)\n2. Describe a task\n"
                         "3. Approve or deny risky tool calls (execute/write/edit)")
            yield Button("Got it", id="ok")

    def action_dismiss(self) -> None:
        self.dismiss(None)

    # Focused Button consumes Enter (posts Button.Pressed); route it to dismiss.
    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.action_dismiss()
