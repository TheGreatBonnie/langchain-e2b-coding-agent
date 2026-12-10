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


def summarize_args(name: str, args: dict) -> str:
    """One-line, redacted-ish argument summary per tool."""
    if name == "execute":
        return preview(str(args.get("command", "")), 100)
    for key in ("file_path", "pattern", "query", "path", "description"):
        if key in args:
            return f"{key}={preview(str(args[key]), 80)}"
    return preview(str(args), 80)
