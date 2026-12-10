from dataclasses import dataclass
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static
from console.events import ApprovalRequested
from console.render import summarize_args

_RISKY = [("rm -rf", "recursive delete"), ("curl", "network fetch"), ("| sh", "pipes to shell"),
          ("sudo", "privilege escalation"), ("chmod 777", "world-writable")]

_PREVIEW_FIELDS = {
    "write_file": (("content", "content"),),
    "edit_file": (("old", "old_string"), ("new", "new_string")),
}


def _truncate_preview(text: str, max_chars: int = 500, max_lines: int = 20) -> str:
    lines = text.splitlines()[:max_lines]
    return "\n".join(lines)[:max_chars]


def risk_flags(name: str, args: dict) -> list[str]:
    flags: list[str] = []
    cmd = str(args.get("command", ""))
    low = cmd.lower()
    for token, label in _RISKY:
        if token in low:
            flags.append(f"{label} ({token})")
    path = str(args.get("file_path", ""))
    if name in ("write_file", "edit_file") and path and "/projects/" not in path:
        flags.append("writes outside projects/")
    return flags


@dataclass
class ApprovalResult:
    approve: bool
    reason: str = ""


class ApprovalScreen(ModalScreen[ApprovalResult]):
    # Focus the button, not the reason Input: otherwise the Input consumes
    # "a"/"d" as text and the screen bindings never fire.
    AUTO_FOCUS = "#approve"
    BINDINGS = [("a", "approve", "Approve"), ("d", "deny", "Deny"), ("escape", "deny", "Deny")]

    def __init__(self, request: ApprovalRequested):
        super().__init__()
        self.request = request

    def compose(self) -> ComposeResult:
        with Vertical(id="approval"):
            yield Static("⚠ Approval required", classes="title")
            for action in self.request.actions:
                name = action.get("name", "?")
                args = action.get("args", {}) or {}
                flags = risk_flags(name, args)
                yield Static(f"{name}: {summarize_args(name, args)}")
                for label, key in _PREVIEW_FIELDS.get(name, ()):
                    text = _truncate_preview(str(args.get(key, "") or ""))
                    if text:
                        yield Static(f"  {label}: {text}")
                for flag in flags:
                    yield Static(f"  risk: {flag}", classes="risk")
            yield Input(placeholder="deny reason (optional)", id="reason")
            yield Button("Approve (a)", id="approve", variant="success")
            yield Button("Deny (d)", id="deny", variant="error")

    def action_approve(self) -> None:
        self.dismiss(ApprovalResult(approve=True))

    def action_deny(self) -> None:
        reason = self.query_one("#reason", Input).value.strip()
        self.dismiss(ApprovalResult(approve=False, reason=reason))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.action_approve() if event.button.id == "approve" else self.action_deny()
