from dataclasses import dataclass
from pathlib import Path

from rich.syntax import Syntax
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, RichLog, Static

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


def _truncate_preview(text: str, max_lines: int = 2000) -> tuple[str, int]:
    """Bound preview text by line count (full text otherwise scrolls);
    returns (shown, remaining_line_count)."""
    lines = text.splitlines()
    return "\n".join(lines[:max_lines]), max(0, len(lines) - max_lines)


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
    always: bool = False


class ApprovalScreen(ModalScreen[ApprovalResult]):
    # Focus the button, not the reason Input: otherwise the Input consumes
    # "a"/"d" as text and the screen bindings never fire.
    AUTO_FOCUS = "#approve"
    BINDINGS = [("a", "approve", "Approve"), ("A", "always", "Allow always"),
                ("d", "deny", "Deny"), ("escape", "deny", "Deny"),
                ("down", "scroll_preview(3)", "Scroll preview down"),
                ("up", "scroll_preview(-3)", "Scroll preview up"),
                ("pagedown", "scroll_preview(10)", "Page preview down"),
                ("pageup", "scroll_preview(-10)", "Page preview up"),
                ("e", "toggle_expand", "Expand preview")]

    def __init__(self, request: ApprovalRequested):
        super().__init__()
        self.request = request
        self._previews: list[tuple[RichLog, str, str]] = []
        self._expanded = False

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
                    panel = RichLog(
                        classes=f"approval-preview preview-{label}",
                        auto_scroll=False, wrap=False, min_width=1,
                    )
                    # RichLog is a real scroll viewport: cap visible rows,
                    # keep the full (capped-at-2000-lines) text scrollable.
                    panel.styles.height = min(max(1, len(text.splitlines())), 14)
                    self._previews.append((panel, text, language))
                    yield panel
                    if remaining:
                        yield Static(f"… ({remaining} more lines not loaded)",
                                     classes="preview-more")
                for flag in risk_flags(name, args):
                    yield Static(f"⚠ risk: {flag}", classes="risk")
            yield Static("Deny reason (optional) — sent to the agent if you deny",
                         classes="reason-label")
            approve_label = "Approve all (a)" if len(actions) > 1 else "Approve (a)"
            with Horizontal(id="decision-bar"):
                yield Input(placeholder="deny reason (optional)", id="reason")
                yield Button("Deny (d)", id="deny")
                yield Button("Allow always (A)", id="always")
                yield Button(approve_label, id="approve")
            with Horizontal(classes="modal-footer"):
                yield Static("a approve · A allow always · d / esc deny · ↓↑ scroll preview · e expand",
                             classes="hints")

    def on_mount(self) -> None:
        for panel, text, language in self._previews:
            panel.write(Syntax(text, language, theme="ansi_dark", word_wrap=False))

    def action_scroll_preview(self, amount: int = 3) -> None:
        for panel in self.query(".approval-preview"):
            try:
                panel.scroll_relative(y=int(amount), animate=False)
            except Exception:  # noqa: BLE001 - panel may not grip yet
                pass

    def action_toggle_expand(self) -> None:
        self._expanded = not self._expanded
        expanded_cap = max(14, int(self.size.height * 0.6)) if self._expanded else 14
        for panel in self.query(".approval-preview"):
            total = panel.virtual_size.height
            panel.styles.height = max(1, min(total, expanded_cap))

    def action_approve(self) -> None:
        self.dismiss(ApprovalResult(approve=True))

    def action_always(self) -> None:
        self.dismiss(ApprovalResult(approve=True, always=True))

    def action_deny(self) -> None:
        reason = self.query_one("#reason", Input).value.strip()
        self.dismiss(ApprovalResult(approve=False, reason=reason))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "reason":
            self.action_deny()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "approve":
            self.action_approve()
        elif event.button.id == "always":
            self.action_always()
        else:
            self.action_deny()
