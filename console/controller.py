"""Console-side state machine coordinating a single active run."""
from __future__ import annotations
import asyncio
import inspect
from typing import AsyncIterator, Callable

from console.events import (
    AgentError, AgentEvent, AgentFinished, AgentStatus, ApprovalRequested, PlanUpdated,
    ProgressMessage, ToolCallResult, UserMessage,
)
from console.progress import reset_progress_callback, set_progress_callback
from console.runner import ApprovalDecision, SessionRunner, _error_kind
from console.sandbox import SandboxSetupError


def _to_agent_error(exc: Exception, stage: str = "factory") -> AgentError:
    """Map a raised exception to a classified AgentError.

    SandboxSetupError keeps its provisioning stage (kind="setup"); anything
    else is classified by exception type (sandbox/model/fatal)."""
    if isinstance(exc, SandboxSetupError):
        return AgentError(message=exc.message, kind="setup", stage=exc.stage)
    return AgentError(message=str(exc), kind=_error_kind(exc), stage=stage)


class AgentController:
    def __init__(self, runner_factory: Callable[[str], SessionRunner]):
        self._factory = runner_factory
        self.status = AgentStatus.IDLE
        self.todos: list[dict] = []
        self.original_task = ""
        self.instruction_history: list[str] = []
        self.last_error: str | None = None
        self.tool_error_count = 0
        self.last_tool_error = ""
        self._counted_tool_errors: set[str] = set()
        self.last_brief: str | None = None
        self._runner: SessionRunner | None = None

    def _apply(self, event: AgentEvent) -> None:
        if isinstance(event, ApprovalRequested):
            self.status = AgentStatus.AWAITING_APPROVAL
        elif isinstance(event, PlanUpdated):
            self.todos = event.todos
        elif isinstance(event, ToolCallResult):
            if not event.ok:
                # Recoverable: the agent sees the error itself and continues.
                # _apply runs twice per event (controller stream + app), so
                # count each failed tool call once, by id.
                key = event.id or repr((event.name, event.error, event.output_tail))
                if key not in self._counted_tool_errors:
                    self._counted_tool_errors.add(key)
                    self.tool_error_count += 1
                lines = (event.error or event.output_tail).strip().splitlines()
                first = lines[0][:120] if lines else ""
                self.last_tool_error = f"{event.name or 'tool'}: {first}"
        elif isinstance(event, AgentFinished):
            self.status = AgentStatus.FINISHED
        elif isinstance(event, AgentError):
            self.status = AgentStatus.ERROR
            self.last_error = event.message

    def invalidate_runner(self) -> None:
        """Drop the cached runner so the next start rebuilds (e.g. after a
        model change, which must apply to the next run)."""
        self._runner = None

    async def _build_runner(self, task: str, progress_queue=None) -> SessionRunner:
        """Build a runner without blocking the event loop.

        Real factories do synchronous network work (E2B create + uploads);
        running them inline freezes the UI (no repaints) for seconds.
        Async factories are awaited directly; sync ones run in a thread.
        `progress_queue` (thread-safe) receives emit_progress() messages
        from factory/creator code via contextvar (copied into the thread)."""
        token = set_progress_callback(progress_queue.put if progress_queue is not None else None)
        try:
            if inspect.iscoroutinefunction(self._factory):
                return await self._factory(task)
            return await asyncio.to_thread(self._factory, task)
        finally:
            reset_progress_callback(token)

    async def _build_with_progress(self, task: str, result_box: list) -> AsyncIterator[AgentEvent]:
        """Yield ProgressMessages while the factory runs; append runner to box."""
        import queue as _queue

        q: _queue.Queue[str] = _queue.Queue()
        build = asyncio.create_task(self._build_runner(task, q))
        while not build.done():
            try:
                yield ProgressMessage(text=q.get_nowait())
            except _queue.Empty:
                await asyncio.sleep(0.05)
        while not q.empty():
            yield ProgressMessage(text=q.get_nowait())
        result_box.append(await build)

    async def start(self, task: str) -> AsyncIterator[AgentEvent]:
        if self.status in (AgentStatus.RUNNING, AgentStatus.AWAITING_APPROVAL, AgentStatus.CANCELLING):
            yield AgentError(message="busy")
            return
        self.original_task = task
        self.instruction_history.clear()
        self.tool_error_count = 0
        self.last_tool_error = ""
        self._counted_tool_errors.clear()
        self.status = AgentStatus.RUNNING
        try:
            yield UserMessage(text=task)
            if self._runner is not None and hasattr(self._runner, "continue_with"):
                # Same session: follow-ups ("continue", refinements) continue
                # the existing graph/checkpointer instead of starting a
                # context-free agent in the same sandbox.
                async for event in self._runner.continue_with(task):
                    self._apply(event)
                    yield event
            else:
                _box: list = []
                async for _p in self._build_with_progress(task, _box):
                    yield _p
                self._runner = _box[0]
                async for event in self._runner.stream():
                    self._apply(event)
                    yield event
        except Exception as exc:  # noqa: BLE001 - factory/stream failures must surface as events
            error = _to_agent_error(exc)
            self._apply(error)
            yield error

    async def approve(self, approved: bool, reason: str = "", always: bool = False) -> AsyncIterator[AgentEvent]:
        if self.status != AgentStatus.AWAITING_APPROVAL or self._runner is None:
            yield AgentError(message="no pending approval")
            return
        self.status = AgentStatus.RUNNING
        try:
            async for event in self._runner.resume(ApprovalDecision(approve=approved, reason=reason, always=always)):
                self._apply(event)
                yield event
        except Exception as exc:  # noqa: BLE001
            error = _to_agent_error(exc)
            self._apply(error)
            yield error

    def set_permissions(self, rules) -> None:
        setter = getattr(getattr(self, "_runner", None), "set_permissions", None)
        if callable(setter):
            setter(rules)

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
        self.tool_error_count = 0
        self.last_tool_error = ""
        self._counted_tool_errors.clear()
        self.status = AgentStatus.RUNNING
        try:
            yield UserMessage(text=instruction)
            if self._runner is not None and hasattr(self._runner, "continue_with"):
                # Same session: the brief continues the existing graph
                # (checkpointer context survives the cancel) instead of
                # rebuilding a context-free runner.
                async for event in self._runner.continue_with(brief):
                    self._apply(event)
                    yield event
            else:
                _box = []
                async for _p in self._build_with_progress(brief, _box):
                    yield _p
                self._runner = _box[0]
                async for event in self._runner.stream():
                    self._apply(event)
                    yield event
        except Exception as exc:  # noqa: BLE001
            error = _to_agent_error(exc)
            self._apply(error)
            yield error

    async def cancel(self) -> None:
        self.status = AgentStatus.CANCELLING
        if self._runner is not None:
            await self._runner.cancel()
        self.status = AgentStatus.IDLE
