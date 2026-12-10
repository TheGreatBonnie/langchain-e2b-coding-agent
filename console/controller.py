"""Console-side state machine coordinating a single active run."""
from __future__ import annotations
import asyncio
import inspect
from typing import AsyncIterator, Callable

from console.events import (
    AgentError, AgentEvent, AgentFinished, AgentStatus, ApprovalRequested, PlanUpdated,
    UserMessage,
)
from console.runner import ApprovalDecision, SessionRunner


class AgentController:
    def __init__(self, runner_factory: Callable[[str], SessionRunner]):
        self._factory = runner_factory
        self.status = AgentStatus.IDLE
        self.todos: list[dict] = []
        self.original_task = ""
        self.instruction_history: list[str] = []
        self.last_error: str | None = None
        self.last_brief: str | None = None
        self._runner: SessionRunner | None = None

    def _apply(self, event: AgentEvent) -> None:
        if isinstance(event, ApprovalRequested):
            self.status = AgentStatus.AWAITING_APPROVAL
        elif isinstance(event, PlanUpdated):
            self.todos = event.todos
        elif isinstance(event, AgentFinished):
            self.status = AgentStatus.FINISHED
        elif isinstance(event, AgentError):
            self.status = AgentStatus.ERROR
            self.last_error = event.message

    async def _build_runner(self, task: str) -> SessionRunner:
        """Build a runner without blocking the event loop.

        Real factories do synchronous network work (E2B create + uploads);
        running them inline freezes the UI (no repaints) for seconds.
        Async factories are awaited directly; sync ones run in a thread."""
        if inspect.iscoroutinefunction(self._factory):
            return await self._factory(task)
        return await asyncio.to_thread(self._factory, task)

    async def start(self, task: str) -> AsyncIterator[AgentEvent]:
        if self.status in (AgentStatus.RUNNING, AgentStatus.AWAITING_APPROVAL, AgentStatus.CANCELLING):
            yield AgentError(message="busy")
            return
        self.original_task = task
        self.instruction_history.clear()
        self.status = AgentStatus.RUNNING
        try:
            yield UserMessage(text=task)
            self._runner = await self._build_runner(task)
            async for event in self._runner.stream():
                self._apply(event)
                yield event
        except Exception as exc:  # noqa: BLE001 - factory/stream failures must surface as events
            error = AgentError(message=str(exc))
            self._apply(error)
            yield error

    async def approve(self, approved: bool, reason: str = "") -> AsyncIterator[AgentEvent]:
        if self.status != AgentStatus.AWAITING_APPROVAL or self._runner is None:
            yield AgentError(message="no pending approval")
            return
        self.status = AgentStatus.RUNNING
        try:
            async for event in self._runner.resume(ApprovalDecision(approve=approved, reason=reason)):
                self._apply(event)
                yield event
        except Exception as exc:  # noqa: BLE001
            error = AgentError(message=str(exc))
            self._apply(error)
            yield error

    def _build_brief(self, instruction: str) -> str:
        progress = "; ".join(self.instruction_history) or "(none)"
        return (
            f"ORIGINAL TASK: {self.original_task}\n"
            f"OPERATOR INSTRUCTIONS: {progress}\n"
            f"NEW INSTRUCTION: {instruction}"
        )

    async def steer(self, instruction: str) -> AsyncIterator[AgentEvent]:
        if self._runner is not None:
            await self._runner.cancel()
        self.instruction_history.append(instruction)
        self.last_brief = self._build_brief(instruction)
        brief = self.last_brief
        self.status = AgentStatus.RUNNING
        try:
            yield UserMessage(text=instruction)
            self._runner = await self._build_runner(brief)
            async for event in self._runner.stream():
                self._apply(event)
                yield event
        except Exception as exc:  # noqa: BLE001
            error = AgentError(message=str(exc))
            self._apply(error)
            yield error

    async def cancel(self) -> None:
        self.status = AgentStatus.CANCELLING
        if self._runner is not None:
            await self._runner.cancel()
        self.status = AgentStatus.IDLE
