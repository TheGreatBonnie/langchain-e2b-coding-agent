# Persistence & Observability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Durable sessions with full resume (SQLite checkpointer + paused E2B sandbox reconnect) and token observability, surfaced via a `/sessions` palette, `/new`, and `--continue`.

**Architecture:** A new `console/session_store.py` owns the SQLite DB (LangGraph `SqliteSaver` checkpoints + our `sessions` table) and degrades to ephemeral in-memory behavior on any storage failure. The E2B lease gains pause-on-exit/connect-on-resume with in-lease fallback to a fresh sandbox. The app owns session-row writes (title/sandbox/tokens) driven by existing events; the runner gains checkpointer injection and per-turn token counters from complete AI messages' `usage_metadata`.

**Tech Stack:** Python 3.11, Textual 8.2.8, LangGraph/LangChain, `langgraph-checkpoint-sqlite`, E2B SDK, pytest-asyncio (auto mode).

**Spec:** `docs/superpowers/specs/2026-12-17-persistence-observability-design.md`

## Global Constraints

- Storage lives at `$CODING_AGENT_HOME/sessions.db`, default `~/.config/coding-agent/sessions.db`.
- Tokens only — no currency/cost conversion anywhere.
- Storage failure must never block a run: fall back to `InMemorySaver` + no session rows, with a logged warning.
- Home screen stays list-free; resume is via `/sessions` palette, `/new`, or `--continue` only.
- Paused-sandbox cleanup/deletion UI is out of scope for this plan.
- Existing behavior preserved: model switch invalidates the runner (now rebuilt on the same thread), sync-back still runs on finish/error/exit before pause.
- Stage only named files per commit; never `git add .`. `coding_agent.py` and `opencode.json` working-tree changes are the user's — do not stage them. `docs/` is gitignored: `git add -f` for spec/plan files.

---

### Task 1: Session store + checkpointer factory

**Files:**
- Modify: `pyproject.toml` (add dependency via `uv add langgraph-checkpoint-sqlite`)
- Create: `console/session_store.py`
- Test: `tests/test_session_store.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `state_dir() -> Path` — `$CODING_AGENT_HOME` or `~/.config/coding-agent`
  - `class SessionStore(db_path: Path)` with `.saver` (LangGraph checkpointer or `None`), methods: `create_or_update(thread_id, title=None, model_alias=None, project_name=None, sandbox_id=None)`, `add_tokens(thread_id, input_tokens, output_tokens)`, `touch(thread_id, last_error=None)`, `get(thread_id) -> dict | None`, `list_recent(limit=20) -> list[dict]`, `latest() -> dict | None`, `close()`
  - `make_checkpointer(db_path: Path) -> CheckpointerHandle | None`; handle has `.saver` and `.close()`. `None` on any failure (logged).
  - Row dicts use column names: `thread_id, title, model_alias, project_name, sandbox_id, created_at, updated_at, input_tokens, output_tokens, last_error`.

- [ ] **Step 1: Add dependency**

Run: `uv add langgraph-checkpoint-sqlite`
Verify import: `uv run python -c "from langgraph.checkpoint.sqlite import SqliteSaver; print(SqliteSaver)"`

- [ ] **Step 2: Write failing tests**

```python
# tests/test_session_store.py
from console.session_store import SessionStore, state_dir


def test_state_dir_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("CODING_AGENT_HOME", str(tmp_path))
    assert state_dir() == tmp_path


def test_store_crud_and_latest(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    store.create_or_update("t1", title="first task", model_alias="deepseek-pro",
                           project_name="calc", sandbox_id="sb-1")
    store.create_or_update("t2", title="second")
    row = store.get("t1")
    assert row["title"] == "first task" and row["sandbox_id"] == "sb-1"
    assert store.latest()["thread_id"] == "t2"  # most recently touched
    store.add_tokens("t1", 100, 40)
    store.add_tokens("t1", 5, 5)
    row = store.get("t1")
    assert (row["input_tokens"], row["output_tokens"]) == (105, 45)
    assert [r["thread_id"] for r in store.list_recent()] == ["t1", "t2"]
    store.close()


def test_saver_roundtrip_thread_isolation(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    assert store.saver is not None
    # LangGraph checkpoint round-trip via put/get with minimal config
    from langgraph.checkpoint.base import Checkpoint, CheckpointMetadata
    cfg = {"configurable": {"thread_id": "t1", "checkpoint_ns": "", "checkpoint_id": "1"}}
    ckpt = Checkpoint(v=1, id="1", ts="2026-12-17T00:00:00Z", channel_values={},
                      channel_versions={}, versions_seen={}, updated_channels=[])
    meta = CheckpointMetadata(source="loop", step=0, writes={}, parents={})
    store.saver.put(cfg, ckpt, meta, {})
    got = store.saver.get_tuple({**cfg, "configurable": {"thread_id": "t1", "checkpoint_ns": ""}})
    assert got is not None and got.checkpoint["id"] == "1"
    other = store.saver.get_tuple({**cfg, "configurable": {"thread_id": "t2", "checkpoint_ns": ""}})
    assert other is None
    store.close()
```

- [ ] **Step 3: Run tests to verify failure**

Run: `uv run pytest tests/test_session_store.py -v`
Expected: FAIL (`ModuleNotFoundError: console.session_store`)

- [ ] **Step 4: Implement `console/session_store.py`**

```python
"""Durable session storage: SQLite checkpoints + session metadata."""
from __future__ import annotations

import logging
import os
import sqlite3
import time
from pathlib import Path

logger = logging.getLogger(__name__)


def state_dir() -> Path:
    override = os.environ.get("CODING_AGENT_HOME")
    if override:
        return Path(override)
    return Path.home() / ".config" / "coding-agent"


class CheckpointerHandle:
    def __init__(self, saver, cm):
        self.saver = saver
        self._cm = cm

    def close(self) -> None:
        try:
            self._cm.__exit__(None, None, None)
        except Exception:  # noqa: BLE001
            pass


def make_checkpointer(db_path: Path) -> CheckpointerHandle | None:
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver

        db_path.parent.mkdir(parents=True, exist_ok=True)
        cm = SqliteSaver.from_conn_string(str(db_path))
        saver = cm.__enter__()
        saver.setup()
        return CheckpointerHandle(saver, cm)
    except Exception as exc:  # noqa: BLE001 - storage must never block runs
        logger.warning("checkpointer unavailable, running ephemeral: %s", exc)
        return None


class SessionStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self._handle = make_checkpointer(self.db_path)
        self.saver = self._handle.saver if self._handle else None
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS sessions (
                thread_id TEXT PRIMARY KEY, title TEXT, model_alias TEXT,
                project_name TEXT, sandbox_id TEXT,
                created_at REAL, updated_at REAL,
                input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0,
                last_error TEXT)"""
        )
        self._conn.commit()

    @property
    def available(self) -> bool:
        return self._conn is not None

    def create_or_update(self, thread_id, title=None, model_alias=None,
                         project_name=None, sandbox_id=None) -> None:
        now = time.time()
        self._conn.execute(
            """INSERT INTO sessions (thread_id, title, model_alias, project_name,
                   sandbox_id, created_at, updated_at, input_tokens, output_tokens)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0)
               ON CONFLICT(thread_id) DO UPDATE SET
                   title = COALESCE(excluded.title, sessions.title),
                   model_alias = COALESCE(excluded.model_alias, sessions.model_alias),
                   project_name = COALESCE(excluded.project_name, sessions.project_name),
                   sandbox_id = COALESCE(excluded.sandbox_id, sessions.sandbox_id),
                   updated_at = excluded.updated_at""",
            (thread_id, title, model_alias, project_name, sandbox_id, now, now),
        )
        self._conn.commit()

    def add_tokens(self, thread_id, input_tokens: int, output_tokens: int) -> None:
        self._conn.execute(
            """UPDATE sessions SET input_tokens = input_tokens + ?,
                   output_tokens = output_tokens + ?, updated_at = ?
               WHERE thread_id = ?""",
            (int(input_tokens), int(output_tokens), time.time(), thread_id),
        )
        self._conn.commit()

    def touch(self, thread_id, last_error=None) -> None:
        self._conn.execute(
            """UPDATE sessions SET updated_at = ?,
                   last_error = COALESCE(?, last_error) WHERE thread_id = ?""",
            (time.time(), last_error, thread_id),
        )
        self._conn.commit()

    def get(self, thread_id) -> dict | None:
        row = self._conn.execute(
            "SELECT * FROM sessions WHERE thread_id = ?", (thread_id,)).fetchone()
        return dict(row) if row else None

    def list_recent(self, limit: int = 20) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def latest(self) -> dict | None:
        rows = self.list_recent(1)
        return rows[0] if rows else None

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:  # noqa: BLE001
            pass
        if self._handle:
            self._handle.close()
```

Note: two connections to the same DB file (saver + metadata) is fine for a
single-process console; WAL not required.

- [ ] **Step 5: Run tests to verify pass**

Run: `uv run pytest tests/test_session_store.py -v`
Expected: PASS (adjust `Checkpoint(...)` construction to the installed
langgraph-checkpoint-sqlite version's accepted kwargs if the constructor
signature differs — keep the round-trip assertion).

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml uv.lock console/session_store.py tests/test_session_store.py
git commit -m "feat(persistence): sqlite session store + checkpointer factory (ephemeral fallback)"
```

---

### Task 2: Runner checkpointer injection + token accounting

**Files:**
- Modify: `console/events.py` (`AgentFinished` fields)
- Modify: `console/runner.py` (`_messages_to_events` usage param, `RealRunner` checkpointer + counters)
- Test: `tests/test_persistence.py` (new)

**Interfaces:**
- Consumes: nothing from Task 1 (saver is opaque here).
- Produces:
  - `AgentFinished.text, duration_s, reason, tool_error_count, last_error, input_tokens=0, output_tokens=0`
  - `_messages_to_events(messages, seen_ids, tool_names=None, tool_paths=None, usage=None)` — when `usage` dict `{"input":0,"output":0}` passed, adds each *complete* AI message's `usage_metadata` (`input_tokens`/`output_tokens` keys) exactly once (seen-dedup already guarantees once).
  - `RealRunner(..., checkpointer=None)` — passed to `create_deep_agent(checkpointer=…)`; default `InMemorySaver()` preserves current behavior.

- [ ] **Step 1: Write failing tests**

```python
# tests/test_persistence.py
import pytest


@pytest.mark.asyncio
async def test_runner_counts_tokens_from_complete_messages_only():
    from langchain_core.messages import AIMessage, AIMessageChunk

    from console.events import AgentFinished
    from console.runner import RealRunner

    class FakeBackend:
        async def aread(self, *a, **k): ...

    class FakeGraph:
        async def astream(self, _input, **kwargs):
            yield {"type": "messages", "ns": [], "data": (
                AIMessageChunk(content="Hel", id="m1",
                               usage_metadata={"input_tokens": 999, "output_tokens": 999}), {})}
            yield {"type": "values", "ns": [], "data": {"messages": [
                AIMessage(content="Hello", id="m1",
                          usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})]}}

    runner = RealRunner(model="fake", sandbox=object(), backend=FakeBackend(), build_graph=False)
    runner._graph = FakeGraph()
    runner._task = "t"
    events = [e async for e in runner.stream()]
    finished = events[-1]
    assert isinstance(finished, AgentFinished)
    assert (finished.input_tokens, finished.output_tokens) == (10, 5)  # chunk usage ignored
```

- [ ] **Step 2: Run test to verify failure**

Run: `uv run pytest tests/test_persistence.py -v`
Expected: FAIL (`TypeError` on `input_tokens` kwarg / attribute missing)

- [ ] **Step 3: Implement**

In `console/events.py` add fields to `AgentFinished`:
```python
    input_tokens: int = 0
    output_tokens: int = 0
```

In `console/runner.py`:
- `_messages_to_events(..., usage=None)`: after the AI-message branch, when
  `usage is not None` and role is ai/assistant, read
  `_field(msg, "usage_metadata")` dict and add `input_tokens`/`output_tokens`.
- `RealRunner.__init__`: add `checkpointer=None` param; store
  `self._usage = {"input": 0, "output": 0}`; pass
  `checkpointer=checkpointer or InMemorySaver()` to `create_deep_agent`.
- `_begin_turn`: reset `self._usage = {"input": 0, "output": 0}`.
- Pass `self._usage` at all three `_messages_to_events` call sites and via
  `_snapshot_to_events(..., usage=...)` (add param there too).
- `_pump` finish yield: add `input_tokens=self._usage["input"], output_tokens=self._usage["output"]`.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_persistence.py tests/test_runner_real_interrupt.py tests/test_error_surfacing.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add console/events.py console/runner.py tests/test_persistence.py
git commit -m "feat(runner): injectable checkpointer + per-turn token accounting from complete messages"
```

---

### Task 3: Controller steer reuse

**Files:**
- Modify: `console/controller.py` (`steer()` body)
- Test: `tests/test_persistence.py` (append)

**Interfaces:**
- Consumes: `RealRunner.continue_with(task)` (exists), `AgentController._runner`.
- Produces: `steer()` reuses a cached runner with `continue_with` when available; otherwise the existing factory-rebuild path unchanged.

- [ ] **Step 1: Write failing test**

```python
@pytest.mark.asyncio
async def test_steer_reuses_runner_via_continue_with():
    from console.controller import AgentController
    from console.events import AgentFinished, AgentStarted

    builds = []

    class Runner:
        def __init__(self): self.continued = []; self.cancelled = False
        async def stream(self):
            yield AgentStarted("s", "t", "m"); yield AgentFinished("done")
        async def continue_with(self, task):
            self.continued.append(task)
            yield AgentStarted("s", task, "m"); yield AgentFinished("done")
        async def resume(self, decision):
            if False: yield
        async def cancel(self): self.cancelled = True

    runner = Runner()
    def factory(task):
        builds.append(task)
        return runner

    ctrl = AgentController(factory)
    _ = [e async for e in ctrl.start("first")]
    _ = [e async for e in ctrl.steer("change direction")]
    assert builds == ["first"]            # no rebuild on steer
    assert runner.cancelled is True
    assert len(runner.continued) == 1 and "change direction" in runner.continued[0]
```

- [ ] **Step 2: Run test to verify failure**

Run: `uv run pytest tests/test_persistence.py::test_steer_reuses_runner_via_continue_with -v`
Expected: FAIL (factory invoked twice / `continued` empty)

- [ ] **Step 3: Implement**

In `AgentController.steer`, replace the rebuild block: after
`await self._runner.cancel()` (existing) and brief construction, if
`self._runner is not None and hasattr(self._runner, "continue_with")`:
yield `UserMessage`, then stream `continue_with(brief)` applying events —
mirroring the reuse branch already in `start()`. Keep counters reset and
the existing try/except `_to_agent_error` behavior. Else keep current
factory path.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_persistence.py tests/test_controller.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add console/controller.py tests/test_persistence.py
git commit -m "feat(controller): steer reuses session runner via continue_with instead of rebuilding"
```

---

### Task 4: Lease pause/connect + creator resume path

**Files:**
- Modify: `console/__main__.py` (`_SandboxLease`, `_default_sandbox_creator`, `main()` finally, `--continue` argument plumbing is Task 6 — here only lease/creator)
- Test: `tests/test_persistence.py` (append lease tests with fake E2B modules, pattern from `tests/test_project_selection.py`)

**Interfaces:**
- Consumes: `SandboxSetupError` (existing, `console/sandbox.py`).
- Produces:
  - `_default_sandbox_creator(project_selection=None, resume_sandbox_id=None)`: fresh path unchanged; if `resume_sandbox_id`, `sandbox = E2BSandbox.connect(resume_sandbox_id, timeout=3600)` wrapped in `SandboxSetupError("connect", …)` on failure, backend wrap as today, then return early (skip uploads/mkdir — resumed sandbox trusted as-is).
  - `_SandboxLease.get_or_create()` (zero-arg creator pattern preserved): the creator closure in `__main__`/tests reads `lease.resume_sandbox_id` (late-bound attribute set before first call). If the creator raises `SandboxSetupError` with `stage == "connect"`, lease sets `self.last_resume_warning`, clears `self.resume_sandbox_id = None`, and retries the creator once (fresh path).
  - `_SandboxLease.pause_and_close()`: `sandbox.pause(keep_memory=True)`; on exception log warning + `kill()`. `close()` (kill) unchanged for existing callers/tests.
  - Fake sandbox classes in tests record `connect`/`pause`/`kill` calls.

- [ ] **Step 1: Write failing tests**

```python
def _fake_e2b_modules(monkeypatch, connect_error=None):
    import sys, types
    record = {"connect": [], "create": 0, "pause": 0, "kill": 0, "uploads": []}
    class FakeCommands:
        @staticmethod
        def run(_cmd): return None
    class FakeSandbox:
        sandbox_id = "sb-fake"
        commands = FakeCommands
        @staticmethod
        def create(timeout=None):
            record["create"] += 1
            return FakeSandbox()
        @staticmethod
        def connect(sandbox_id, timeout=None):
            record["connect"].append(sandbox_id)
            if connect_error: raise RuntimeError(connect_error)
            return FakeSandbox()
        def pause(self, keep_memory=True): record["pause"] += 1
        def kill(self): record["kill"] += 1
    class FakeBackend:
        def __init__(self, sandbox=None, workdir=None): pass
        def upload_files(self, files): record["uploads"].extend(files); return []
    fake_e2b = types.ModuleType("e2b"); fake_e2b.Sandbox = FakeSandbox
    pkg = types.ModuleType("langchain_e2b"); pkg.E2BSandbox = FakeBackend
    monkeypatch.setitem(sys.modules, "e2b", fake_e2b)
    monkeypatch.setitem(sys.modules, "langchain_e2b", pkg)
    return record


def test_lease_resume_connects_and_skips_uploads(monkeypatch):
    from console.__main__ import _SandboxLease, _default_sandbox_creator
    from console.models import ProjectSelection
    rec = _fake_e2b_modules(monkeypatch)
    lease = _SandboxLease(creator=lambda: _default_sandbox_creator(
        project_selection=ProjectSelection(name="calc"), resume_sandbox_id="sb-old"))
    lease.get_or_create()
    assert rec["connect"] == ["sb-old"] and rec["create"] == 0
    assert rec["uploads"] == []


def test_lease_resume_connect_failure_falls_back_to_fresh(monkeypatch):
    from console.__main__ import _SandboxLease, _default_sandbox_creator
    from console.models import ProjectSelection
    rec = _fake_e2b_modules(monkeypatch, connect_error="gone")
    lease = _SandboxLease(creator=lambda: _default_sandbox_creator(
        project_selection=ProjectSelection(name="calc"),
        resume_sandbox_id=lease.resume_sandbox_id))
    lease.resume_sandbox_id = "sb-old"
    lease.get_or_create()
    assert rec["connect"] == ["sb-old"]
    assert rec["create"] == 1
    assert lease.last_resume_warning


def test_pause_and_close_pauses_not_kills(monkeypatch):
    from console.__main__ import _SandboxLease, _default_sandbox_creator
    rec = _fake_e2b_modules(monkeypatch)
    lease = _SandboxLease(creator=lambda: _default_sandbox_creator())
    lease.get_or_create()
    lease.pause_and_close()
    assert rec["pause"] == 1 and rec["kill"] == 0
```

Adjust the lease-fallback test to the final API shape chosen in Step 3
(e.g. `creator` receiving resume id); keep assertions on record/warning.

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/test_persistence.py -q -k "lease or pause"`
Expected: FAIL (no connect/pause methods)

- [ ] **Step 3: Implement**

In `console/__main__.py`:
- `_default_sandbox_creator(project_selection=None, resume_sandbox_id=None)`:
  fresh path unchanged; if `resume_sandbox_id`: try `sandbox = E2BSandbox.connect(resume_sandbox_id, timeout=3600)` except → `raise SandboxSetupError("connect", str(exc))`; then backend wrap (stage `backend_init`) and **return early** (skip uploads + project mkdir).
- `_SandboxLease.__init__`: add `self.last_resume_warning: str | None = None`.
- `get_or_create()` (zero-arg creator preserved): the creator closure reads
  `lease.resume_sandbox_id` dynamically (set by the caller before first get).
  Wrap the first creator call: on `SandboxSetupError` with
  `stage == "connect"`, set `last_resume_warning`, clear
  `self.resume_sandbox_id = None`, and retry the creator once (fresh path —
  the closure now sees `resume_sandbox_id=None`).
- `pause_and_close()`: if sandbox: try `sandbox.pause(keep_memory=True)` except → log + `kill()`; clear pair like `close()`.
- `main()` finally: sync-back → `lease.pause_and_close()` (was `lease.close()`).

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_persistence.py tests/test_project_selection.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add console/__main__.py tests/test_persistence.py
git commit -m "feat(lease): pause-on-exit + connect-on-resume sandbox lifecycle with fresh fallback"
```

---

### Task 5: App session wiring, /sessions + /new, token display

**Files:**
- Modify: `console/commands.py` (add `sessions`, `new` kinds), `console/app.py` (kwargs + row writes + actions + resume), `console/widgets/status_bar.py` (token readout), `console/widgets/chat_pane.py` (finish-line tokens), `console/render.py` (`fmt_tokens` helper)
- Create: `console/widgets/session_select.py`
- Test: `tests/test_persistence.py` (append pilot tests)

**Interfaces:**
- Consumes: Task 1 `SessionStore`; Task 4 lease attributes via holder.
- Produces:
  - `OperatorConsole(..., session_store=None, session_holder=None, initial_session_title=None)` where holder is a shared dict `{"thread_id": str, "sandbox_id": str | None}` owned by `__main__`.
  - `SessionSelectScreen(rows: list[dict]) -> ModalScreen[str | None]` (palette styling, search input id `session-search`, footer hints), dismisses thread_id or None.
  - `fmt_tokens(n: int) -> str` in `console/render.py` (`999 → "999"`, `12345 → "12.3k"`, `1_200_000 → "1.2M"`).
  - `StatusBar.update_status(..., session_tokens: int = 0)` appends `· <fmt> tok` when > 0.
  - `ChatPane.add_finished_summary(..., run_tokens: int = 0)` appends `· <fmt> tokens` when > 0.

- [ ] **Step 1: Write failing pilot tests**

```python
@pytest.mark.asyncio
async def test_sessions_palette_resumes_selected_thread(tmp_path):
    from console.app import OperatorConsole
    from console.events import AgentFinished, AgentStarted, Message
    from console.runner import ScriptedRunner
    from console.session_store import SessionStore

    store = SessionStore(tmp_path / "s.db")
    store.create_or_update("thread-old", title="build wordfreq",
                           model_alias="deepseek-pro", project_name=None,
                           sandbox_id="sb-old")
    builds = []
    def factory(task):
        builds.append(task)
        return ScriptedRunner([AgentStarted("s", task, "m"), Message("assistant", "hi"), AgentFinished("done")])
    holder = {"thread_id": "thread-new", "sandbox_id": None}
    app = OperatorConsole(factory, env=ENV, session_store=store, session_holder=holder)
    async with app.run_test(size=(110, 35)) as pilot:
        app.query_one("#input").value = "/sessions"
        await pilot.press("enter"); await pilot.pause()
        await pilot.press("enter"); await pilot.pause(); await pilot.pause()
        assert holder["thread_id"] == "thread-old"
        assert holder["sandbox_id"] == "sb-old"
    store.close()


@pytest.mark.asyncio
async def test_new_resets_thread_and_finish_writes_tokens(tmp_path):
    from console.app import OperatorConsole
    from console.events import AgentFinished, AgentStarted
    from console.runner import ScriptedRunner
    from console.session_store import SessionStore

    store = SessionStore(tmp_path / "s.db")
    holder = {"thread_id": "thread-a", "sandbox_id": None}
    def factory(task):
        return ScriptedRunner([AgentStarted("s", task, "m", sandbox_id="sb-9"),
                               AgentFinished("done", input_tokens=120, output_tokens=30)])
    app = OperatorConsole(factory, env=ENV, session_store=store, session_holder=holder)
    async with app.run_test(size=(110, 35)) as pilot:
        app.query_one("#input").value = "hello"
        await pilot.press("enter")
        for _ in range(4): await pilot.pause()
        row = store.get("thread-a")
        assert row["sandbox_id"] == "sb-9"
        assert (row["input_tokens"], row["output_tokens"]) == (120, 30)
        app.query_one("#input").value = "/new"
        await pilot.press("enter"); await pilot.pause()
        assert holder["thread_id"] != "thread-a"
    store.close()
```

(`ENV` imported from `tests/test_chat_streaming.py` as in other test files.)

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/test_persistence.py -q -k "sessions_palette or new_resets"`
Expected: FAIL (unknown kwargs / `/sessions` treated as task)

- [ ] **Step 3: Implement**

`console/render.py`: add `fmt_tokens`.

`console/commands.py`: add `"sessions"` and `"new"` to the no-arg command set.

`console/widgets/status_bar.py`: add `session_tokens` param + suffix.

`console/widgets/chat_pane.py`: `add_finished_summary(..., run_tokens=0)` appends
` · {fmt_tokens(run_tokens)} tokens` when > 0 (after duration, before err part — keep existing parts order: base + dur + err + tokens is fine; choose base+dur+tokens+err).

`console/widgets/session_select.py`: palette screen modeled on
`model_select.py`: `ModalScreen(classes="palette-modal")`, search row
(`Input(placeholder="Search sessions", id="session-search")` + `esc`),
`OptionList` rows two-tone (title bold if latest else white; secondary
`{model_alias} · {project_name or "scratch"} · {reltime(updated_at)} · {fmt_tokens(total)} tok`),
ids = thread_id, footer hints via `_hints_text` pattern (local copy),
`Input.Changed` filters by title/model/project substring, Enter in search
or list selects. Relative time helper `_rel_time(ts)` in the widget module.

`console/app.py`:
- kwargs `session_store=None, session_holder=None, initial_session_title=None`;
  store on self; `self._session_tokens` cache int.
- `_thread_id` property → `self.session_holder["thread_id"]` if holder else `"session"`.
- In `_apply`: `UserMessage` → `store.create_or_update(tid, title=text[:60])` (guarded try/except pass); `AgentStarted` → update sandbox/model/project + `self.sandbox_id`; `AgentFinished` → `store.add_tokens(tid, event.input_tokens, event.output_tokens)` + refresh `self._session_tokens` from row; `AgentError` (non-busy) → `store.touch(tid, last_error=message)`. All store calls wrapped so failures never break `_apply`.
- `AgentFinished` branch: pass `run_tokens=event.input_tokens + event.output_tokens` to summary.
- `_refresh_status` and `_apply` tail pass `session_tokens=self._session_tokens`.
- Actions: `sessions` → push `SessionSelectScreen(store.list_recent(30))` with callback `_on_session_picked(thread_id)`; `new` → `_new_session()`.
- `_on_session_picked`: row = store.get(tid); holder update thread+sandbox; `controller.invalidate_runner()`; `self.sandbox_id = row sandbox`; clear `_diff_shown`; `PlanPane.render_todos([])`; chat progress `Resumed session: {title}`; `_session_tokens` from row; `_refresh_status()`.
- `_new_session`: holder thread = uuid4 hex, sandbox_id stays (same console sandbox/lease), invalidate runner, clear plan/diff-shown, progress `New session`, tokens cache 0.
- `on_mount`/`_setup_main_screen`: if `initial_session_title`: chat progress line + sandbox preset already in holder (status refresh shows it).

All actions guarded when `session_store is None` (notify "Sessions unavailable").

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_persistence.py tests/test_modal_design.py tests/test_home_switch.py tests/test_chat_streaming.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add console/render.py console/commands.py console/app.py console/widgets/status_bar.py console/widgets/chat_pane.py console/widgets/session_select.py tests/test_persistence.py
git commit -m "feat(console): /sessions palette + /new, session row writes from events, token display"
```

---

### Task 6: `__main__` wiring — holder, checkpointer, `--continue`, pause on exit

**Files:**
- Modify: `console/__main__.py` (`_real_runner`, `main`)
- Test: `tests/test_persistence.py` (append wiring tests)

**Interfaces:**
- Consumes: Tasks 1–5 (`SessionStore`, `make_checkpointer`, holder dict, lease resume attributes).
- Produces:
  - `_real_runner(task, alias, lease=None, holder=None, saver=None)` → `RealRunner(..., session_id=holder["thread_id"], checkpointer=saver, subagents=…)`; `lease.get_or_create()` called with resume id from `lease.resume_sandbox_id` attribute (Task 4 closure pattern: main sets `lease.resume_sandbox_id = holder["sandbox_id"]` before first factory call via closure reading holder).
  - `main()`: builds store at `state_dir()/sessions.db`; holder `{"thread_id": uuid4().hex, "sandbox_id": None}`; `--continue` flag → if `store.latest()` exists: holder from row, `start_home=False`, `initial_session_title=row.title`; saver = `store.saver` (may be None → runner default in-memory); pass `session_store/session_holder/initial_session_title` to `OperatorConsole`; finally: sync-back → `lease.pause_and_close()` → `store.close()`.

- [ ] **Step 1: Write failing tests**

```python
def test_real_runner_uses_holder_thread_and_saver(monkeypatch):
    from console.__main__ import _real_runner
    captured = {}
    import console.runner as runner_mod
    orig = runner_mod.RealRunner
    class FakeRunner:
        def __init__(self, model, sandbox, backend, **kw):
            captured.update(kw)
    monkeypatch.setattr(runner_mod, "RealRunner", FakeRunner)
    monkeypatch.setattr(runner_mod, "build_chat_model",
                        lambda spec, env: object())
    holder = {"thread_id": "thread-xyz", "sandbox_id": None}
    class FakeLease:
        resume_sandbox_id = None
        last_resume_warning = None
        def get_or_create(self, *a, **k): return object(), object()
    # build_chat_model needs a resolvable alias in env:
    import os
    monkeypatch.setenv("NEBIUS_API_KEY", "k")
    monkeypatch.setenv("NEBIUS_MODEL", "m")
    monkeypatch.setenv("NEBIUS_BASE_URL", "https://x/v1")
    _real_runner("t", "deepseek-pro", lease=FakeLease(), holder=holder, saver="SAVER")
    assert captured["session_id"] == "thread-xyz"
    assert captured["checkpointer"] == "SAVER"
```

- [ ] **Step 2: Run test to verify failure**

Run: `uv run pytest tests/test_persistence.py -q -k real_runner_uses`
Expected: FAIL (unexpected kwargs / session_id mismatch)

- [ ] **Step 3: Implement**

`_real_runner(task, alias, lease=None, holder=None, saver=None)`:
- `sandbox, backend = lease.get_or_create()` (lease resume handled inside via `lease.resume_sandbox_id`, set from holder by caller closure in `main` factory — concretely: in `main`, define `factory(task)` that first syncs `lease.resume_sandbox_id = holder.get("sandbox_id")` when pair not yet created, then calls `_real_runner(...)` with holder+saver).
- `RealRunner(model, sandbox, backend, memory=…, skills=…, tools=…, subagents=…, session_id=(holder or {}).get("thread_id") or "session", checkpointer=saver)`.

`main()`:
- `parser.add_argument("--continue", action="store_true", dest="continue_last")` (note: dest required since `continue` is a keyword).
- Store/holder setup before lease; `--continue` resolution after store creation.
- Pass new kwargs to `OperatorConsole`; demo mode passes `session_store=None`.
- Finally: sync-back (existing) → `lease.pause_and_close()` → `store.close()` (guarded).

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_persistence.py tests/test_project_selection.py tests/test_home_switch.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add console/__main__.py tests/test_persistence.py
git commit -m "feat(main): wire session holder/checkpointer, --continue resume, pause-on-exit"
```

---

### Task 7: Full verification + live resume check

**Files:**
- Test: whole suite (no new files unless failures demand fixes in earlier tasks' files)

- [ ] **Step 1: Full suite**

Run: `uv run pytest -q`
Expected: PASS (console suite scoped to `tests/` via existing `testpaths`)

- [ ] **Step 2: Demo smoke**

Run: `uv run python -m console --demo` (interactive — verify it launches, task completes, quit exits cleanly; demo mode skips store/pause paths by design)

- [ ] **Step 3: Live resume verification (operator-run)**

1. Launch `uv run python -m console`, run a small sandbox task (e.g. create a file under the project), let it finish (sync-back line appears).
2. Quit — sandbox should pause, not die.
3. Relaunch with `--continue` (or `/sessions` → pick the session): conversation/context and sandbox files should be present; submit a follow-up referencing earlier work.
4. If transcript history does not rebuild on resume, record the gap — that emergent behavior is called out in the spec's Risks.

- [ ] **Step 4: Commit (only if Step 1-3 required fixes)**

```bash
git add <fixed files>
git commit -m "fix(persistence): <what was fixed>"
```
