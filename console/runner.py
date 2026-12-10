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


from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from console.diff_backend import DiffTrackingBackend
from console.events import (
    AgentError, AgentFinished, AgentStarted, ApprovalRequested, DiffProduced,
    Message, PlanUpdated, ToolCallResult, ToolCallStarted,
)
from console.render import preview, summarize_args

GATED_TOOLS = {"execute": True, "write_file": True, "edit_file": True}


def _resume_command(approve: bool, reason: str) -> Command:
    if approve:
        return Command(resume={"decisions": [{"type": "approve"}]})
    return Command(resume={"decisions": [{
        "type": "reject",
        "message": reason or "User rejected this action. Do not retry it unless asked.",
    }]})


def _snapshot_to_events(snapshot: dict, seen_ids: set[str]) -> list[AgentEvent]:
    """Normalize one LangGraph state snapshot into AgentEvents (dedup by message id)."""
    events: list[AgentEvent] = []

    interrupt = snapshot.get("__interrupt__")
    if interrupt:
        first = interrupt[0]
        value = getattr(first, "value", first.get("value", {})) if isinstance(first, dict) else first.value
        iid = getattr(first, "id", None) or (first.get("id") if isinstance(first, dict) else None) or "interrupt"
        events.append(ApprovalRequested(
            interrupt_id=str(iid),
            actions=list(value.get("action_requests", [])),
            review_configs=list(value.get("review_configs", [])),
        ))
        return events

    for msg in snapshot.get("messages", []):
        mid = getattr(msg, "id", None) or (msg.get("id") if isinstance(msg, dict) else None)
        if mid and mid in seen_ids:
            continue
        if mid:
            seen_ids.add(mid)
        role = getattr(msg, "type", None) or (msg.get("type") if isinstance(msg, dict) else "ai")
        content = getattr(msg, "content", None) if not isinstance(msg, dict) else msg.get("content")
        text = content if isinstance(content, str) else ""
        if role in ("ai", "assistant") and text.strip():
            events.append(Message(role="assistant", text=text))
        tool_calls = getattr(msg, "tool_calls", None) or (msg.get("tool_calls") if isinstance(msg, dict) else None) or []
        for tc in tool_calls:
            name = tc.get("name", "unknown")
            events.append(ToolCallStarted(
                id=tc.get("id", ""), name=name, args_preview=summarize_args(name, tc.get("args", {}))))
        if role == "tool":
            ok = getattr(msg, "status", "success") != "error"
            events.append(ToolCallResult(id=str(mid or ""), ok=ok, output_tail=preview(text, 200)))

    todos = snapshot.get("todos")
    if todos:
        events.append(PlanUpdated(todos=list(todos)))
    return events


class RealRunner:
    """Bridges create_deep_agent + E2B to the AgentEvent stream."""

    def __init__(self, model, sandbox, backend, *, memory=None, skills=None,
                 tools=None, subagents=None, session_id: str = "session", build_graph: bool = True):
        from deepagents import create_deep_agent
        self._session_id = session_id
        self._model_name = getattr(model, "model_name", None) or getattr(model, "model", "model")
        self._cancelled = False
        self._task = ""
        self._config = {"configurable": {"thread_id": session_id}}
        self._seen: set[str] = set()
        self._diff_queue: list[AgentEvent] = []
        self.backend = DiffTrackingBackend(backend, self._diff_queue.append)
        self._graph = None
        if build_graph:
            self._graph = create_deep_agent(
                model=model, memory=memory, skills=skills, tools=tools or [],
                subagents=subagents or [], backend=self.backend,
                interrupt_on=GATED_TOOLS, checkpointer=InMemorySaver(),
            )

    def _handle_diff(self, event: DiffProduced) -> None:
        self._diff_queue.append(event)

    def _drain_diffs(self) -> list[AgentEvent]:
        out, self._diff_queue[:] = list(self._diff_queue), []
        return out

    async def stream(self) -> AsyncIterator[AgentEvent]:
        yield AgentStarted(session_id=self._session_id, task=self._task, model=str(self._model_name))
        try:
            async for snapshot in self._graph.astream(
                {"messages": [("user", self._task)]},
                stream_mode="values", config=self._config):
                interrupted = False
                for e in self._drain_diffs():
                    yield e
                for e in _snapshot_to_events(snapshot, self._seen):
                    interrupted = interrupted or isinstance(e, ApprovalRequested)
                    yield e
                if interrupted:
                    return
        except Exception as exc:  # noqa: BLE001
            yield AgentError(message=str(exc))

    async def resume(self, decision: ApprovalDecision) -> AsyncIterator[AgentEvent]:
        for d in self._drain_diffs():
            yield d
        async for snapshot in self._graph.astream(
            _resume_command(decision.approve, decision.reason),
            stream_mode="values", config=self._config):
            interrupted = False
            for e in self._drain_diffs():
                yield e
            for e in _snapshot_to_events(snapshot, self._seen):
                interrupted = interrupted or isinstance(e, ApprovalRequested)
                yield e
            if interrupted:
                return

    async def cancel(self) -> None:
        self._cancelled = True
