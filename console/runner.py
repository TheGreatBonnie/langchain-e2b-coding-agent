"""Agent bridge: protocol, scripted replay runner, and real Deep Agents runner."""
from __future__ import annotations
import inspect
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import AsyncIterator, Protocol

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from langchain_core.messages import AIMessageChunk, ToolMessage

from console.diff_backend import DiffTrackingBackend
from console.events import (
    AgentError, AgentEvent, AgentFinished, AgentStarted, ApprovalRequested,
    DiffProduced, Message, MessageDelta, PlanUpdated, ToolCallResult, ToolCallStarted,
)
from console.models import ModelSpec
from console.permissions import PermissionRules, external_dir_for, tool_call_action
from console.render import preview, summarize_args


@dataclass
class ApprovalDecision:
    approve: bool
    reason: str = ""
    always: bool = False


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


GATED_TOOLS = {"execute": True, "write_file": True, "edit_file": True, "read_file": True}


def _resume_command(approve: bool, reason: str, count: int = 1) -> Command:
    count = max(1, int(count))
    if approve:
        return Command(resume={"decisions": [{"type": "approve"} for _ in range(count)]})
    message = reason or "User rejected this action. Do not retry it unless asked."
    return Command(resume={"decisions": [
        {"type": "reject", "message": message} for _ in range(count)
    ]})


def _field(obj, name, default=None):
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


def _content_text(content) -> str:
    """Extract plain text from message content: str, or blocks (dict/object/str)."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, (list, tuple)):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
            else:
                text = getattr(block, "text", None)
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    text = getattr(content, "text", None)
    return text if isinstance(text, str) else ""


_EXIT_CODE_RE = re.compile(r"\[Command (?:failed|succeeded) with exit code (-?\d+)\]")


def _error_kind(exc: BaseException) -> str:
    """Classify a fatal exception for stage-tagged display."""
    mod = type(exc).__module__ or ""
    name = type(exc).__name__
    if "e2b" in mod or "Sandbox" in name:
        return "sandbox"
    if ("openai" in mod or "langchain_openai" in mod
            or any(k in name for k in ("APIError", "RateLimit", "Authentication", "APIConnection"))):
        return "model"
    return "fatal"


def _first_line(text: str, limit: int = 120) -> str:
    lines = (text or "").strip().splitlines()
    return (lines[0] if lines else "")[:limit]


def _messages_to_events(messages, seen_ids: set[str],
                        tool_names: dict[str, str] | None = None,
                        tool_paths: dict[str, str] | None = None,
                        usage: dict[str, int] | None = None) -> list[AgentEvent]:
    """Normalize individual messages (values snapshots and updates alike).

    Tool failures are derived from every signal available: message status,
    additional_kwargs exit code, the ``[Command failed with exit code N]``
    marker the filesystem middleware embeds in execute output (its
    ToolMessages are always status=success), and sandbox-exception output
    strings. The error text is kept unflattened (multi-line) in
    ``ToolCallResult.error``; ``output_tail`` remains the flat preview.
    Tool names fall back to the id->name map built from earlier tool calls
    (some ToolMessages, e.g. subagent results, arrive nameless)."""
    if tool_names is None:
        tool_names = {}  # local: infer within this batch at least
    if tool_paths is None:
        tool_paths = {}
    events: list[AgentEvent] = []

    for msg in messages:
        mid = _field(msg, "id")
        if mid and mid in seen_ids:
            continue
        if mid:
            seen_ids.add(mid)
        role = _field(msg, "type") or "ai"
        text = _content_text(_field(msg, "content"))
        if role in ("ai", "assistant") and text.strip():
            events.append(Message(role="assistant", text=text, id=mid))
        if usage is not None and role in ("ai", "assistant"):
            # Only complete messages reach here (seen-dedup guarantees once);
            # streaming chunks never pass through this normalizer.
            meta = _field(msg, "usage_metadata")
            if isinstance(meta, dict):
                usage["input"] = usage.get("input", 0) + int(meta.get("input_tokens") or 0)
                usage["output"] = usage.get("output", 0) + int(meta.get("output_tokens") or 0)
        tool_calls = _field(msg, "tool_calls") or []
        for tc in tool_calls:
            name = _field(tc, "name", "unknown") or "unknown"
            args = _field(tc, "args", {}) or {}
            if not isinstance(args, dict):
                args = {}
            tc_id = str(_field(tc, "id", "") or "")
            if tool_names is not None and tc_id:
                tool_names[tc_id] = str(name)
            if tool_paths is not None and tc_id and isinstance(args, dict):
                if args.get("file_path"):
                    tool_paths[tc_id] = str(args["file_path"])
            events.append(ToolCallStarted(
                id=tc_id, name=name,
                args_preview=summarize_args(name, args)))
        if role == "tool":
            status = _field(msg, "status", "success") or "success"
            tid = _field(msg, "tool_call_id") or mid or ""
            kwargs = _field(msg, "additional_kwargs") or {}
            exit_code = kwargs.get("exit_code") if isinstance(kwargs, dict) else None
            if exit_code is None:
                m = _EXIT_CODE_RE.search(text)
                if m:
                    exit_code = int(m.group(1))
            name = str(_field(msg, "name") or "")
            if not name and tool_names:
                name = tool_names.get(str(tid), "")
            path = str(tool_paths.get(str(tid), "")) if tool_paths else ""
            sandbox_failed = text.lstrip().startswith("Error executing command")
            ok = status != "error" and exit_code in (None, 0) and not sandbox_failed
            events.append(ToolCallResult(
                id=str(tid), ok=ok, exit_code=exit_code,
                output_tail=preview(text, 200), name=name, path=path,
                error=text.strip()[:4000] if not ok else ""))
    return events


def _interrupt_events(interrupts) -> list[ApprovalRequested]:
    """Normalize LangGraph interrupt entries (dict or Interrupt objects)."""
    events: list[ApprovalRequested] = []
    for interrupt in interrupts or []:
        if isinstance(interrupt, dict):
            value = interrupt.get("value") or {}
            iid = interrupt.get("id")
        else:
            value = getattr(interrupt, "value", None) or {}
            iid = getattr(interrupt, "id", None)
        if not isinstance(value, dict):
            value = {}
        events.append(ApprovalRequested(
            interrupt_id=str(iid or "interrupt"),
            actions=list(value.get("action_requests") or []),
            review_configs=list(value.get("review_configs") or []),
        ))
    return events


def _snapshot_to_events(snapshot: dict, seen_ids: set[str],
                        tool_names: dict[str, str] | None = None,
                        tool_paths: dict[str, str] | None = None,
                        usage: dict[str, int] | None = None) -> list[AgentEvent]:
    """Normalize one LangGraph state snapshot into AgentEvents (dedup by message id)."""
    events = _messages_to_events(snapshot.get("messages", []), seen_ids, tool_names, tool_paths, usage=usage)

    todos = snapshot.get("todos")
    if todos:
        events.append(PlanUpdated(todos=list(todos)))

    events.extend(_interrupt_events(snapshot.get("__interrupt__")))
    return events


class RealRunner(SessionRunner):
    """Bridges create_deep_agent + E2B to the AgentEvent stream."""

    def __init__(self, model, sandbox, backend, *, memory=None, skills=None,
                 tools=None, subagents=None, session_id: str = "session", build_graph: bool = True,
                 checkpointer=None, permissions: PermissionRules | None = None,
                 root: Path | None = None):
        from deepagents import create_deep_agent
        self._sandbox = sandbox
        self._session_id = session_id
        self._model_name = getattr(model, "model_name", None) or getattr(model, "model", "model")
        self._cancelled = False
        self._task = ""
        self._config = {"configurable": {"thread_id": session_id}}
        self._seen: set[str] = set()
        self._pending_count = 1
        self._permission_rules = permissions
        self._root = Path(root) if root is not None else Path.cwd()
        self._perm_mw = None
        self._auto_decisions: dict[int, dict] = {}
        self._auto_resume: list[dict] | None = None
        self._last_ask_actions: list[dict] = []
        self._tool_names: dict[str, str] = {}
        self._tool_paths: dict[str, str] = {}
        self._tool_error_count = 0
        self._last_tool_error = ""
        self._saw_text = False
        self._streamed_ids: set[str] = set()
        self._tool_started_ids: set[str] = set()
        self._pending_delta: dict[str, str] = {}
        self._last_delta_emit: dict[str, float] = {}
        self._diff_queue: list[AgentEvent] = []
        self._usage: dict[str, int] = {"input": 0, "output": 0}
        self._checkpointer = checkpointer or InMemorySaver()
        self.backend = DiffTrackingBackend(backend, self._handle_diff)
        self._graph = None
        if build_graph:
            middleware = []
            if permissions is not None:
                from console.middleware import PermissionMiddleware
                self._perm_mw = PermissionMiddleware(permissions, self._root)
                middleware = [self._perm_mw]
            self._graph = create_deep_agent(
                model=model, memory=memory, skills=skills, tools=tools or [],
                subagents=subagents or [], backend=self.backend,
                interrupt_on=GATED_TOOLS, checkpointer=self._checkpointer,
                middleware=middleware,
            )

    def set_permissions(self, rules: PermissionRules) -> None:
        self._permission_rules = rules
        if self._perm_mw is not None:
            self._perm_mw.rules = rules

    def _partition_actions(self, actions):
        """Split interrupt actions into (ask-subset, {index: auto-decision})."""
        if self._permission_rules is None:
            return list(actions), {}
        rules = self._permission_rules
        ask: list[dict] = []
        auto: dict[int, dict] = {}
        for idx, raw in enumerate(actions):
            name = str(_field(raw, "name", "") or "")
            args = _field(raw, "args", {}) or {}
            action, resource = tool_call_action(name, args, self._root)
            effect = None
            pattern = resource
            if action in ("read", "edit"):
                ext = external_dir_for(resource, self._root)
                if ext is not None and rules.decide("external_directory", ext) == "deny":
                    auto[idx] = {"type": "reject",
                                 "message": f"Permission denied by rule: external_directory {ext}"}
                    continue
            if action == "shell":
                effect, offender = rules.decide_shell(resource)
                pattern = offender or resource
            else:
                effect = rules.decide(action, resource)
            if effect == "deny":
                auto[idx] = {"type": "reject",
                             "message": f"Permission denied by rule: {action} {pattern}"}
            elif effect == "allow":
                auto[idx] = {"type": "approve"}
            else:
                ask.append(raw)
        return ask, auto

    def _handle_diff(self, event: DiffProduced) -> None:
        self._diff_queue.append(event)

    def _drain_diffs(self) -> list[AgentEvent]:
        out, self._diff_queue[:] = list(self._diff_queue), []
        return out

    def _flush_delta(self, mid: str, *, force: bool = False) -> MessageDelta | None:
        buf = self._pending_delta.get(mid, "")
        if not buf:
            return None
        now = time.monotonic()
        if not force and len(buf) < 16 and now - self._last_delta_emit.get(mid, 0.0) < 0.05:
            return None
        self._pending_delta[mid] = ""
        self._last_delta_emit[mid] = now
        return MessageDelta(id=mid, text=buf)

    def _delta_for_chunk(self, chunk, ns=None) -> list[MessageDelta]:
        # Only AI text chunks stream as deltas; ToolMessage tokens in
        # messages mode render via ToolCallResult, never as chat text.
        if not isinstance(chunk, AIMessageChunk):
            return []
        text = getattr(chunk, "text", None)
        if not isinstance(text, str) or not text:
            text = _content_text(getattr(chunk, "content", ""))
        if not text:
            return []
        mid = getattr(chunk, "id", None) or "__stream__"
        sub_ns = next((s for s in (ns or []) if isinstance(s, str) and s.startswith("tools:")), None)
        if sub_ns:
            mid = f"{sub_ns}:{mid}"
        self._streamed_ids.add(mid)
        self._pending_delta[mid] = self._pending_delta.get(mid, "") + text
        flushed = self._flush_delta(mid)
        return [flushed] if flushed else []

    def _make_iter(self, graph_input):
        """Call graph.astream with v2/subgraphs kwargs when supported."""
        fn = self._graph.astream
        try:
            params = inspect.signature(fn).parameters
        except (TypeError, ValueError):
            params = {}
        has_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        kwargs: dict = {"config": self._config}
        if "stream_mode" in params or has_var:
            kwargs["stream_mode"] = ["messages", "updates", "values"]
        if "subgraphs" in params or has_var:
            kwargs["subgraphs"] = True
        if "version" in params or has_var:
            kwargs["version"] = "v2"
        return fn(graph_input, **kwargs)

    async def _emit_all(self, evts: list[AgentEvent]) -> AsyncIterator[AgentEvent]:
        """Yield normalized events: flush final delta before completed
        Messages, track tool-call starts and approval counts."""
        for e in evts:
            if isinstance(e, Message) and e.id and e.id in self._streamed_ids:
                flushed = self._flush_delta(e.id, force=True)
                if flushed:
                    yield flushed
            if isinstance(e, Message) and e.text.strip():
                self._saw_text = True
            if isinstance(e, ToolCallStarted) and e.id:
                self._tool_started_ids.add(e.id)
                if e.name:
                    self._tool_names[e.id] = e.name
            if isinstance(e, ToolCallResult):
                if not e.name and e.id in self._tool_names:
                    e = replace(e, name=self._tool_names[e.id])
                if not e.path and e.id in self._tool_paths:
                    e = replace(e, path=self._tool_paths[e.id])
                if not e.ok:
                    self._tool_error_count += 1
                    detail = _first_line(e.error or e.output_tail)
                    self._last_tool_error = f"{e.name or 'tool'}: {detail}"
            if isinstance(e, ApprovalRequested):
                self._pending_count = max(1, len(e.actions))
                ask_actions, auto = self._partition_actions(e.actions)
                self._auto_decisions = auto
                self._last_ask_actions = list(ask_actions)
                if self._permission_rules is not None and not ask_actions:
                    self._auto_resume = [auto[i] for i in sorted(auto)]
                    continue
                if ask_actions and len(ask_actions) != len(e.actions):
                    e = replace(e, actions=ask_actions)
            yield e

    async def _maybe_auto_resume(self) -> AsyncIterator[AgentEvent]:
        """If every interrupted action was rule-decided, resume immediately
        with the auto decisions (no approval UI)."""
        decisions = self._auto_resume
        if not decisions:
            return
        self._auto_resume = None
        async for e in self._pump(Command(resume={"decisions": decisions})):
            yield e

    async def _pump(self, graph_input) -> AsyncIterator[AgentEvent]:
        """Pump graph output: values snapshots (structure) + message chunks
        (token deltas). Fake graphs yielding bare snapshots are treated as
        values mode for backward compatibility."""
        if self._cancelled:
            return
        async for item in self._make_iter(graph_input):
            if self._cancelled:
                return
            ns: list = []
            if isinstance(item, dict) and "type" in item:
                mode, payload = item.get("type"), item.get("data")
                ns = item.get("ns") or []
            elif isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str):
                mode, payload = item
            else:
                mode, payload = "values", item
            for e in self._drain_diffs():
                yield e
            if mode == "messages":
                # No early ToolCallStarted from tool_call_chunks: the values
                # snapshot emits the single started event with full args
                # (the early row only ever fed the deleted Tool Log pane).
                chunk = payload[0] if isinstance(payload, tuple) else payload
                if isinstance(chunk, ToolMessage) or getattr(chunk, "type", None) == "tool":
                    # A ToolMessage may surface only as a messages-mode chunk
                    # (e.g. gated resume segments): render it as a result,
                    # never as text. Shared _seen dedups against the same
                    # message arriving via updates/values.
                    async for e in self._emit_all(
                            _messages_to_events([chunk], self._seen, self._tool_names, self._tool_paths, usage=self._usage)):
                        yield e
                    continue
                for delta in self._delta_for_chunk(chunk, ns):
                    yield delta
                continue
            if mode == "updates":
                upd_events: list[AgentEvent] = []
                if isinstance(payload, dict):
                    for _node, upd in payload.items():
                        if _node == "__interrupt__":
                            continue  # handled below as an approval request
                        # Node updates arrive as {"messages": [...]} dicts,
                        # bare message lists, or Command-like objects with an
                        # "update" dict — accept every shape a resume segment
                        # (gated tools) may produce.
                        upd_msgs: list = []
                        upd_todos = None
                        if isinstance(upd, dict):
                            upd_msgs = upd.get("messages") or []
                            upd_todos = upd.get("todos")
                        elif isinstance(upd, (list, tuple)):
                            upd_msgs = list(upd)
                        else:
                            inner = getattr(upd, "update", None)
                            if isinstance(inner, dict):
                                upd_msgs = inner.get("messages") or []
                                upd_todos = inner.get("todos")
                        if upd_msgs:
                            upd_events.extend(_messages_to_events(
                                upd_msgs, self._seen, self._tool_names, self._tool_paths, usage=self._usage))
                        if upd_todos:
                            upd_events.append(PlanUpdated(todos=list(upd_todos)))
                # Interrupts surface in updates chunks in v2 streaming
                # ({"__interrupt__": [...]}), not in values snapshots:
                # emit the approval request and pause this segment.
                interrupts = payload.get("__interrupt__") if isinstance(payload, dict) else None
                if interrupts:
                    upd_events.extend(_interrupt_events(interrupts))
                async for e in self._emit_all(upd_events):
                    yield e
                if interrupts:
                    async for e in self._maybe_auto_resume():
                        yield e
                    return
                continue
            evts = _snapshot_to_events(payload, self._seen, self._tool_names, self._tool_paths, usage=self._usage)
            interrupted = any(isinstance(e, ApprovalRequested) for e in evts)
            async for e in self._emit_all(evts):
                yield e
            if interrupted or self._auto_resume:
                async for e in self._maybe_auto_resume():
                    yield e
                return
        if not self._cancelled:
            yield AgentFinished(
                text="",
                reason="completed" if self._saw_text else "stopped_no_message",
                tool_error_count=self._tool_error_count,
                last_error=self._last_tool_error,
                input_tokens=self._usage["input"], output_tokens=self._usage["output"])

    def _begin_turn(self) -> None:
        """Reset per-turn counters/flags (session state — seen ids, tool
        names, checkpointer — intentionally persists across turns)."""
        self._cancelled = False
        self._tool_error_count = 0
        self._last_tool_error = ""
        self._saw_text = False
        self._usage = {"input": 0, "output": 0}
        self._seed_seen_from_checkpoint()

    def _seed_seen_from_checkpoint(self) -> None:
        """Pre-seed dedup from persisted history so a resumed runner does
        not re-emit the whole transcript on its first snapshot."""
        try:
            from console.session_store import reconstruct_state

            thread_id = str((self._config.get("configurable") or {}).get("thread_id", ""))
            state = reconstruct_state(self._checkpointer, thread_id)
        except Exception:  # noqa: BLE001 - seeding is best-effort
            return
        messages = state.get("messages") or []
        for msg in messages:
            mid = _field(msg, "id")
            if mid:
                self._seen.add(mid)
            for tc in _field(msg, "tool_calls") or []:
                tc_id = str(_field(tc, "id", "") or "")
                if not tc_id:
                    continue
                name = str(_field(tc, "name", "") or "")
                if name:
                    self._tool_names[tc_id] = name
                args = _field(tc, "args", {}) or {}
                if isinstance(args, dict) and args.get("file_path"):
                    self._tool_paths[tc_id] = str(args["file_path"])

    async def _run_turn(self, graph_input) -> AsyncIterator[AgentEvent]:
        yield AgentStarted(session_id=self._session_id, task=self._task, model=str(self._model_name),
                           sandbox_id=getattr(self._sandbox, "sandbox_id", None))
        try:
            async for e in self._pump(graph_input):
                yield e
        except Exception as exc:  # noqa: BLE001
            yield AgentError(message=str(exc), kind=_error_kind(exc), stage="stream")

    async def stream(self) -> AsyncIterator[AgentEvent]:
        self._begin_turn()
        async for e in self._run_turn({"messages": [("user", self._task)]}):
            yield e

    async def continue_with(self, task: str) -> AsyncIterator[AgentEvent]:
        """Send a follow-up user message on the SAME graph/checkpointer
        thread, so session context (and backend caches) carry over."""
        self._begin_turn()
        self._task = task
        async for e in self._run_turn({"messages": [("user", task)]}):
            yield e

    async def resume(self, decision: ApprovalDecision) -> AsyncIterator[AgentEvent]:
        if self._cancelled:
            return
        try:
            for d in self._drain_diffs():
                yield d
            if self._auto_decisions:
                decisions = []
                for i in range(max(1, self._pending_count)):
                    if i in self._auto_decisions:
                        decisions.append(self._auto_decisions[i])
                    elif decision.approve:
                        decisions.append({"type": "approve"})
                    else:
                        decisions.append({"type": "reject", "message": decision.reason
                                          or "User rejected this action. Do not retry it unless asked."})
                self._auto_decisions = {}
                command = Command(resume={"decisions": decisions})
            else:
                command = _resume_command(
                    decision.approve, decision.reason,
                    count=getattr(self, "_pending_count", 1) or 1)
            async for e in self._pump(command):
                yield e
        except Exception as exc:  # noqa: BLE001
            yield AgentError(message=str(exc), kind=_error_kind(exc), stage="resume")

    async def cancel(self) -> None:
        self._cancelled = True


def build_chat_model(spec: ModelSpec, env):
    """Construct the OpenAI-compatible chat client for a model spec."""
    from langchain_openai import ChatOpenAI

    key = spec.api_key or env.get(spec.api_key_env)
    if not key:
        raise ValueError(
            f"no API key for model '{spec.alias}': run /provider to connect "
            f"{spec.provider_id}, or set {spec.api_key_env} in .env")
    return ChatOpenAI(model=spec.model, base_url=spec.base_url, api_key=key,
                      temperature=0, streaming=True)
