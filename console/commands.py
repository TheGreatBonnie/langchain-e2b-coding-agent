"""Slash-command parsing shared by the TUI input pane and tests."""
from __future__ import annotations
from dataclasses import dataclass
from console.events import AgentStatus


@dataclass(frozen=True)
class Command:
    kind: str
    arg: str = ""


def parse(text: str, status: AgentStatus) -> Command:
    raw = text.strip()
    if not raw:
        return Command("noop")
    if raw.startswith("/"):
        head, _, rest = raw[1:].partition(" ")
        head = head.lower()
        if head in {"cancel", "quit", "connect", "demo", "help", "models", "sessions", "new"}:
            return Command(head)
        if head in {"diff", "steer", "model", "project"}:
            return Command(head, rest.strip())
        return Command("help", raw)
    return Command("steer" if status == AgentStatus.RUNNING else "task", raw)
