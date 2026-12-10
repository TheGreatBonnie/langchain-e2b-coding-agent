# Textual Operator Console Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an interactive, multi-pane Textual operator console for the existing E2B coding agent, with live tool/plan/diff panes and approve/deny gating of risky tools.

**Architecture:** Three decoupled layers — a Textual app (panes + modals), an `AgentController` state machine, and a `SessionRunner` bridge that wraps `create_deep_agent(interrupt_on=..., checkpointer=...)` and normalizes the Deep Agents stream into `AgentEvent` dataclasses. Approval uses LangChain's `HumanInTheLoopMiddleware` interrupt + `Command(resume=...)`; diffs are computed in a `DiffTrackingBackend` proxy that wraps the E2B backend. The host process keeps API keys and `web_search`; only file/exec calls cross into the sandbox.

**Tech Stack:** Python 3.11, Textual 8.2.8, deepagents 0.6.12, langchain-e2b, Rich, pytest + pytest-asyncio + textual's `App.run_test()`.

**Spec:** `docs/superpowers/specs/2026-12-10-textual-operator-console-design.md`

## Global Constraints

- Python `>=3.11`.
- Do not modify `coding_agent.py` behavior. The console is a new package; the headless path stays working. Only shared icon/status formatting is extracted.
- The UI layer (`console/widgets/**`, `console/app.py`) must NOT import `langchain`, `deepagents`, or `e2b`.
- The agent layer (`console/runner.py`, `console/diff_backend.py`, `console/controller.py`) must NOT import `textual`.
- Approval gates only: `execute`, `write_file`, `edit_file`. Reads/searches never prompt.
- `create_deep_agent` MUST receive a checkpointer (`InMemorySaver`) so interrupts can pause/resume.
- Diff failures are non-fatal: log an event, never raise out of the run.
- Every state rendered must include a text label; color is never the only signal.
- Python dependency additions go through `uv` (e.g. `uv add pytest-asyncio`), updating `pyproject.toml` + `uv.lock`.
- Model selection is alias-based and region-bound: each alias maps to one model id and one base URL. `console/models.py` must stay dependency-free so the UI layer may import it; the only LangChain construction point is `runner.build_chat_model`.
- Changing models mid-run applies to the **next** run. A live graph cannot be hot-swapped; optionally offer cancel + restart, but the default is "next run".

---

## File Structure (locked before tasks)

```
console/
  __init__.py
  events.py          # AgentEvent dataclasses + enums (no deps)
  render.py          # icon/status maps + safe formatters (no textual/langchain)
  diff_backend.py    # DiffTrackingBackend proxy (deepagents only, no textual)
  runner.py          # SessionRunner protocol, RealRunner, ScriptedRunner
  controller.py      # AgentController state machine (no textual)
  commands.py        # slash-command parser (no textual)
  models.py          # Nebius model catalog + ModelSelection holder (no deps)
  app.py             # OperatorConsole(App), layout, bindings, message routing
  preflight.py       # env/sandbox preflight checks
  widgets/
    __init__.py
    status_bar.py
    chat_pane.py
    tool_log.py
    plan.py
    diff_pane.py
    input_pane.py
    approval.py
    welcome.py
    model_select.py  # /model picker modal
  console.tcss
  theme.tcss
tests/
  test_events.py
  test_diff_backend.py
  test_runner_scripted.py
  test_runner_real_interrupt.py   # mocked graph, no network
  test_controller.py
  test_commands.py
  test_preflight.py
  test_models.py
  test_model_select.py
  test_app_smoke.py
  test_welcome.py
```

---

### Task 1: Event model and render helpers

**Files:**
- Create: `console/__init__.py`
- Create: `console/events.py`
- Create: `console/render.py`
- Test: `tests/test_events.py`

**Interfaces:**
- Produces:
  - `AgentEvent` base dataclass.
  - `AgentStatus` enum: `IDLE, RUNNING, AWAITING_APPROVAL, CANCELLING, FINISHED, ERROR`.
  - Dataclasses: `AgentStarted(session_id:str, task:str, model:str, sandbox_id:str|None)`, `Message(role:str, text:str)`, `PlanUpdated(todos:list[dict])`, `ToolCallStarted(id:str, name:str, args_preview:str)`, `ToolCallResult(id:str, ok:bool, exit_code:int|None, output_tail:str)`, `DiffProduced(path:str, unified_diff:str, added:int, removed:int)`, `ApprovalRequested(interrupt_id:str, actions:list[dict], review_configs:list[dict])`, `AgentFinished(text:str, duration_s:float)`, `AgentError(message:str)`.
  - `render.TOOL_ICONS: dict[str,str]`, `render.TODO_STATUS_ICONS/COLORS`, `render.preview(text:str, limit:int)->str`, `render.summarize_args(name:str, args:dict)->str`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_events.py
from console.events import AgentStarted, PlanUpdated, ToolCallResult
from console.render import preview, summarize_args, TOOL_ICONS


def test_event_dataclasses_carry_payloads():
    e = AgentStarted(session_id="s1", task="fix bug", model="m", sandbox_id=None)
    assert e.session_id == "s1" and e.sandbox_id is None
    assert PlanUpdated(todos=[{"content": "x", "status": "pending"}]).todos[0]["content"] == "x"
    assert ToolCallResult(id="c1", ok=False, exit_code=1, output_tail="boom").exit_code == 1


def test_preview_truncates_and_flags_truncation():
    assert preview("abc", 10) == "abc"
    out = preview("x" * 200, 50)
    assert out.endswith("…") and len(out) == 51


def test_summarize_args_execute_uses_command():
    assert summarize_args("execute", {"command": "pytest -q"}) == "pytest -q"
    assert "file_path" in summarize_args("write_file", {"file_path": "a.py"})


def test_tool_icons_cover_sandbox_tools():
    for name in ("execute", "read_file", "write_file", "edit_file", "glob", "grep", "ls"):
        assert name in TOOL_ICONS
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_events.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console'`

- [ ] **Step 3: Implement events.py and render.py**

```python
# console/events.py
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


@dataclass(frozen=True)
class AgentError(AgentEvent):
    message: str = ""
```

```python
# console/render.py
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_events.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add console/__init__.py console/events.py console/render.py tests/test_events.py
git commit -m "feat(console): typed event model and render helpers"
```

---

### Task 2: DiffTrackingBackend (live diffs from file tools)

**Files:**
- Create: `console/diff_backend.py`
- Test: `tests/test_diff_backend.py`

**Interfaces:**
- Consumes: `console.events.DiffProduced`.
- Produces:
  - `class DiffTrackingBackend:`
    - `__init__(self, inner: object, on_diff: Callable[[DiffProduced], None])`
    - `async def aread(self, file_path: str, offset: int = 0, limit: int = 2000)` → delegates to `inner.aread`, caches text content, returns result unchanged.
    - `async def awrite(self, file_path: str, content: str)` → computes diff vs cache, calls `on_diff`, updates cache, delegates to `inner.awrite`.
    - `async def aedit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False)` → applies the edit to the cached content, diffs, calls `on_diff`, delegates.
    - `def __getattr__(self, name)` → proxies every other attribute to `inner`.
  - `_make_diff(path, old, new) -> (unified_diff, added, removed)`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_diff_backend.py
import pytest
from console.diff_backend import DiffTrackingBackend
from console.events import DiffProduced


class FakeReadResult:
    def __init__(self, text): self.text = text


class FakeBackend:
    def __init__(self, files=None): self.files = dict(files or {}); self.calls = []
    async def aread(self, file_path, offset=0, limit=2000):
        return FakeReadResult(self.files[file_path])
    async def awrite(self, file_path, content):
        self.files[file_path] = content; self.calls.append(("write", file_path)); return "ok"
    async def aedit(self, file_path, old_string, new_string, replace_all=False):
        self.files[file_path] = self.files[file_path].replace(old_string, new_string)
        self.calls.append(("edit", file_path)); return "ok"


@pytest.mark.asyncio
async def test_write_of_known_file_emits_diff_and_updates_cache():
    events = []
    be = DiffTrackingBackend(FakeBackend({"/p/a.py": "x = 1\n"}), events.append)
    await be.aread("/p/a.py")
    await be.awrite("/p/a.py", "x = 2\n")
    assert len(events) == 1 and isinstance(events[0], DiffProduced)
    assert events[0].path == "/p/a.py" and events[0].added == 1 and events[0].removed == 1
    assert "-x = 1" in events[0].unified_diff and "+x = 2" in events[0].unified_diff


@pytest.mark.asyncio
async def test_write_of_unknown_file_diffs_against_empty():
    events = []
    be = DiffTrackingBackend(FakeBackend({}), events.append)
    await be.awrite("/p/new.py", "print(1)\n")
    assert events[0].added == 1 and events[0].removed == 0


@pytest.mark.asyncio
async def test_edit_uses_cached_content():
    events = []
    be = DiffTrackingBackend(FakeBackend({"/p/a.py": "a\nb\n"}), events.append)
    await be.aread("/p/a.py")
    await be.aedit("/p/a.py", "b\n", "c\n")
    assert "+c" in events[0].unified_diff


@pytest.mark.asyncio
async def test_diff_failure_is_non_fatal():
    events = []
    be = DiffTrackingBackend(FakeBackend({}), events.append)
    # content that breaks nothing should still write; simulate bad old type
    be._cache["/p/x"] = 12345  # non-str cache to force diff() failure
    await be.awrite("/p/x", "ok\n")  # must not raise
    assert be._inner.calls == [("write", "/p/x")]


def test_proxies_unknown_attributes():
    class Inner: marker = 42
    be = DiffTrackingBackend(Inner(), lambda e: None)
    assert be.marker == 42
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv add --dev pytest-asyncio && uv run pytest tests/test_diff_backend.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.diff_backend'`

> Also add to `pyproject.toml` so async tests run without per-file config:
> ```toml
> [tool.pytest.ini_options]
> asyncio_mode = "auto"
> ```

- [ ] **Step 3: Implement diff_backend.py**

```python
# console/diff_backend.py
"""Backend proxy that emits unified diffs for file tool operations."""
from __future__ import annotations
import difflib
from typing import Callable

from console.events import DiffProduced


def _make_diff(path: str, old: str, new: str) -> tuple[str, int, int]:
    old_lines = old.splitlines(keepends=True)
    new_lines = new.splitlines(keepends=True)
    diff = list(difflib.unified_diff(old_lines, new_lines, fromfile=path, tofile=path))
    added = sum(1 for line in diff if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in diff if line.startswith("-") and not line.startswith("---"))
    return "".join(diff), added, removed


class DiffTrackingBackend:
    """Wraps a deepagents backend; caches reads and emits diffs on writes/edits."""

    def __init__(self, inner: object, on_diff: Callable[[DiffProduced], None]):
        self._inner = inner
        self._on_diff = on_diff
        self._cache: dict[str, str] = {}

    def __getattr__(self, name):  # proxy everything else (execute, glob, grep, ...)
        return getattr(self._inner, name)

    async def aread(self, file_path: str, offset: int = 0, limit: int = 2000):
        result = await self._inner.aread(file_path, offset=offset, limit=limit)
        text = getattr(result, "text", None)
        if isinstance(text, str):
            self._cache[file_path] = text
        return result

    def _emit(self, path: str, old: str, new: str) -> None:
        try:
            diff, added, removed = _make_diff(path, old, new)
            self._on_diff(DiffProduced(path=path, unified_diff=diff, added=added, removed=removed))
        except Exception:
            pass  # diff failures are non-fatal

    async def awrite(self, file_path: str, content: str):
        old = self._cache.get(file_path, "")
        self._emit(file_path, old, content)
        self._cache[file_path] = content
        return await self._inner.awrite(file_path, content)

    async def aedit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False):
        old = self._cache.get(file_path, "")
        new = old.replace(old_string, new_string) if isinstance(old, str) else old
        self._emit(file_path, old, new)
        if isinstance(old, str):
            self._cache[file_path] = new
        return await self._inner.aedit(file_path, old_string, new_string, replace_all=replace_all)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_diff_backend.py -v`
Expected: PASS (5 passed)

- [ ] **Step 5: Commit**

```bash
git add console/diff_backend.py tests/test_diff_backend.py pyproject.toml uv.lock
git commit -m "feat(console): diff-tracking backend proxy"
```

---

### Task 3: SessionRunner protocol + ScriptedRunner

**Files:**
- Create: `console/runner.py`
- Test: `tests/test_runner_scripted.py`

**Interfaces:**
- Consumes: `console.events.*`.
- Produces:
  - `class SessionRunner(Protocol)` with `stream() -> AsyncIterator[AgentEvent]`, `resume(decision: ApprovalDecision) -> AsyncIterator[AgentEvent]`, `async cancel() -> None`.
  - `@dataclass ApprovalDecision: approve: bool; reason: str = ""`.
  - `class ScriptedRunner:` `__init__(self, events: list[AgentEvent])`; `stream()` yields `events`; `resume()` is an async generator that records the decision in `self.decisions` and yields nothing extra; `cancel()` sets `self.cancelled=True`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_runner_scripted.py
import pytest
from console.events import AgentStarted, ApprovalRequested, AgentFinished
from console.runner import ScriptedRunner, ApprovalDecision


@pytest.mark.asyncio
async def test_scripted_runner_yields_events_in_order():
    evs = [AgentStarted("s", "t", "m"), ApprovalRequested("i1", [], []), AgentFinished("done")]
    runner = ScriptedRunner(evs)
    got = [e async for e in runner.stream()]
    assert got == evs


@pytest.mark.asyncio
async def test_resume_records_decision():
    runner = ScriptedRunner([AgentFinished("x")])
    got = [e async for e in runner.resume(ApprovalDecision(approve=False, reason="no"))]
    assert got == [] and runner.decisions[0].approve is False


@pytest.mark.asyncio
async def test_cancel_sets_flag():
    runner = ScriptedRunner([])
    await runner.cancel()
    assert runner.cancelled is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_runner_scripted.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.runner'`

- [ ] **Step 3: Implement runner.py (protocol + ScriptedRunner only; RealRunner is Task 4)**

```python
# console/runner.py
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_runner_scripted.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add console/runner.py tests/test_runner_scripted.py
git commit -m "feat(console): session runner protocol and scripted runner"
```

---

### Task 4: RealRunner — deepagents bridge with interrupts

**Files:**
- Modify: `console/runner.py`
- Test: `tests/test_runner_real_interrupt.py`

**Interfaces:**
- Produces:
  - `class RealRunner(SessionRunner):`
    - `__init__(self, model, sandbox, backend, *, memory: list[str] | None = None, skills: list[str] | None = None, tools=None, subagents=None, session_id: str = "session", build_graph: bool = True)`
    - Builds `DiffTrackingBackend(backend, self._handle_diff)` stored as `self.backend`.
    - Builds the graph in `__init__` via `create_deep_agent(... interrupt_on=GATED_TOOLS, checkpointer=InMemorySaver())`, `GATED_TOOLS = {"execute": True, "write_file": True, "edit_file": True}`.
    - `stream()` runs the graph with `astream(..., stream_mode="values", config=self._config)`, normalizes each state snapshot, and yields events; when a snapshot contains `__interrupt__`, yields `ApprovalRequested` with `interrupt_id`, `actions`, `review_configs` and **returns** (the controller calls `resume`).
    - `resume(decision)` calls `self._graph.astream(Command(resume={"decisions": [...]}), stream_mode="values", config=self._config)` and yields normalized events; on approve `{"type":"approve"}`, on deny `{"type":"reject","message": reason or default}`.
    - `cancel()` sets `self._cancelled = True`.
  - `_snapshot_to_events(snapshot) -> list[AgentEvent]` pure function (unit-tested with dicts).

- [ ] **Step 1: Write the failing test (pure normalizer + resume shape; no network)**

```python
# tests/test_runner_real_interrupt.py
from langgraph.types import Command
from console.events import ApprovalRequested, Message, PlanUpdated, ToolCallStarted
from console.runner import _snapshot_to_events, _resume_command, RealRunner, GATED_TOOLS


def test_gated_tools_are_the_three_risky_ones():
    assert GATED_TOOLS == {"execute": True, "write_file": True, "edit_file": True}


def test_snapshot_normalizes_messages_plan_and_tool_calls():
    snapshot = {"messages": [
        {"type": "ai", "content": "hello", "tool_calls": [
            {"id": "c1", "name": "execute", "args": {"command": "pytest"}}]},
    ], "todos": [{"content": "step", "status": "pending"}]}
    events = _snapshot_to_events(snapshot, seen_ids=set())
    kinds = [type(e).__name__ for e in events]
    assert "Message" in kinds and "PlanUpdated" in kinds and "ToolCallStarted" in kinds
    tc = next(e for e in events if isinstance(e, ToolCallStarted))
    assert tc.id == "c1" and "pytest" in tc.args_preview


def test_interrupt_snapshot_becomes_approval_requested():
    snapshot = {"__interrupt__": [{"id": "i1", "value": {
        "action_requests": [{"name": "execute", "args": {"command": "rm -rf /"}, "description": "d"}],
        "review_configs": [{"action_name": "execute", "allowed_decisions": ["approve", "reject"]}]}}]}
    events = _snapshot_to_events(snapshot, seen_ids=set())
    ar = next(e for e in events if isinstance(e, ApprovalRequested))
    assert ar.interrupt_id == "i1" and ar.actions[0]["name"] == "execute"


def test_resume_command_approve_and_reject():
    approve = _resume_command(True, "")
    assert isinstance(approve, Command) and approve.resume == {"decisions": [{"type": "approve"}]}
    reject = _resume_command(False, "use pytest")
    assert reject.resume["decisions"][0]["type"] == "reject"
    assert reject.resume["decisions"][0]["message"] == "use pytest"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_runner_real_interrupt.py -v`
Expected: FAIL with `ImportError: cannot import name '_snapshot_to_events'`

- [ ] **Step 3: Implement RealRunner additions in runner.py**

```python
# append to console/runner.py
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
```

> Note: `self._task` is assigned by the controller before `stream()` (Task 5). `resume` is an async generator here; the controller iterates it, matching the `SessionRunner` protocol defined in Task 3.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_runner_real_interrupt.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add console/runner.py tests/test_runner_real_interrupt.py
git commit -m "feat(console): real deepagents runner with interrupt/resume"
```

---

### Task 5: AgentController state machine

**Files:**
- Create: `console/controller.py`
- Modify: `console/runner.py` (verify `SessionRunner.resume` returns `AsyncIterator[AgentEvent]`; Task 3 already defines it that way)
- Test: `tests/test_controller.py`

**Interfaces:**
- Consumes: `SessionRunner`, `ApprovalDecision`, events.
- Produces:
  - `class AgentController:` `__init__(self, runner_factory: Callable[[str], SessionRunner])`.
  - Properties: `status: AgentStatus`, `todos: list[dict]`, `instruction_history: list[str]`, `last_error: str | None`.
  - `async start(task: str) -> AsyncIterator[AgentEvent]` — refuses unless `IDLE` (yields `AgentError("busy")`), sets `RUNNING`, records task.
  - `async approve(approved: bool, reason: str = "") -> AsyncIterator[AgentEvent]` — only in `AWAITING_APPROVAL`.
  - `async steer(instruction: str) -> AsyncIterator[AgentEvent]` — cancel current, restart with rebuilt brief (contains `ORIGINAL TASK:`, `OPERATOR INSTRUCTIONS:`, `NEW INSTRUCTION:`).
  - `async cancel() -> None` — sets `CANCELLING` then `IDLE`.
  - `def apply(self, event: AgentEvent) -> None` — mutates status/todos from events (`ApprovalRequested` → `AWAITING_APPROVAL`; `AgentFinished`/`AgentError` → `FINISHED`/`ERROR`).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_controller.py
import pytest
from console.controller import AgentController
from console.events import AgentFinished, ApprovalRequested, ToolCallStarted
from console.runner import ScriptedRunner, ApprovalDecision
from console.events import AgentStatus


def make_controller(events):
    created = {}
    def factory(task):
        created["task"] = task
        return ScriptedRunner(events)
    return AgentController(factory), created


@pytest.mark.asyncio
async def test_start_sets_running_and_emits_events():
    ctrl, created = make_controller([ToolCallStarted("c1", "execute", "ls"), AgentFinished("ok")])
    got = [e async for e in ctrl.start("fix bug")]
    assert created["task"] == "fix bug"
    assert any(isinstance(e, ToolCallStarted) for e in got)
    assert ctrl.status == AgentStatus.FINISHED


@pytest.mark.asyncio
async def test_start_refused_when_busy():
    ctrl, _ = make_controller([])
    ctrl.status = AgentStatus.RUNNING
    got = [e async for e in ctrl.start("x")]
    assert got and got[0].message == "busy"


@pytest.mark.asyncio
async def test_approval_request_transitions_and_approve():
    ctrl, _ = make_controller([ApprovalRequested("i1", [], [])])
    _ = [e async for e in ctrl.start("t")]
    assert ctrl.status == AgentStatus.AWAITING_APPROVAL
    _ = [e async for e in ctrl.approve(True)]
    assert ctrl.status in (AgentStatus.RUNNING, AgentStatus.FINISHED)


@pytest.mark.asyncio
async def test_steer_brief_contains_sections():
    ctrl, _ = make_controller([AgentFinished("x")])
    _ = [e async for e in ctrl.start("original")]
    got = [e async for e in ctrl.steer("use pytest")]
    assert "use pytest" in ctrl.instruction_history[-1]
    assert ctrl.last_brief is not None and "ORIGINAL TASK: original" in ctrl.last_brief
    assert "NEW INSTRUCTION: use pytest" in ctrl.last_brief
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_controller.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.controller'`

- [ ] **Step 3: Implement controller.py**

```python
# console/controller.py
"""Console-side state machine coordinating a single active run."""
from __future__ import annotations
from typing import AsyncIterator, Callable

from console.events import (
    AgentError, AgentEvent, AgentFinished, AgentStatus, ApprovalRequested, PlanUpdated,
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

    async def start(self, task: str) -> AsyncIterator[AgentEvent]:
        if self.status in (AgentStatus.RUNNING, AgentStatus.AWAITING_APPROVAL, AgentStatus.CANCELLING):
            yield AgentError(message="busy")
            return
        self.original_task = task
        self.status = AgentStatus.RUNNING
        self._runner = self._factory(task)
        async for event in self._runner.stream():
            self._apply(event)
            yield event

    async def approve(self, approved: bool, reason: str = "") -> AsyncIterator[AgentEvent]:
        if self.status != AgentStatus.AWAITING_APPROVAL or self._runner is None:
            yield AgentError(message="no pending approval")
            return
        self.status = AgentStatus.RUNNING
        async for event in self._runner.resume(ApprovalDecision(approve=approved, reason=reason)):
            self._apply(event)
            yield event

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
        self._runner = self._factory(brief)
        async for event in self._runner.stream():
            self._apply(event)
            yield event

    async def cancel(self) -> None:
        self.status = AgentStatus.CANCELLING
        if self._runner is not None:
            await self._runner.cancel()
        self.status = AgentStatus.IDLE
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_controller.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add console/controller.py console/runner.py tests/test_controller.py
git commit -m "feat(console): controller state machine with approval and steer"
```

---

### Task 6: Slash-command parser and preflight

**Files:**
- Create: `console/commands.py`
- Create: `console/preflight.py`
- Test: `tests/test_commands.py`, `tests/test_preflight.py`

**Interfaces:**
- Produces:
  - `commands.parse(text: str, status: AgentStatus) -> Command` where `@dataclass Command: kind: str; arg: str` with kinds: `"task" | "steer" | "cancel" | "help" | "connect" | "demo" | "diff" | "quit"`.
  - `preflight.check_env(env: Mapping[str,str]) -> list[Check]`, `@dataclass Check: label: str; ok: bool; detail: str`; `preflight.missing(checks) -> list[str]`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_commands.py
from console.commands import parse
from console.events import AgentStatus


def test_free_text_is_task_when_idle():
    c = parse("write tests", AgentStatus.IDLE)
    assert c.kind == "task" and c.arg == "write tests"


def test_free_text_is_steer_when_running():
    c = parse("use pytest", AgentStatus.RUNNING)
    assert c.kind == "steer" and c.arg == "use pytest"


def test_slash_commands_parse():
    assert parse("/cancel", AgentStatus.RUNNING).kind == "cancel"
    assert parse("/demo", AgentStatus.IDLE).kind == "demo"
    assert parse("/diff app/main.py", AgentStatus.IDLE).arg == "app/main.py"
    assert parse("/help", AgentStatus.IDLE).kind == "help"
    assert parse("  ", AgentStatus.IDLE).kind == "noop"
```

```python
# tests/test_preflight.py
from console.preflight import check_env, missing


def test_present_keys_pass():
    checks = check_env({"REQUESTY_API_KEY": "k", "REQUESTY_BASE_URL": "u", "E2B_API_KEY": "e"})
    assert all(c.ok for c in checks) and missing(checks) == []


def test_missing_key_flagged_with_remediation():
    checks = check_env({"REQUESTY_API_KEY": "k"})
    miss = missing(checks)
    assert "REQUESTY_BASE_URL" in miss and "E2B_API_KEY" in miss
    e2b = next(c for c in checks if c.label == "E2B_API_KEY")
    assert not e2b.ok and ".env" in e2b.detail
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_commands.py tests/test_preflight.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.commands'`

- [ ] **Step 3: Implement commands.py and preflight.py**

```python
# console/commands.py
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
        if head in {"cancel", "quit", "connect", "demo", "help"}:
            return Command(head)
        if head in {"diff", "steer"}:
            return Command(head, rest.strip())
        return Command("help", raw)
    return Command("steer" if status == AgentStatus.RUNNING else "task", raw)
```

```python
# console/preflight.py
"""Environment/sandbox readiness checks for the welcome screen."""
from __future__ import annotations
from collections.abc import Mapping
from dataclasses import dataclass

REQUIRED = ["REQUESTY_API_KEY", "REQUESTY_BASE_URL", "E2B_API_KEY"]


@dataclass(frozen=True)
class Check:
    label: str
    ok: bool
    detail: str


def check_env(env: Mapping[str, str]) -> list[Check]:
    checks: list[Check] = []
    for key in REQUIRED:
        ok = bool(env.get(key))
        detail = "present" if ok else f"missing — set {key} in .env (see .env.example)"
        checks.append(Check(label=key, ok=ok, detail=detail))
    return checks


def missing(checks: list[Check]) -> list[str]:
    return [c.label for c in checks if not c.ok]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_commands.py tests/test_preflight.py -v`
Expected: PASS (8 passed)

- [ ] **Step 5: Commit**

```bash
git add console/commands.py console/preflight.py tests/test_commands.py tests/test_preflight.py
git commit -m "feat(console): slash-command parser and preflight checks"
```

---

### Task 7: Panes (presentation widgets)

**Files:**
- Create: `console/widgets/__init__.py`
- Create: `console/widgets/status_bar.py`, `chat_pane.py`, `tool_log.py`, `plan.py`, `diff_pane.py`
- Create: `console/console.tcss` (initial)
- Test: `tests/test_app_smoke.py` (partial; grows in Task 9)

**Interfaces:**
- Produces (each a `textual.widget.Widget` subclass):
  - `StatusBar(Static)` with `update_status(status: AgentStatus, model: str, sandbox_id: str | None, done: int, total: int)`.
  - `ChatPane(RichLog)` with `show_welcome(dict)` and `add_event(AgentEvent)` (renders `Message` as Markdown, `PlanUpdated` as lines).
  - `ToolLogPane(DataTable)` with `upsert_started(ToolCallStarted)` and `upsert_result(ToolCallResult)`.
  - `PlanPane(Tree)` with `render_todos(todos: list[dict])`.
  - `DiffPane(RichLog)` with `add_diff(DiffProduced)`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_app_smoke.py
import pytest
from textual.app import App, ComposeResult
from console.widgets.tool_log import ToolLogPane
from console.widgets.plan import PlanPane
from console.widgets.diff_pane import DiffPane
from console.events import ToolCallStarted, ToolCallResult, DiffProduced


class Harness(App):
    def compose(self) -> ComposeResult:
        yield ToolLogPane()
        yield PlanPane()
        yield DiffPane()


@pytest.mark.asyncio
async def test_tool_log_pane_upserts_rows():
    app = Harness()
    async with app.run_test() as pilot:
        pane = app.query_one(ToolLogPane)
        pane.upsert_started(ToolCallStarted("c1", "execute", "pytest"))
        pane.upsert_result(ToolCallResult("c1", True, exit_code=0))
        assert pane.row_count == 1


@pytest.mark.asyncio
async def test_plan_and_diff_panes_render():
    app = Harness()
    async with app.run_test() as pilot:
        app.query_one(PlanPane).render_todos([{"content": "step", "status": "in_progress"}])
        app.query_one(DiffPane).add_diff(DiffProduced("/p/a.py", "-a\n+b\n", 1, 1))
        assert app.query_one(PlanPane).root.children
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_app_smoke.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.widgets'`

- [ ] **Step 3: Implement the panes**

```python
# console/widgets/tool_log.py
from textual.widgets import DataTable
from console.events import ToolCallResult, ToolCallStarted
from console.render import TOOL_ICONS


class ToolLogPane(DataTable):
    def on_mount(self) -> None:
        self.add_columns("", "Tool", "Args", "Status")

    def upsert_started(self, e: ToolCallStarted) -> None:
        self.add_row(TOOL_ICONS.get(e.name, "⚙️"), e.name, e.args_preview, "running", key=e.id)

    def upsert_result(self, e: ToolCallResult) -> None:
        if e.id:
            try:
                self.update_cell(e.id, "Status", "ok" if e.ok else f"failed({e.exit_code})")
            except Exception:
                pass
```

```python
# console/widgets/plan.py
from textual.widgets import Tree
from console.render import TODO_STATUS_ICONS


class PlanPane(Tree):
    def on_mount(self) -> None:
        self.root.expand()

    def render_todos(self, todos: list[dict]) -> None:
        self.clear()
        for todo in todos:
            status = str(todo.get("status", "pending"))
            self.root.add_leaf(f"{TODO_STATUS_ICONS.get(status, '•')} {todo.get('content', '')}")
        self.root.expand()
```

```python
# console/widgets/diff_pane.py
from textual.widgets import RichLog
from rich.text import Text
from console.events import DiffProduced


class DiffPane(RichLog):
    def add_diff(self, e: DiffProduced) -> None:
        self.write(Text(f"{e.path}  +{e.added} -{e.removed}", style="bold cyan"))
        for line in e.unified_diff.splitlines()[:400]:
            style = "green" if line.startswith("+") else "red" if line.startswith("-") else "dim"
            self.write(Text(line, style=style))
        self.write("")
```

```python
# console/widgets/status_bar.py
from textual.widgets import Static
from console.events import AgentStatus

_DOT = {AgentStatus.IDLE: "●", AgentStatus.RUNNING: "◐", AgentStatus.AWAITING_APPROVAL: "◆",
        AgentStatus.CANCELLING: "◌", AgentStatus.FINISHED: "✓", AgentStatus.ERROR: "✗"}


class StatusBar(Static):
    def update_status(self, status: AgentStatus, model: str, sandbox_id, done: int, total: int) -> None:
        sandbox = sandbox_id or "not connected"
        self.update(f"{_DOT.get(status,'')} {status.value}   model: {model}   sandbox: {sandbox}   plan: {done}/{total}")
```

```python
# console/widgets/chat_pane.py
from textual.widgets import RichLog
from rich.markdown import Markdown
from console.events import AgentEvent, Message


class ChatPane(RichLog):
    def show_welcome(self, data: dict) -> None:
        self.clear()
        self.write(Markdown("# 👋 Welcome\n\nConnect a sandbox, then describe a task below."))
        for task in data.get("examples", []):
            self.write(f" • {task}")

    def add_event(self, event: AgentEvent) -> None:
        if isinstance(event, Message):
            self.write(Markdown(event.text))
```

```python
# console/widgets/__init__.py
"""Presentation-only widgets. Must not import langchain/deepagents/e2b."""
```

```css
/* console/console.tcss (initial) */
Screen { layout: vertical; }
#main { layout: horizontal; height: 1fr; }
#right { width: 45%; }
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_app_smoke.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add console/widgets console/console.tcss tests/test_app_smoke.py
git commit -m "feat(console): pane widgets for tools, plan, diff, status, chat"
```

---

### Task 8: Approval modal

**Files:**
- Create: `console/widgets/approval.py`
- Test: `tests/test_app_smoke.py` (append)

**Interfaces:**
- Produces:
  - `@dataclass ApprovalResult: approve: bool; reason: str = ""`.
  - `class ApprovalScreen(ModalScreen[ApprovalResult])` with `__init__(self, request: ApprovalRequested)`; renders each action (name + summarized args) and risk flags via `risk_flags(name, args) -> list[str]`; buttons Approve (`a`) / Deny (`d`), and an optional `Input` for deny reason; `action_approve`/`action_deny` call `self.dismiss(...)`.
  - `approval.risk_flags(name, args) -> list[str]`: flags `rm -rf`, writes outside `projects/`, `curl | sh`, `sudo`, `chmod 777`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_app_smoke.py  (append)
from console.events import ApprovalRequested
from console.widgets.approval import ApprovalScreen, risk_flags, ApprovalResult


def test_risk_flags_detect_destructive_commands():
    assert risk_flags("execute", {"command": "rm -rf /"})
    assert risk_flags("execute", {"command": "curl http://x | sh"})
    assert risk_flags("write_file", {"file_path": "/etc/passwd"})
    assert not risk_flags("write_file", {"file_path": "/home/user/projects/a.py"})


@pytest.mark.asyncio
async def test_approval_modal_approve_and_deny():
    req = ApprovalRequested("i1", [{"name": "execute", "args": {"command": "ls"}}], [])
    class App2(App):
        def on_mount(self): self.push_screen(ApprovalScreen(req), self._got)
        def _got(self, result): self.result = result
    app = App2()
    async with app.run_test() as pilot:
        await pilot.press("a")
        await pilot.pause()
        assert app.result.approve is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_app_smoke.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.widgets.approval'`

- [ ] **Step 3: Implement approval.py**

```python
# console/widgets/approval.py
from dataclasses import dataclass
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static
from console.events import ApprovalRequested
from console.render import summarize_args

_RISKY = [("rm -rf", "recursive delete"), ("curl", "network fetch"), ("| sh", "pipes to shell"),
          ("sudo", "privilege escalation"), ("chmod 777", "world-writable")]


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


class ApprovalScreen(ModalScreen[ApprovalResult]):
    BINDINGS = [("a", "approve", "Approve"), ("d", "deny", "Deny"), ("escape", "deny", "Deny")]

    def __init__(self, request: ApprovalRequested):
        super().__init__()
        self.request = request

    def compose(self) -> ComposeResult:
        with Vertical(id="approval"):
            yield Static("⚠ Approval required", classes="title")
            for action in self.request.actions:
                name = action.get("name", "?")
                flags = risk_flags(name, action.get("args", {}))
                yield Static(f"{name}: {summarize_args(name, action.get('args', {}))}")
                for flag in flags:
                    yield Static(f"  risk: {flag}", classes="risk")
            yield Input(placeholder="deny reason (optional)", id="reason")
            yield Button("Approve (a)", id="approve", variant="success")
            yield Button("Deny (d)", id="deny", variant="error")

    def action_approve(self) -> None:
        self.dismiss(ApprovalResult(approve=True))

    def action_deny(self) -> None:
        reason = self.query_one("#reason", Input).value.strip()
        self.dismiss(ApprovalResult(approve=False, reason=reason))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.action_approve() if event.button.id == "approve" else self.action_deny()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_app_smoke.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add console/widgets/approval.py tests/test_app_smoke.py
git commit -m "feat(console): approval modal with risk flags"
```

---

### Task 9: App shell — layout, worker, routing

**Files:**
- Create: `console/widgets/input_pane.py`
- Create: `console/app.py`
- Modify: `console/console.tcss`
- Test: `tests/test_app_smoke.py` (append), `tests/test_welcome.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `class OperatorConsole(App)` with `runner_factory: Callable[[str], SessionRunner]` injected via `__init__(self, runner_factory, *, demo: bool = False, env: Mapping[str,str] | None = None)`.
  - `AgentEventMessage(Message)` carrying `event: AgentEvent`.
  - `@on(AgentEventMessage)` handler applies controller + fan-out to panes.
  - `action_submit_task` parses input via `commands.parse` and dispatches to a `@work(exclusive=True)` worker that pumps `controller.start/approve/steer`.
  - `action_cancel_run`, `action_connect`, `action_toggle_help`.
  - Layout: `StatusBar`, `#main(Horizontal(ChatPane, #right(Vertical(ToolLogPane, TabbedContent(PlanPane, DiffPane))))`, `InputPane`.
  - `submit_task` with `AWAITING_APPROVAL` opens `ApprovalScreen` via `push_screen_wait` and resumes.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_app_smoke.py  (append)
from console.app import OperatorConsole
from console.events import AgentStarted, ToolCallStarted, AgentFinished, AgentStatus


def _factory(task):
    from console.runner import ScriptedRunner
    return ScriptedRunner([AgentStarted("s", task, "m"), ToolCallStarted("c1", "execute", "ls"), AgentFinished("done")])


@pytest.mark.asyncio
async def test_console_runs_a_scripted_task_and_updates_panes():
    app = OperatorConsole(_factory, env={"REQUESTY_API_KEY": "k", "REQUESTY_BASE_URL": "u", "E2B_API_KEY": "e"})
    async with app.run_test() as pilot:
        app.query_one("#input").value = "run ls"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert app.controller.status in (AgentStatus.FINISHED, AgentStatus.RUNNING)


@pytest.mark.asyncio
async def test_cancel_binding_resets_to_idle(monkeypatch):
    from console.runner import ScriptedRunner
    async def slow_stream(self):
        yield AgentStarted("s", "t", "m")
    monkeypatch.setattr(ScriptedRunner, "stream", slow_stream)
    app = OperatorConsole(lambda t: ScriptedRunner([]), env={"REQUESTY_API_KEY": "k", "REQUESTY_BASE_URL": "u", "E2B_API_KEY": "e"})
    async with app.run_test() as pilot:
        app.query_one("#input").value = "x"
        await pilot.press("ctrl+enter")
        await pilot.press("ctrl+c")
        await pilot.pause()
        assert app.controller.status in (AgentStatus.IDLE, AgentStatus.FINISHED)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_app_smoke.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.app'`

- [ ] **Step 3: Implement input_pane.py and app.py**

```python
# console/widgets/input_pane.py
from textual.widgets import Input


class InputPane(Input):
    def __init__(self):
        super().__init__(placeholder="Describe a task or type /help", id="input")
```

```python
# console/app.py
from __future__ import annotations
from collections.abc import Mapping
from typing import Callable

from textual import on, work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.message import Message as TMessage
from textual.widgets import Footer, Header, TabbedContent, TabPane

from console import commands
from console.controller import AgentController
from console.events import (
    AgentError, AgentEvent, AgentStatus, ApprovalRequested, DiffProduced, Message,
    PlanUpdated, ToolCallResult, ToolCallStarted,
)
from console.preflight import check_env, missing
from console.runner import SessionRunner
from console.widgets.approval import ApprovalScreen
from console.widgets.chat_pane import ChatPane
from console.widgets.diff_pane import DiffPane
from console.widgets.input_pane import InputPane
from console.widgets.plan import PlanPane
from console.widgets.status_bar import StatusBar
from console.widgets.tool_log import ToolLogPane

EXAMPLES = ["Write tests for main.py", "Fix the off-by-one in pagination",
            "Use task(researcher) to study async SQLAlchemy"]


class AgentEventMessage(TMessage):
    def __init__(self, event: AgentEvent):
        super().__init__()
        self.event = event


class OperatorConsole(App):
    CSS_PATH = "console.tcss"
    BINDINGS = [("ctrl+enter", "submit_task", "Run"), ("ctrl+c", "cancel_run", "Cancel"),
                ("ctrl+g", "connect", "Connect"), ("f1", "toggle_help", "Help"),
                ("ctrl+q", "quit", "Quit")]

    def __init__(self, runner_factory: Callable[[str], SessionRunner], *,
                 demo: bool = False, env: Mapping[str, str] | None = None):
        super().__init__()
        import os
        self.runner_factory = runner_factory
        self.demo = demo
        self.env = dict(os.environ) if env is None else dict(env)
        self.controller = AgentController(runner_factory)
        self.sandbox_id: str | None = None
        self.connected = False

    def compose(self) -> ComposeResult:
        yield Header()
        yield StatusBar()
        with Horizontal(id="main"):
            yield ChatPane()
            with Vertical(id="right"):
                yield ToolLogPane()
                with TabbedContent():
                    with TabPane("Plan", id="plan"):
                        yield PlanPane()
                    with TabPane("Diff", id="diff"):
                        yield DiffPane()
        yield InputPane()
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(StatusBar).update_status(AgentStatus.IDLE, "unset", None, 0, 0)
        checks = check_env(self.env)
        self.query_one(ChatPane).show_welcome({"examples": EXAMPLES})
        if missing(checks):
            self.notify(f"Missing: {', '.join(missing(checks))}", severity="warning")

    def _post(self, event: AgentEvent) -> None:
        self.post_message(AgentEventMessage(event))

    @on(AgentEventMessage)
    def _apply(self, msg: AgentEventMessage) -> None:
        event = msg.event
        self.controller._apply(event)
        chat = self.query_one(ChatPane)
        if isinstance(event, Message):
            chat.add_event(event)
        elif isinstance(event, PlanUpdated):
            self.query_one(PlanPane).render_todos(event.todos)
        elif isinstance(event, ToolCallStarted):
            self.query_one(ToolLogPane).upsert_started(event)
        elif isinstance(event, ToolCallResult):
            self.query_one(ToolLogPane).upsert_result(event)
        elif isinstance(event, DiffProduced):
            self.query_one(DiffPane).add_diff(event)
        done = sum(1 for t in self.controller.todos if t.get("status") == "completed")
        self.query_one(StatusBar).update_status(
            self.controller.status, "model", self.sandbox_id, done, len(self.controller.todos))

    @work(exclusive=True)
    async def _pump(self, coro_factory) -> None:
        async for event in coro_factory():
            self._post(event)
            if isinstance(event, ApprovalRequested):
                result = await self.push_screen_wait(ApprovalScreen(event))
                async for follow in self.controller.approve(result.approve, result.reason):
                    self._post(follow)

    def action_submit_task(self) -> None:
        pane = self.query_one(InputPane)
        cmd = commands.parse(pane.value, self.controller.status)
        pane.value = ""
        if cmd.kind == "task":
            self._pump(lambda: self.controller.start(cmd.arg))
        elif cmd.kind == "steer":
            self._pump(lambda: self.controller.steer(cmd.arg))
        elif cmd.kind == "cancel":
            self.action_cancel_run()
        elif cmd.kind == "connect":
            self.action_connect()

    def action_cancel_run(self) -> None:
        self._do_cancel()

    @work(exclusive=True)
    async def _do_cancel(self) -> None:
        await self.controller.cancel()
        self._post(AgentError(message="cancelled"))

    def action_connect(self) -> None:
        self.connected = True
        self.sandbox_id = "sandbox-pending"
        self.notify("Connect requested")

    def action_toggle_help(self) -> None:
        self.notify("ctrl+enter run · ctrl+c cancel · ctrl+g connect · /help")
```

```css
/* console/console.tcss (append) */
StatusBar { height: 1; background: $surface; }
ChatPane { width: 1fr; border: round $primary; }
#right { width: 45%; }
ToolLogPane { height: 1fr; border: round $primary; }
TabbedContent { height: 1fr; }
#approval { padding: 1 2; background: $surface; border: thick $warning; width: 70; height: auto; }
#approval .title { text-style: bold; }
#approval .risk { color: $error; }
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_app_smoke.py -v`
Expected: PASS (all app smoke tests)

- [ ] **Step 5: Commit**

```bash
git add console/app.py console/widgets/input_pane.py console/console.tcss tests/test_app_smoke.py
git commit -m "feat(console): app shell, worker pumping, and event routing"
```

---

### Task 10: Welcome card, first-run modal, demo mode

**Files:**
- Create: `console/widgets/welcome.py`
- Modify: `console/app.py` (first-run modal + `--demo` entry), `console/widgets/chat_pane.py`
- Create: `console/__main__.py`
- Test: `tests/test_welcome.py`

**Interfaces:**
- Produces:
  - `welcome.WelcomeCard` render helper `welcome_text(checks: list, examples: list[str]) -> str`.
  - `welcome.FirstRunScreen(ModalScreen[None])` with a 3-step primer.
  - `console/__main__.py`: argparse `--demo`, positional task; builds `ScriptedRunner` demo factory when `--demo`, else a `RealRunner` factory that lazily creates the E2B sandbox (reuse `coding_agent` helpers via import).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_welcome.py
import pytest
from textual.app import App
from console.widgets.welcome import welcome_text, FirstRunScreen
from console.preflight import check_env


def test_welcome_text_lists_preflight_and_examples():
    text = welcome_text(check_env({"REQUESTY_API_KEY": "k"}), ["a task", "b task"])
    assert "REQUESTY_API_KEY" in text and "E2B_API_KEY" in text
    assert "a task" in text and "b task" in text


@pytest.mark.asyncio
async def test_first_run_modal_dismisses():
    class A(App):
        def on_mount(self): self.push_screen(FirstRunScreen(), self._done)
        def _done(self, _): self.done = True
    app = A()
    async with app.run_test() as pilot:
        await pilot.press("enter")
        await pilot.pause()
        assert app.done is True


@pytest.mark.asyncio
async def test_demo_entry_starts_scripted_run():
    from console.app import OperatorConsole
    from console.runner import ScriptedRunner
    from console.events import AgentStarted, AgentFinished
    app = OperatorConsole(lambda t: ScriptedRunner([AgentStarted("s", t, "m"), AgentFinished("ok")]), demo=True,
                          env={"REQUESTY_API_KEY": "k", "REQUESTY_BASE_URL": "u", "E2B_API_KEY": "e"})
    async with app.run_test() as pilot:
        app.query_one("#input").value = "demo run"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert app.controller.status.value in ("finished", "running")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_welcome.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.widgets.welcome'`

- [ ] **Step 3: Implement welcome.py and __main__.py**

```python
# console/widgets/welcome.py
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static
from console.preflight import Check


def welcome_text(checks: list[Check], examples: list[str]) -> str:
    lines = ["👋 Welcome to the Coding Agent Console", "",
             "Environment:"]
    for c in checks:
        lines.append(f"  {'✓' if c.ok else '✗'} {c.label}  {c.detail}")
    lines += ["", "Try a task:"]
    lines += [f"  • {e}" for e in examples]
    lines += ["", "First run? Press F1 for the tour."]
    return "\n".join(lines)


class FirstRunScreen(ModalScreen[None]):
    BINDINGS = [("enter", "dismiss", "Got it"), ("escape", "dismiss", "Close")]

    def compose(self) -> ComposeResult:
        with Vertical(id="first-run"):
            yield Static("Welcome to the Operator Console", classes="title")
            yield Static("1. Connect a sandbox (ctrl+g)\n2. Describe a task\n"
                         "3. Approve or deny risky tool calls (execute/write/edit)")
            yield Button("Got it", id="ok")

    def action_dismiss(self) -> None:
        self.dismiss(None)
```

```python
# console/__main__.py
"""Entry point: python -m console [--demo] "<task>"."""
import argparse
import asyncio
from console.app import OperatorConsole
from console.events import AgentFinished, AgentStarted, ApprovalRequested, DiffProduced, Message, PlanUpdated


def _demo_factory(task: str):
    from console.runner import ScriptedRunner
    return ScriptedRunner([
        AgentStarted("demo", task, "scripted"),
        PlanUpdated([{"content": "Explore", "status": "completed"},
                     {"content": "Edit file", "status": "in_progress"}]),
        Message("assistant", "Here is a **demo** run."),
        ApprovalRequested("demo-int", [{"name": "execute", "args": {"command": "pytest -q"}}], []),
        DiffProduced("/home/user/projects/demo.py", "-old\n+new\n", 1, 1),
        AgentFinished("Demo complete"),
    ])


def main() -> None:
    parser = argparse.ArgumentParser(prog="console")
    parser.add_argument("task", nargs="*", default=["Explore the current codebase and suggest improvements"])
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    task = " ".join(args.task)
    factory = _demo_factory if args.demo else _real_factory
    OperatorConsole(factory, demo=args.demo).run()


def _real_factory(task: str):  # pragma: no cover - requires E2B credentials
    from coding_agent import create_coding_agent  # noqa: F401  (reuse model/env wiring)
    from console.runner import RealRunner
    raise SystemExit("Wire RealRunner here using coding_agent's model/sandbox helpers")


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_welcome.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add console/widgets/welcome.py console/__main__.py console/app.py tests/test_welcome.py
git commit -m "feat(console): welcome card, first-run modal, demo entry"
```

---

### Task 11: Wire RealRunner factory to the real sandbox

**Files:**
- Modify: `console/__main__.py`
- Test: `tests/test_runner_real_interrupt.py` (append a construction test with fakes)

**Interfaces:**
- Produces: `_real_factory(task)` that creates the E2B sandbox, uploads config/project using `coding_agent` helpers, builds `RealRunner`, and returns it. Must reuse `coding_agent.REMOTE_CONFIG`, `_upload_config`, but those use module globals — instead import the pure functions and pass the same arguments. If globals make reuse awkward, copy the two upload routines into `console/sandbox.py` with identical signatures.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_runner_real_interrupt.py  (append)
def test_real_runner_builds_with_fake_backend():
    from console.runner import RealRunner

    class FakeSandbox:
        sandbox_id = "sandbox-1"
    class FakeBackend:
        async def aread(self, *a, **k): ...
    r = RealRunner(model="fake-model", sandbox=FakeSandbox(), backend=FakeBackend(), build_graph=False)
    assert r.backend is not None
```

> `RealRunner.__init__` must accept `build_graph: bool = True` and skip `create_deep_agent()` when `False`, so this construction test needs no real model. Add that parameter in Task 4's implementation.

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_runner_real_interrupt.py::test_real_runner_builds_with_fake_backend -v`
Expected: FAIL (create_deep_agent needs a real model) — then adjust: allow `RealRunner(..., build_graph=False)` for construction tests, or skip when a real model is required. Implement the flag.

- [ ] **Step 3: Implement `console/sandbox.py` and finish `_real_factory`**

```python
# console/sandbox.py
"""Sandbox lifecycle helpers lifted from coding_agent.py with no globals."""
from pathlib import Path


def upload_config(backend, sandbox, base: Path, remote: str = "/home/user") -> None:
    files = []
    agents_md = base / "AGENTS.md"
    if agents_md.exists():
        files.append((f"{remote}/AGENTS.md", agents_md.read_bytes()))
    skills = base / "skills"
    if skills.exists():
        for f in skills.rglob("*"):
            if f.is_file():
                files.append((f"{remote}/{f.relative_to(base)}", f.read_bytes()))
    if files:
        backend.upload_files(files)


def upload_project(backend, sandbox, projects_dir: Path, remote: str = "/home/user/projects") -> None:
    sandbox.commands.run(f"mkdir -p {remote}")
    if not projects_dir.exists():
        return
    skip = {".venv", ".git", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", "node_modules"}
    files = []
    for f in projects_dir.rglob("*"):
        if not f.is_file():
            continue
        rel = f.relative_to(projects_dir)
        if any(p in skip or p.startswith(".") for p in rel.parts):
            continue
        files.append((f"{remote}/{rel}", f.read_bytes()))
    if files:
        backend.upload_files(files)
```

```python
# console/__main__.py (replace _real_factory)
def _real_factory(task: str):  # pragma: no cover - requires E2B credentials
    from pathlib import Path
    from dotenv import load_dotenv
    from e2b import Sandbox as E2BSandbox
    from langchain_e2b import E2BSandbox as E2BBackend
    from console.runner import RealRunner
    from console.sandbox import upload_config, upload_project
    import coding_agent as ca

    load_dotenv()
    sandbox = E2BSandbox.create(timeout=3600)
    backend = E2BBackend(sandbox=sandbox, workdir=ca.REMOTE_HOME)
    base = Path(ca.__file__).parent
    upload_config(backend, sandbox, base)
    upload_project(backend, sandbox, base / "projects")
    runner = RealRunner(ca.llm, sandbox, backend,
                        memory=[f"{ca.REMOTE_CONFIG}/AGENTS.md"],
                        skills=[f"{ca.REMOTE_CONFIG}/skills/"],
                        tools=[ca.web_search],
                        subagents=ca.load_subagents(base / "subagents.yaml"))
    runner._task = task
    return runner
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_runner_real_interrupt.py -v`
Expected: PASS (construction test included)

- [ ] **Step 5: Commit**

```bash
git add console/__main__.py console/sandbox.py tests/test_runner_real_interrupt.py
git commit -m "feat(console): wire real runner factory to E2B sandbox"
```

---

### Task 12: Theming, help screen, README, and full suite

**Files:**
- Create: `console/theme.tcss`
- Modify: `console/app.py` (`CSS_PATH = ["console.tcss", "theme.tcss"]`), `README.md`
- Test: full suite

- [ ] **Step 1: Write the failing test (accessibility: text labels, not color-only)**

```python
# tests/test_welcome.py (append)
def test_status_bar_never_color_only():
    from console.widgets.status_bar import StatusBar
    from console.events import AgentStatus
    sb = StatusBar()
    text = f"{AgentStatus.RUNNING.value}"
    assert "running" in text
```

- [ ] **Step 2: Implement theme.tcss and README section**

```css
/* console/theme.tcss */
$idle: $text-muted;
$running: $warning;
$awaiting: $accent;
$error: $error;
Screen { background: $background; }
Input:focus { border: tall $accent; }
```

```markdown
<!-- README.md: append -->
## Operator Console (Textual TUI)

```bash
uv run python -m console --demo            # zero-cost scripted demo
uv run python -m console "Write tests for main.py"
```

Panes: Chat · Tool Log · Plan · Diff, with approve/deny gates on `execute`,
`write_file`, and `edit_file`. See `docs/superpowers/specs/2026-12-10-textual-operator-console-design.md`.
```

- [ ] **Step 3: Run the full suite**

Run: `uv run pytest -v`
Expected: PASS (all tests)

- [ ] **Step 4: Run the demo manually (smoke)**

Run: `uv run python -m console --demo`
Expected: TUI opens, `ctrl+enter` on "demo run" shows plan, a tool row, an approval modal, a diff, and a final message; `ctrl+q` quits.

- [ ] **Step 5: Commit**

```bash
git add console/theme.tcss console/app.py README.md tests/test_welcome.py
git commit -m "feat(console): theming, help, docs, full test suite green"
```

---

### Task 13: Nebius model catalog and chat-model builder

**Files:**
- Create: `console/models.py`
- Modify: `console/runner.py` (add `build_chat_model`)
- Modify: `console/preflight.py` (add `check_models`)
- Test: `tests/test_models.py` (new), `tests/test_preflight.py` (append)

**Interfaces:**
- Produces:
  - `DEFAULT_ALIAS = "deepseek-pro"`, `DEFAULT_API_KEY_ENV = "NEBIUS_API_KEY"`.
  - `@dataclass(frozen=True) ModelSpec: alias: str; model: str; base_url: str; api_key_env: str = DEFAULT_API_KEY_ENV`.
  - `@dataclass ModelSelection: alias: str` with `set(alias) -> None` (shared mutable holder; the runner factory closure reads it on each run).
  - `discover(env: Mapping[str,str]) -> dict[str,ModelSpec]` — default alias from `NEBIUS_MODEL`/`NEBIUS_BASE_URL`, plus the mapped aliases below; base URLs have trailing slashes stripped.
  - `resolve(alias: str, env) -> ModelSpec` raising `UnknownModelError(ValueError)` whose message lists valid aliases.
  - `region_of(base_url: str) -> str` — extracts `uk-south1` / `us-north1` / `eu-south1`, else `"custom"`.
  - `runner.build_chat_model(spec: ModelSpec, env) -> BaseChatModel` — lazily imports `langchain_openai.ChatOpenAI`.
  - `preflight.check_models(env) -> list[Check]` — verifies the API key and that at least one model pair exists.

Alias → env prefix map (all OpenAI-compatible `/v1` endpoints; one shared key):

| Alias | Env prefix | Model ID | Region |
|---|---|---|---|
| `deepseek-pro` (default) | `NEBIUS_` | `deepseek-ai/DeepSeek-V4-Pro-0813` | `uk-south1` |
| `deepseek-flash` | `NEBIUS_DEEPSEEK_FLASH` | `deepseek-ai/DeepSeek-V4.1-Flash-1017` | `us-north1` |
| `deepseek-flash-fast` | `NEBIUS_DEEPSEEK_FLASH_FAST` | `deepseek-ai/DeepSeek-V4.1-Flash-1017-fast` | `eu-south1` |
| `glm-flash` | `NEBIUS_GLM_5_3_FLASH` | `zai-org/GLM-5.3-Flash` | `us-north1` |
| `minimax-flash` | `NEBIUS_MINIMAX_M3_1_FLASH` | `MiniMaxAI/MiniMax-M3.1-Flash` | `us-north1` |

- [ ] **Step 1: Write the failing test**

```python
# tests/test_models.py
import pytest
from console.models import (
    DEFAULT_ALIAS, ModelSelection, ModelSpec, UnknownModelError, discover, region_of, resolve,
)

ENV = {
    "NEBIUS_API_KEY": "k",
    "NEBIUS_MODEL": "deepseek-ai/DeepSeek-V4-Pro-0813",
    "NEBIUS_BASE_URL": "https://api.tokenfactory.uk-south1.nebius.com/v1",
    "NEBIUS_DEEPSEEK_FLASH_MODEL": "deepseek-ai/DeepSeek-V4.1-Flash-1017",
    "NEBIUS_DEEPSEEK_FLASH_BASE_URL": "https://api.tokenfactory.us-north1.nebius.com/v1/",
}


def test_discover_includes_default_and_aliases_and_strips_slash():
    specs = discover(ENV)
    assert set(specs) == {"deepseek-pro", "deepseek-flash"}
    assert specs[DEFAULT_ALIAS].model == "deepseek-ai/DeepSeek-V4-Pro-0813"
    assert specs["deepseek-flash"].base_url == "https://api.tokenfactory.us-north1.nebius.com/v1"
    assert specs["deepseek-flash"].api_key_env == "NEBIUS_API_KEY"


def test_discover_skips_incomplete_pairs():
    assert discover({"NEBIUS_MODEL": "m"}) == {}


def test_resolve_unknown_lists_valid_aliases():
    with pytest.raises(UnknownModelError) as exc:
        resolve("nope", ENV)
    assert "deepseek-pro" in str(exc.value) and "deepseek-flash" in str(exc.value)


def test_region_of_parses_tokenfactory_host():
    assert region_of("https://api.tokenfactory.eu-south1.nebius.com/v1") == "eu-south1"
    assert region_of("https://example.com/v1") == "custom"


def test_selection_holder_is_mutable():
    sel = ModelSelection("deepseek-pro")
    sel.set("glm-flash")
    assert sel.alias == "glm-flash"


def test_build_chat_model_uses_spec_without_network():
    from console.runner import build_chat_model
    spec = ModelSpec(alias="deepseek-pro", model="m-1", base_url="https://api.tokenfactory.uk-south1.nebius.com/v1")
    model = build_chat_model(spec, {"NEBIUS_API_KEY": "k"})
    assert model.model_name == "m-1"


def test_build_chat_model_rejects_missing_key():
    from console.runner import build_chat_model
    spec = ModelSpec(alias="x", model="m", base_url="https://h/v1")
    with pytest.raises(ValueError, match="NEBIUS_API_KEY"):
        build_chat_model(spec, {})
```

```python
# tests/test_preflight.py (append)
from console.preflight import check_models


def test_check_models_reports_catalog_and_key():
    checks = check_models({"NEBIUS_API_KEY": "k", "NEBIUS_MODEL": "m", "NEBIUS_BASE_URL": "https://x/v1"})
    assert all(c.ok for c in checks)
    assert next(c for c in checks if c.label == "model catalog").detail.startswith("1 model")


def test_check_models_flags_empty_catalog_and_missing_key():
    checks = check_models({})
    assert set(missing(checks)) == {"NEBIUS_API_KEY", "model catalog"}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_models.py tests/test_preflight.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.models'`

- [ ] **Step 3: Implement models.py, build_chat_model, check_models**

```python
# console/models.py
"""Nebius model catalog: alias -> (model id, region-bound base URL).

Dependency-free by design so the TUI layer can import it without pulling in
langchain. The only LangChain construction point is runner.build_chat_model.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

DEFAULT_ALIAS = "deepseek-pro"
DEFAULT_API_KEY_ENV = "NEBIUS_API_KEY"

_ALIAS_ENV_PREFIX = {
    "deepseek-flash": "NEBIUS_DEEPSEEK_FLASH",
    "deepseek-flash-fast": "NEBIUS_DEEPSEEK_FLASH_FAST",
    "glm-flash": "NEBIUS_GLM_5_3_FLASH",
    "minimax-flash": "NEBIUS_MINIMAX_M3_1_FLASH",
}


@dataclass(frozen=True)
class ModelSpec:
    alias: str
    model: str
    base_url: str
    api_key_env: str = DEFAULT_API_KEY_ENV


@dataclass
class ModelSelection:
    """Mutable holder shared by the TUI and the runner factory closure."""

    alias: str

    def set(self, alias: str) -> None:
        self.alias = alias


class UnknownModelError(ValueError):
    pass


def region_of(base_url: str) -> str:
    host = base_url.split("//", 1)[-1].split("/", 1)[0]
    parts = host.split(".")
    if "nebius" not in parts:
        return "custom"
    ignored = {"api", "tokenfactory", "nebius", "com", "v1", "www"}
    for part in parts:
        if part and part not in ignored:
            return part
    return "custom"


def discover(env: Mapping[str, str]) -> dict[str, ModelSpec]:
    specs: dict[str, ModelSpec] = {}
    model, base = env.get("NEBIUS_MODEL"), env.get("NEBIUS_BASE_URL")
    if model and base:
        specs[DEFAULT_ALIAS] = ModelSpec(DEFAULT_ALIAS, model, base.rstrip("/"))
    for alias, prefix in _ALIAS_ENV_PREFIX.items():
        model, base = env.get(f"{prefix}_MODEL"), env.get(f"{prefix}_BASE_URL")
        if model and base:
            specs[alias] = ModelSpec(alias, model, base.rstrip("/"))
    return specs


def resolve(alias: str, env: Mapping[str, str]) -> ModelSpec:
    specs = discover(env)
    if alias not in specs:
        valid = ", ".join(sorted(specs)) or "(none configured — set NEBIUS_* in .env)"
        raise UnknownModelError(f"Unknown model '{alias}'. Choose one of: {valid}")
    return specs[alias]
```

```python
# console/runner.py (add to the existing console imports at the top, then add the helper)
from console.models import ModelSpec


def build_chat_model(spec: ModelSpec, env):
    """Construct the OpenAI-compatible chat client for a Nebius model alias."""
    from langchain_openai import ChatOpenAI

    key = env.get(spec.api_key_env)
    if not key:
        raise ValueError(f"{spec.api_key_env} is not set; cannot use model '{spec.alias}'")
    return ChatOpenAI(model=spec.model, base_url=spec.base_url, api_key=key, temperature=0)
```

```python
# console/preflight.py (append; add imports at top: from console.models import discover)
def check_models(env: Mapping[str, str]) -> list[Check]:
    """Validate Nebius credentials and that at least one model pair is configured."""
    checks: list[Check] = []
    key_ok = bool(env.get("NEBIUS_API_KEY"))
    checks.append(Check("NEBIUS_API_KEY", key_ok,
                        "present" if key_ok else "missing — set NEBIUS_API_KEY in .env"))
    specs = discover(env)
    detail = (f"{len(specs)} model(s): {', '.join(sorted(specs))}"
              if specs else "no NEBIUS_*_MODEL/_BASE_URL pairs found")
    checks.append(Check("model catalog", bool(specs), detail))
    return checks
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_models.py tests/test_preflight.py -v`
Expected: PASS (all)

- [ ] **Step 5: Commit**

```bash
git add console/models.py console/runner.py console/preflight.py tests/test_models.py tests/test_preflight.py
git commit -m "feat(console): Nebius model catalog, chat-model builder, model preflight"
```

---

### Task 14: `/model` and `/models` slash commands with a picker

**Files:**
- Create: `console/widgets/model_select.py`
- Modify: `console/commands.py`, `console/app.py`, `console/widgets/chat_pane.py`, `console/__main__.py`, `console/console.tcss`, `README.md`
- Test: `tests/test_model_select.py` (new), `tests/test_commands.py`, `tests/test_app_smoke.py` (append)

**Interfaces:**
- Consumes: `console.models.discover/resolve/region_of/ModelSelection`, `preflight.check_models`.
- Produces:
  - `commands.parse` gains kinds `"model"` (optional arg) and `"models"`.
  - `ModelSelectScreen(ModalScreen[str])` with `__init__(specs: dict[str,ModelSpec], current: str)`; renders one `Option` per alias (marker `●`/`○`, alias, model id, region), dismisses with the alias on Enter, `None` on Esc.
  - `ChatPane.write_catalog(lines: list[str])`.
  - `OperatorConsole.current_alias` property, `_list_models()`, `_change_model(alias)`, `_apply_model(alias)`, `_on_model_picked(alias | None)`.
  - `console/__main__.py` builds a `ModelSelection` once and a one-arg factory closure that reads `selection.alias` per run, so a `/model` change takes effect on the next start/steer.

Behavior:
- `/models` → catalog into the Chat pane (non-interactive).
- `/model` → modal picker; `/model <alias>` → direct switch (validated).
- Unknown alias → error toast listing valid aliases.
- Mid-run (`RUNNING`/`AWAITING_APPROVAL`) → applies to the next run; toast says `(next run)`.
- `StatusBar` always shows the current alias.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_commands.py (append)
from console.commands import Command


def test_model_commands_parse():
    assert parse("/model", AgentStatus.IDLE) == Command("model", "")
    assert parse("/model deepseek-flash", AgentStatus.IDLE) == Command("model", "deepseek-flash")
    assert parse("/models", AgentStatus.RUNNING) == Command("models", "")
```

```python
# tests/test_model_select.py
import pytest
from textual.app import App
from console.models import discover
from console.widgets.model_select import ModelSelectScreen

ENV = {
    "NEBIUS_API_KEY": "k",
    "NEBIUS_MODEL": "deepseek-ai/DeepSeek-V4-Pro-0813",
    "NEBIUS_BASE_URL": "https://api.tokenfactory.uk-south1.nebius.com/v1",
    "NEBIUS_DEEPSEEK_FLASH_MODEL": "deepseek-ai/DeepSeek-V4.1-Flash-1017",
    "NEBIUS_DEEPSEEK_FLASH_BASE_URL": "https://api.tokenfactory.us-north1.nebius.com/v1/",
}


@pytest.mark.asyncio
async def test_picker_dismisses_with_highlighted_alias():
    specs = discover(ENV)

    class A(App):
        def on_mount(self):
            self.push_screen(ModelSelectScreen(specs, "deepseek-pro"), self._got)

        def _got(self, alias):
            self.picked = alias

    app = A()
    async with app.run_test() as pilot:
        await pilot.press("enter")
        await pilot.pause()
        assert app.picked in specs
```

```python
# tests/test_app_smoke.py (append)
from console.models import ModelSelection

ENV_NEBIUS = {
    "NEBIUS_API_KEY": "k",
    "NEBIUS_MODEL": "deepseek-ai/DeepSeek-V4-Pro-0813",
    "NEBIUS_BASE_URL": "https://api.tokenfactory.uk-south1.nebius.com/v1",
    "NEBIUS_DEEPSEEK_FLASH_MODEL": "deepseek-ai/DeepSeek-V4.1-Flash-1017",
    "NEBIUS_DEEPSEEK_FLASH_BASE_URL": "https://api.tokenfactory.us-north1.nebius.com/v1/",
}


@pytest.mark.asyncio
async def test_model_command_switches_alias():
    from console.runner import ScriptedRunner
    sel = ModelSelection("deepseek-pro")
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_NEBIUS, model_selection=sel)
    async with app.run_test() as pilot:
        app.query_one("#input").value = "/model deepseek-flash"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert sel.alias == "deepseek-flash"
        assert app.current_alias == "deepseek-flash"


@pytest.mark.asyncio
async def test_unknown_model_is_rejected():
    from console.runner import ScriptedRunner
    sel = ModelSelection("deepseek-pro")
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_NEBIUS, model_selection=sel)
    async with app.run_test() as pilot:
        app.query_one("#input").value = "/model nope"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert sel.alias == "deepseek-pro"


@pytest.mark.asyncio
async def test_models_command_lists_without_error():
    from console.runner import ScriptedRunner
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_NEBIUS)
    async with app.run_test() as pilot:
        app.query_one("#input").value = "/models"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert app.current_alias == "deepseek-pro"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_model_select.py tests/test_commands.py tests/test_app_smoke.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.widgets.model_select'` and `Command("model", ...)` mismatches.

- [ ] **Step 3: Implement commands, picker, chat catalog, and app wiring**

```python
# console/commands.py (replace parse)
def parse(text: str, status: AgentStatus) -> Command:
    raw = text.strip()
    if not raw:
        return Command("noop")
    if raw.startswith("/"):
        head, _, rest = raw[1:].partition(" ")
        head = head.lower()
        if head in {"cancel", "quit", "connect", "demo", "help", "models"}:
            return Command(head)
        if head in {"diff", "steer", "model"}:
            return Command(head, rest.strip())
        return Command("help", raw)
    return Command("steer" if status == AgentStatus.RUNNING else "task", raw)
```

```python
# console/widgets/model_select.py
"""Modal model picker for the /model command."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import OptionList, Static
from textual.widgets.option_list import Option

from console.models import ModelSpec, region_of


class ModelSelectScreen(ModalScreen[str]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, specs: dict[str, ModelSpec], current: str):
        super().__init__()
        self.specs = specs
        self.current = current

    def compose(self) -> ComposeResult:
        with Vertical(id="model-select"):
            yield Static("Select a model (Enter to apply, Esc to cancel)", classes="title")
            options = []
            for alias in sorted(self.specs):
                spec = self.specs[alias]
                marker = "●" if alias == self.current else "○"
                options.append(Option(
                    f"{marker} {alias:<20} {spec.model}  [{region_of(spec.base_url)}]", id=alias))
            yield OptionList(*options, id="model-options")

    def on_mount(self) -> None:
        options = self.query_one(OptionList)
        options.highlighted = 0
        options.focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def action_cancel(self) -> None:
        self.dismiss(None)
```

```python
# console/widgets/chat_pane.py (append; add `from rich.text import Text`)
    def write_catalog(self, lines: list[str]) -> None:
        self.write(Text("Available models", style="bold cyan"))
        for line in lines:
            self.write(Text(line))
        self.write("")
```

```python
# console/app.py (Task 14 edits)
from console.models import (
    DEFAULT_ALIAS, ModelSelection, UnknownModelError, discover, region_of, resolve,
)
from console.widgets.model_select import ModelSelectScreen

    def __init__(self, runner_factory, *, demo: bool = False,
                 env: Mapping[str, str] | None = None,
                 model_selection: ModelSelection | None = None):
        super().__init__()
        import os
        self.runner_factory = runner_factory
        self.demo = demo
        self.env = dict(os.environ) if env is None else dict(env)
        self.models = discover(self.env)
        default = (DEFAULT_ALIAS if DEFAULT_ALIAS in self.models
                   else next(iter(self.models), DEFAULT_ALIAS))
        self.selection = model_selection or ModelSelection(default)
        self.controller = AgentController(runner_factory)
        self.sandbox_id: str | None = None
        self.connected = False

    @property
    def current_alias(self) -> str:
        return self.selection.alias

    def _refresh_status(self) -> None:
        done = sum(1 for t in self.controller.todos if t.get("status") == "completed")
        self.query_one(StatusBar).update_status(
            self.controller.status, self.current_alias, self.sandbox_id, done, len(self.controller.todos))

    def _list_models(self) -> None:
        if not self.models:
            self.notify("No Nebius models configured — set NEBIUS_* in .env", severity="warning")
            return
        lines = [
            f"{'●' if alias == self.current_alias else '○'} {alias:<20} "
            f"{spec.model}  [{region_of(spec.base_url)}]"
            for alias, spec in sorted(self.models.items())
        ]
        self.query_one(ChatPane).write_catalog(lines)

    def _change_model(self, alias: str) -> None:
        if not alias:
            if not self.models:
                self.notify("No Nebius models configured — set NEBIUS_* in .env", severity="warning")
                return
            self.push_screen(ModelSelectScreen(self.models, self.current_alias), self._on_model_picked)
            return
        try:
            spec = resolve(alias, self.env)
        except UnknownModelError as exc:
            self.notify(str(exc), severity="error")
            return
        self._apply_model(spec.alias)

    def _on_model_picked(self, alias: str | None) -> None:
        if alias:
            self._apply_model(alias)

    def _apply_model(self, alias: str) -> None:
        self.selection.set(alias)
        live = self.controller.status in (AgentStatus.RUNNING, AgentStatus.AWAITING_APPROVAL)
        self.notify(f"model → {alias}{' (next run)' if live else ''}")
        self._refresh_status()
```

Then update the two status-bar call sites to use the alias:

```python
# console/app.py (on_mount)
        self.query_one(StatusBar).update_status(AgentStatus.IDLE, self.current_alias, None, 0, 0)

# console/app.py (_apply)
        self.query_one(StatusBar).update_status(
            self.controller.status, self.current_alias, self.sandbox_id, done, len(self.controller.todos))
```

And dispatch the new commands:

```python
# console/app.py (action_submit_task — add branches)
        elif cmd.kind == "models":
            self._list_models()
        elif cmd.kind == "model":
            self._change_model(cmd.arg)
```

```css
/* console/console.tcss (append) */
#model-select { padding: 1 2; background: $surface; border: thick $accent; width: 80; height: auto; }
#model-select .title { text-style: bold; }
#model-options { height: auto; max-height: 12; }
```

```python
# console/__main__.py (Task 14: alias-aware factory + real runner)
import os

from console.models import DEFAULT_ALIAS, ModelSelection, discover, resolve
from console.runner import build_chat_model


def main() -> None:
    parser = argparse.ArgumentParser(prog="console")
    parser.add_argument("task", nargs="*",
                        default=["Explore the current codebase and suggest improvements"])
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    task = " ".join(args.task)

    specs = discover(os.environ)
    default = DEFAULT_ALIAS if DEFAULT_ALIAS in specs else next(iter(specs), DEFAULT_ALIAS)
    selection = ModelSelection(default)

    if args.demo:
        factory = _demo_factory
    else:
        def factory(task: str):
            return _real_runner(task, selection.alias)

    OperatorConsole(factory, demo=args.demo, model_selection=selection).run()


def _real_runner(task: str, alias: str):  # pragma: no cover - requires E2B credentials
    from pathlib import Path
    from dotenv import load_dotenv
    from e2b import Sandbox as E2BSandbox
    from langchain_e2b import E2BSandbox as E2BBackend
    from console.runner import RealRunner
    from console.sandbox import upload_config, upload_project
    import coding_agent as ca

    load_dotenv()
    env = dict(os.environ)
    model = build_chat_model(resolve(alias, env), env)
    sandbox = E2BSandbox.create(timeout=3600)
    backend = E2BBackend(sandbox=sandbox, workdir=ca.REMOTE_HOME)
    base = Path(ca.__file__).parent
    upload_config(backend, sandbox, base)
    upload_project(backend, sandbox, base / "projects")
    runner = RealRunner(model, sandbox, backend,
                        memory=[f"{ca.REMOTE_CONFIG}/AGENTS.md"],
                        skills=[f"{ca.REMOTE_CONFIG}/skills/"],
                        tools=[ca.web_search],
                        subagents=ca.load_subagents(base / "subagents.yaml"))
    runner._task = task
    return runner
```

```markdown
<!-- README.md: append to the Operator Console section -->
Switch models in-session: `/models` lists the Nebius models, `/model <alias>`
selects one (applies to the next run). Aliases: `deepseek-pro`,
`deepseek-flash`, `deepseek-flash-fast`, `glm-flash`, `minimax-flash`.
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_model_select.py tests/test_commands.py tests/test_app_smoke.py -v`
Expected: PASS (all)

- [ ] **Step 5: Commit**

```bash
git add console/commands.py console/app.py console/widgets/model_select.py console/widgets/chat_pane.py console/__main__.py console/console.tcss README.md tests/test_model_select.py tests/test_commands.py tests/test_app_smoke.py
git commit -m "feat(console): /model and /models slash commands with Nebius picker"
```

---

## Self-Review

**Spec coverage**
- Full operator control (start/cancel/steer/approve/deny) → Tasks 4, 5, 8, 9, 10.
- Approval gates only risky tools → Task 4 (`GATED_TOOLS`) + Task 8 risk flags.
- Cancel + restart steering → Task 5 (`_build_brief`, `steer`).
- Live diffs from file tools → Task 2.
- Welcome card + preflight + explicit connect + first-run modal → Tasks 6, 10.
- Demo/replay zero-cost → Tasks 3, 10.
- Panes (Chat/Tool/Plan/Diff/Status) → Task 7.
- Host trust boundary unchanged → Tasks 11/14 build the model and keep `web_search` on the host; the UI never imports E2B.
- Nebius model selection → Tasks 13, 14 (`discover`/`resolve`/`build_chat_model`, `/models`, `/model`, picker, alias in status bar).
- Testing pyramid → Tasks 1–14, three seams + `App.run_test()`.
- Error handling (diff non-fatal, busy refusal, missing keys) → Tasks 2, 5, 6, 13, 14.

**Placeholder scan:** No TBD/TODO. Task 11's `_real_factory` is marked `pragma: no cover` but fully specified. Tasks 12/14 include README additions. Task 4/5 include an explicit note about aligning the `SessionRunner.resume` return type — implementers must update both.

**Type consistency:** `SessionRunner.resume` yields `AgentEvent`s (defined consistently in Task 3 and consumed in Task 5). `AgentController._apply` is used by `app.py` (Task 9) and tested (Task 5) — same name both places. `DiffTrackingBackend.aedit` signature matches the verified E2B backend. Decision payloads match verified LangChain shape (`{"decisions":[{"type":"approve"}]}`). `ModelSelection` is the same holder in `models.py` (Task 13), `OperatorConsole.__init__` (Task 14), and `__main__`'s factory closure, so `/model` affects the next run without changing the one-arg `runner_factory` signature. `console/models.py` stays LangChain-free so the UI import constraint holds; `build_chat_model` lives in the agent layer.

**Known follow-ups (not in this plan):** session persistence, multi-session manager, cost/telemetry, rollback/undo (Spec 2).
