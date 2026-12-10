"""Agent bridge: protocol, scripted replay runner, and real Deep Agents runner."""
from __future__ import annotations
from dataclasses import dataclass
from typing import AsyncIterator, Protocol

from console.events import AgentEvent


@dataclass
class ApprovalDecision:
    approve: bool
    reason: str = ""


class SessionRunner(Protocol):
    def stream(self) -> AsyncIterator[AgentEvent]: ...
    def resume(self, decision: ApprovalDecision) -> AsyncIterator[AgentEvent]: ...
    async def cancel(self) -> None: ...


class ScriptedRunner:
    """Deterministic replay runner for demo mode and tests."""

    def __init__(self, events: list[AgentEvent]):
        self._events = events
        self.decisions: list[ApprovalDecision] = []
        self.cancelled = False

    async def stream(self) -> AsyncIterator[AgentEvent]:
        for event in self._events:
            if self.cancelled:
                return
            yield event

    async def resume(self, decision: ApprovalDecision) -> AsyncIterator[AgentEvent]:
        self.decisions.append(decision)
        return
        yield  # pragma: no cover - marks this as an async generator

    async def cancel(self) -> None:
        self.cancelled = True
