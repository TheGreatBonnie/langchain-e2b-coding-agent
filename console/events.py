"""Typed event stream between the agent layer and the UI."""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum


class AgentStatus(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    CANCELLING = "cancelling"
    FINISHED = "finished"
    ERROR = "error"


@dataclass(frozen=True)
class AgentEvent:
    pass


@dataclass(frozen=True)
class AgentStarted(AgentEvent):
    session_id: str
    task: str
    model: str
    sandbox_id: str | None = None


@dataclass(frozen=True)
class Message(AgentEvent):
    role: str
    text: str
    id: str | None = None


@dataclass(frozen=True)
class MessageDelta(AgentEvent):
    """Incremental text chunk for an in-progress assistant message."""
    id: str
    text: str


@dataclass(frozen=True)
class UserMessage(AgentEvent):
    """The operator's submitted query/steering instruction (chat echo)."""
    text: str


@dataclass(frozen=True)
class ProgressMessage(AgentEvent):
    """Human-readable progress narration (sandbox setup, uploads, ...)."""
    text: str


@dataclass(frozen=True)
class PlanUpdated(AgentEvent):
    todos: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class ToolCallStarted(AgentEvent):
    id: str
    name: str
    args_preview: str = ""


@dataclass(frozen=True)
class ToolCallResult(AgentEvent):
    id: str
    ok: bool
    exit_code: int | None = None
    output_tail: str = ""
    name: str = ""
    error: str = ""  # unflattened failure text (output_tail is a flat preview)
    path: str = ""  # file_path arg of the originating tool call, when known


@dataclass(frozen=True)
class DiffProduced(AgentEvent):
    path: str
    unified_diff: str
    added: int = 0
    removed: int = 0


@dataclass(frozen=True)
class ApprovalRequested(AgentEvent):
    interrupt_id: str
    actions: list[dict] = field(default_factory=list)
    review_configs: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class AgentFinished(AgentEvent):
    text: str = ""
    duration_s: float = 0.0
    # Why the stream ended: "completed" (final text seen), "stopped_no_message"
    # (generator exhausted with no assistant text), or "" (scripted/legacy).
    reason: str = ""
    tool_error_count: int = 0
    last_error: str = ""
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class AgentError(AgentEvent):
    message: str = ""
    # fatal | sandbox | model | setup — setup errors also carry the stage
    # ("create", "upload_project", ...) where the failure happened.
    kind: str = "fatal"
    stage: str = ""
