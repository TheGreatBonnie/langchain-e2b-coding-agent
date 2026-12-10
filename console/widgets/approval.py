from dataclasses import dataclass
from pathlib import Path

from rich.syntax import Syntax
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static

from console.events import ApprovalRequested
from console.render import TOOL_ICONS, summarize_args

_RISKY = [("rm -rf", "recursive delete"), ("curl", "network fetch"), ("| sh", "pipes to shell"),
          ("sudo", "privilege escalation"), ("chmod 777", "world-writable")]

_PREVIEW_FIELDS = {
    "execute": (("command", "command"),),
    "write_file": (("content", "content"),),
    "edit_file": (("old", "old_string"), ("new", "new_string")),
}

_LANG_BY_SUFFIX = {
    ".py": "python", ".js": "javascript", ".ts": "typescript", ".tsx": "tsx",
    ".jsx": "jsx", ".json": "json", ".md": "markdown", ".toml": "toml",
    ".yaml": "yaml", ".yml": "yaml", ".sh": "bash", ".css": "css", ".html": "html",
}


def _truncate_preview(text: str, max_chars: int = 500, max_lines: int = 20) -> tuple[str, int]:
    """Bound preview text; returns (shown, remaining_line_count)."""
    lines = text.splitlines()
    shown = "\n".join(lines[:max_lines])[:max_chars]
    return shown, max(0, len(lines) - max_lines)


def _language_for(path: str, default: str = "text") -> str:
    return _LANG_BY_SUFFIX.get(Path(str(path)).suffix.lower(), default)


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
        actions = self.request.actions or [{}]
        with Vertical(id="approval"):
            yield Static("⚠ Approval required", classes="title")
            for idx, action in enumerate(actions, start=1):
                name = action.get("name", "?")
                args = action.get("args", {}) or {}
                icon = TOOL_ICONS.get(name, "⚙️")
                header = f"{icon} {name}"
                if len(actions) > 1:
                    header += f"  ·  Action {idx}/{len(actions)}"
                yield Static(header, classes="action-header")
                if name != "execute":
                    summary = summarize_args(name, args)
                    if summary:
                        yield Static(summary, classes="action-summary")
                for label, key in _PREVIEW_FIELDS.get(name, ()):
                    text, remaining = _truncate_preview(str(args.get(key, "") or ""))
                    if not text:
                        continue
                    language = "bash" if name == "execute" else _language_for(args.get("file_path", ""))
                    yield Static(f"{label}:", classes="preview-label")
                    panel = Static(
                        Syntax(text, language, theme="ansi_dark", word_wrap=False),
                        classes=f"approval-preview preview-{label}",
                    )
                    # Static auto-height ignores max-height: size explicitly
                    # (fit short previews, cap long ones) and scroll the rest.
                    panel.styles.height = min(max(1, len(text.splitlines())), 14)
                    yield panel
                    if remaining:
                        yield Static(f"… ({remaining} more lines)", classes="preview-more")
                for flag in risk_flags(name, args):
                    yield Static(f"⚠ risk: {flag}", classes="risk")
            yield Static("Deny reason (optional) — sent to the agent if you deny",
                         classes="reason-label")
            approve_label = "Approve all (a)" if len(actions) > 1 else "Approve (a)"
            with Horizontal(id="decision-bar"):
                yield Input(placeholder="deny reason (optional)", id="reason")
                yield Button("Deny (d)", id="deny")
                yield Button(approve_label, id="approve")
            yield Static("a approve · d / esc deny", classes="hints")

    def action_approve(self) -> None:
        self.dismiss(ApprovalResult(approve=True))

    def action_deny(self) -> None:
        reason = self.query_one("#reason", Input).value.strip()
        self.dismiss(ApprovalResult(approve=False, reason=reason))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "reason":
            self.action_deny()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.action_approve() if event.button.id == "approve" else self.action_deny()
