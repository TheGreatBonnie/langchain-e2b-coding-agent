# Design: Textual Multi-Pane Operator Console

**Date:** 2026-12-10
**Status:** Draft for review
**Author:** OpenCode session (brainstorming, architectural path)
**Target:** Replace the headless Rich `agent_display.py` streaming view with an interactive Textual TUI for the existing E2B coding agent.

---

## 1. Goal & non-goals

### Goal

Build a **multi-pane operator console** in the host process that runs the existing Deep Agents + E2B coding agent and gives the operator:

- Live visibility into chat/answers, tool calls, the agent's todo plan, and file diffs.
- **Full operator control:** start a task, cancel a run, steer via a new instruction, and **approve or deny risky tool calls before they execute**.
- A guided first-run experience with a visible environment preflight and an explicit sandbox Connect step.
- A zero-cost **demo/replay mode** to exercise the UI and tests without E2B spend.

### Non-goals (v1)

- Session persistence, transcript history across restarts, or a multi-session/concurrent-agent manager. (Deferred: Spec 2.)
- Rollback/undo of sandbox mutations. Deny blocks a pending action but does not revert prior approved effects.
- Cost/telemetry dashboards beyond a status bar summary.
- Running the TUI inside the sandbox.
- Rewriting the agent's model, prompt, skills, or tool set.

---

## 2. Decisions (from brainstorming)

| # | Decision | Choice |
|---|----------|--------|
| D1 | Interactivity | Full operator control (start, cancel, steer, approve/deny) |
| D2 | Process location | Host process; talks to the remote E2B sandbox (unchanged trust boundary) |
| D3 | v1 pane set | Chat, Tool Log, Plan, Diff, Status — diff view **included** in v1 |
| D4 | Approval policy | Gate only risky tools: `execute`, `write_file`, `edit_file` |
| D5 | Steering | Cancel current run, restart with a rebuilt brief (no true mid-run message injection) |
| D6 | Diff source | Live diffs computed in the backend proxy from file tool calls (no git) |
| D7 | Welcome | Inline welcome card in ChatPane + one-time first-run modal |
| D8 | Preflight | Visible checks + explicit Connect (no auto-connect at launch) |
| D9 | Demo | `--demo` / `/demo` scripted runner, also used as a test fixture |

---

## 3. Architecture

Three layers, each independently testable. The UI never imports LangChain or E2B; the agent layer never imports Textual.

```
┌─────────────────────────── Textual App (asyncio loop) ───────────────────────────┐
│  OperatorConsole(App)                                                             │
│   ├─ StatusBar     (Static)             state · model · sandbox · task/plan ratio │
│   ├─ ChatPane      (RichLog)            welcome card, messages, plans, answers    │
│   ├─ ToolLogPane   (DataTable)          live tool calls + status + exit codes     │
│   ├─ PlanPane      (Tree/List)          write_todos state, active step            │
│   ├─ DiffPane      (RichLog)            unified diffs from file tools (read-only) │
│   ├─ InputPane     (Input)              launch task / steer / slash commands      │
│   └─ ApprovalScreen(ModalScreen)        approve/deny a gated tool call            │
│                                                                                   │
│  AgentController  ── owns worker lifecycle, state machine, approval futures       │
└───────────────┬───────────────────────────────────────────────────────────────────┘
                │ in-process, async
┌───────────────▼────────────── Host bridge (no UI dependency) ─────────────────────┐
│  SessionRunner (protocol)  →  RealRunner | ScriptedRunner                         │
│   • RealRunner builds create_deep_agent(...) and normalizes astream to AgentEvents│
│   • resumes via Command(resume=...), cancels via worker/task cancellation          │
└───────────────┬───────────────────────────────────────────────────────────────────┘
                │ Deep Agents graph (LangGraph)          E2B backend proxy
┌───────────────▼───────────────────┐   ┌───────────────────────────────────────────┐
│ HumanInTheLoopMiddleware           │   │ DiffTrackingBackend (wraps langchain-e2b)  │
│  interrupt_on execute/write/edit   │   │  aread → cache; awrite/aedit → emit diff   │
└────────────────────────────────────┘   └───────────────────────────────────────────┘
                     │
              E2B cloud sandbox (existing lifecycle: create → seed → kill)
```

### Key boundaries

- **UI ⇄ AgentController:** typed `AgentEvent`s in, explicit intents out (`start`, `steer`, `cancel`, `approve`, `deny`).
- **Approval = LangChain interrupt, not a UI block.** `create_deep_agent(interrupt_on={"execute": True, "write_file": True, "edit_file": True})` wires `HumanInTheLoopMiddleware`. The graph pauses *before* the tool runs; the console turns the interrupt into an `ApprovalScreen`; Approve/Deny resumes the same run via `Command(resume=...)`.
- **Diff = backend proxy.** `DiffTrackingBackend` wraps the E2B async backend, keeping a per-file content cache and emitting unified diffs on writes/edits.
- **Trust boundary unchanged:** LLM client, API keys, and the host `web_search` tool remain on the host; only file/shell operations cross into the sandbox.

---

## 4. Components

### 4.1 `OperatorConsole(App)` — `console/app.py`

- Owns the widget tree and CSS (`console.tcss`).
- BINDINGS: `ctrl+enter` Run, `ctrl+g` Connect sandbox, `ctrl+c` Cancel run, `f1` Help/tour, `ctrl+q` Quit.
- Composition (grid layout):
  `Header → StatusBar`, `#main → Horizontal(ChatPane, Vertical(ToolLogPane, TabbedContent(PlanPane, DiffPane)))`, `InputPane → Footer`.
- Starts in state `idle` with `connected=False`; posts `WelcomeCard` into ChatPane until a transcript exists.

### 4.2 Panes (`console/widgets/`) — presentation only

Each pane renders from `AgentEvent`s and holds no business logic.

- **StatusBar** — state dot + label, model name, sandbox id/age, plan `done/total`, last exit code.
- **ChatPane** — `RichLog`: welcome card, agent messages (Markdown), plan snapshots, final answers. Reuses the `TOOL_ICONS`/`TODO_STATUS_*` maps.
- **ToolLogPane** — `DataTable` rows keyed by tool-call id: icon · tool · short args · status (running/ok/failed/denied) · duration · exit.
- **PlanPane** — `Tree` rebuilt from `PlanUpdated`; active step highlighted.
- **DiffPane** — `RichLog` of syntax-highlighted unified diffs with path header and +/− counts. Read-only.
- **InputPane** — `Input` with history; parses `/cancel`, `/steer <text>`, `/diff <path>`, `/help`, `/connect`, `/demo`, `/quit`; free text = task when idle, steer when running (inline confirm).
- **ApprovalScreen** — `ModalScreen[ApprovalDecision]`: tool name, verbatim command/args, risk flags, inline diff preview for writes, buttons Approve / Deny (+ reason).

### 4.3 `AgentController` — `console/controller.py`

Holds: `original_task`, `operator_instructions[]`, `event_history[]` (ring buffer), `todos`, `pending_approval`, `current_worker`, `sandbox`, `connected`. Exactly one active worker; `start` while non-idle is refused with a toast.

### 4.4 `SessionRunner` protocol + `RealRunner` / `ScriptedRunner` — `console/runner.py`

- `async def stream(self) -> AsyncIterator[AgentEvent]`
- `async def resume(self, decision: ApprovalDecision) -> None`
- `async def cancel(self) -> None`
- `RealRunner` builds the agent, consumes `astream(..., stream_mode="values")`, normalizes messages/tool calls/interrupts to events.
- `ScriptedRunner` replays a canned event list (used by demo mode and tests).

### 4.5 `DiffTrackingBackend` — `console/diff_backend.py`

Wraps the E2B backend (std + async methods). `aread` caches content; `awrite`/`aedit` compute `difflib.unified_diff(cached, new)` and emit `DiffProduced`, then update cache. Unknown file diffs against empty. Diff errors are non-fatal.

---

## 5. Event model

Immutable dataclasses emitted by runners, consumed by the controller and panes:

| Event | Payload |
|-------|---------|
| `AgentStarted` | session_id, task, model, sandbox_id |
| `MessageChunk` / `Message` | role, rendered text |
| `PlanUpdated` | `todos: list[{content, status}]` |
| `ToolCallStarted` | id, name, redacted args preview |
| `ToolCallResult` | id, ok, exit_code, output tail |
| `DiffProduced` | path, unified_diff, added/removed counts |
| `ApprovalRequested` | interrupt_id, tool, args, risk notes |
| `AgentFinished` / `AgentError` | state, final text, duration |

Events cross into Textual as custom `Message` subclasses posted with `post_message()` from the async worker; rendering happens on the UI loop.

---

## 6. State machine & flows

```
idle ──start──► running ──interrupt──► awaiting_approval ──approve──► running
  ▲                 │                        │ deny ──────────► running (LLM adapts)
  │                 ├──cancel──► cancelling ─┘
  └──finished/error─┘
```

### 6.1 Approval round-trip

1. Graph hits a gated tool → `HumanInTheLoopMiddleware` interrupt with pending action(s).
2. Runner emits `ApprovalRequested`; state → `awaiting_approval`.
3. UI pushes `ApprovalScreen` via `push_screen_wait` (worker parks, UI stays live).
4. Operator decides; controller resumes the **same run** with `Command(resume=...)`:
   - **Approve** → tool runs in sandbox; stream continues.
   - **Deny (+reason)** → resume with rejection; LLM gets a `ToolMessage` and adapts; state → `running`.
5. Multi-action interrupts render as a scrollable list.

### 6.2 Cancel / steer

- **Cancel:** state `cancelling`; cancel the worker's scope; wait for clean unwind; sandbox and diff cache persist.
- **Steer:** cancel, then restart with a rebuilt brief (original task + accumulated operator instructions + a compact progress summary from `event_history` + the new instruction).
  Sandbox files persist, so the agent resumes against its real working tree; diff history is continuous.
- A cancel/steer during an open approval aborts the pending run (deny + cancel) and closes the modal.

### 6.3 Welcome, preflight, demo

- **Welcome card** (ChatPane, idle with no transcript): identity/version, one-line purpose, preflight block, 3 example tasks, key hints. Hidden once a transcript exists.
- **Preflight block:** shows ✓/✗ for `REQUESTY_API_KEY`, `REQUESTY_BASE_URL`, `E2B_API_KEY`, and model/sandbox status with remediation text. Missing keys block Run with a toast, not a traceback.
- **Connect:** explicit `ctrl+g` / `/connect`; status bar spinner → sandbox id + age; re-runnable after kill. Submitting while disconnected offers "connect & run".
- **First-run modal** (once): 3-step primer (Connect → Task → Approve risky tools), danger-gate explanation, key map. Suppressed via config flag; `f1` reopens the tour.
- **Demo/replay:** `--demo` / `/demo` selects `ScriptedRunner` (plan update, reads, a fake `write_file` approval, fake `execute`, a diff, final answer) — zero E2B cost.

---

## 7. Textual implementation mechanics

- **Async worker** per run: `@work(exclusive=True)`; new `start` cancels prior. Worker posts `AgentEventMessage`s; `@on(AgentEventMessage)` applies state and fans out to panes.
- **Approvals** via `await self.app.push_screen_wait(ApprovalScreen(req))` — suspends the worker coroutine, keeps the event loop painting; modal captures focus.
- **Shared render helpers** (`console/render.py`) hold icon/status maps so the TUI and the legacy Rich view stay consistent; `agent_display.py` may later become a headless adapter.
- **Theming** via `theme.tcss` (dark/light CSS vars). Color is never the only signal: every state has a text label; `--no-color` degrades to plain text.

---

## 8. Testing strategy

All layers testable without a terminal except the last; the first three require no E2B and no network.

1. **`DiffTrackingBackend`** — fake in-memory backend; assert diffs for create, overwrite, edit, nonexistent, and error paths.
2. **`SessionRunner` / `AgentController`** — drive a scripted/fake model event stream; assert transitions `running→awaiting_approval→running`, deny path, cancel, steer-restart brief contents, and illegal-transition refusal.
3. **`ScriptedRunner`** — deterministic event replay used by both demo mode and tests.
4. **App** — `App.run_test()` + `Pilot`: press `ctrl+enter`, assert `ToolLogPane` rows, open/approve a gate, verify diff tab content; `export_screenshot()` snapshots with `mode="r"` for determinism.
5. **Welcome/onboarding** — first-run modal appears exactly once (config flag); preflight ✓/✗ for present/missing keys; Run blocked when keys missing; welcome card hidden when a transcript exists.

---

## 9. File layout (proposed)

```
console/
  app.py            OperatorConsole(App), bindings, layout
  controller.py     AgentController state machine
  runner.py         SessionRunner protocol, RealRunner, ScriptedRunner, events
  diff_backend.py   DiffTrackingBackend
  render.py         shared icon/status maps + formatters
  widgets/
    status_bar.py  chat_pane.py  tool_log.py  plan.py  diff_pane.py
    input_pane.py  approval.py   welcome.py
  console.tcss
  theme.tcss
tests/
  test_diff_backend.py  test_controller.py  test_runner_scripted.py
  test_app_smoke.py     test_welcome.py
```

Entry point: `uv run python -m console [--demo] "<task>"` (or a `textual run` dev mode). The existing `coding_agent.py` remains the headless path and is **not modified** by this spec; where it already shares code (sandbox lifecycle helpers), the console reuses those helpers directly. Only the shared icon/status formatting is extracted into `console/render.py`.

---

## 10. Risks & open questions

- **Interrupt payload shape:** the exact structure of `HumanInTheLoopMiddleware` interrupt reviews must be confirmed against deepagents 0.6.12 during implementation; a thin adapter normalizes it to `ApprovalRequested`.
- **Resume semantics for deny:** verify the rejection message format the model reliably understands; keep the reason optional.
- **Approval latency:** an approval can outlive the sandbox's 1-hour timeout; status bar must surface sandbox expiry and offer reconnect.
- **Diff volume:** large writes could flood DiffPane; cap preview lines per diff and offer expand.
- **Controller restart summary:** heuristic compaction of `event_history` must be bounded in size and deterministic for tests.

---

## 11. Decomposition

- **Spec 1 (this document):** console shell + agent bridge (events/state) + approval gating + live diffs + welcome/preflight/demo.
- **Spec 2 (deferred):** session persistence/transcripts, multi-session manager, cost/telemetry panel, rollback/undo.

---

*Awaiting user review before invoking writing-plans for the implementation plan.*
