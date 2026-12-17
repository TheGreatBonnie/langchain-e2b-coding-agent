"""Shared, dependency-light rendering helpers used by both the TUI and headless view."""
from __future__ import annotations

TOOL_ICONS = {
    "execute": "⚙️", "read_file": "📖", "write_file": "📝", "edit_file": "✏️",
    "write_todos": "📋", "web_search": "🌐", "glob": "🔍", "grep": "🔍",
    "ls": "📂", "task": "🎯",
}
TODO_STATUS_ICONS = {"pending": "○", "in_progress": "◐", "completed": "✓"}
TODO_STATUS_COLORS = {"pending": "white", "in_progress": "yellow", "completed": "green"}


def preview(text: str, limit: int = 80) -> str:
    """Collapse whitespace and truncate, appending an ellipsis when cut."""
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


def fmt_tokens(n: int) -> str:
    """Compact token count: 999 -> '999', 12345 -> '12.3k', 1200000 -> '1.2M'."""
    n = int(n or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def summarize_args(name: str, args: dict) -> str:
    """One-line, redacted-ish argument summary per tool."""
    if name == "execute":
        return preview(str(args.get("command", "")), 100)
    for key in ("file_path", "pattern", "query", "path", "description"):
        if key in args:
            return f"{key}={preview(str(args[key]), 80)}"
    return preview(str(args), 80)
