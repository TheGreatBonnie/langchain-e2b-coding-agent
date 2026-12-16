# Persistence & Observability — Design

Date: 2026-12-17
Status: Approved design (brainstorming session), pending spec review

## Context

The console coding agent currently keeps all state in memory: LangGraph uses
`InMemorySaver`, the E2B sandbox is killed on console exit, and the lease
discards both conversation and sandbox filesystem. Restarting the
console loses the session entirely. There is also no usage accounting: token
counts from the model are discarded.

This bundle (Bundle C from the enhancement analysis) adds durable sessions
with full resume — conversation state *and* the same sandbox — plus token
observability. It was chosen over reliability-hard-gate, spine-unification,
and integrations bundles in a grilling session; the decisions below are the
locked outcomes of that session.

## Goals

- Resume a previous session exactly: same LangGraph thread state, same
  sandbox (pause/connect), same model/project context.
- Session metadata and token totals persisted in SQLite alongside checkpoints.
- `/sessions` palette to pick a past session; `/new` to start a fresh thread
  in the same console; `--continue` CLI flag to resume the latest session.
- Token observability (input/output/total per run and per session) in the
  status bar and finish line.
- Storage failures degrade to today's ephemeral behavior — persistence must
  never block or break a run.

## Non-goals

- Hard verification gate before finish (Bundle A, deferred).
- Spine unification of `coding_agent.py` (Bundle B, deferred).
- MCP/git/LSP integrations (Bundle D, deferred).
- Deleting sessions or cleaning up paused sandboxes from the UI (follow-up).
- Currency/cost conversion of token counts (prices go stale; tokens only).
- Re-uploading host files into a resumed sandbox (the paused sandbox is
  trusted as-is; host edits made while paused are not picked up).

## Locked decisions (from grilling)

1. **Persistence scope: full resume** — durable checkpointer + same sandbox
   resumed by ID + session metadata. (OpenCode's architecture confirms the
   shape: SQLite via Drizzle in `packages/core/src/database/`; it migrated
   from per-session JSON files to SQLite.)
2. **Storage: official `langgraph-checkpoint-sqlite`** (`SqliteSaver`),
   mirroring OpenCode's SQLite choice. One shared saver instance for the
   database; threads separated by `thread_id` config.
3. **Sandbox lifecycle: pause on exit** — sync-back, then
   `sandbox.pause(keep_memory=True)` instead of kill; sandbox_id persisted;
   resume via `Sandbox.connect(id, timeout=3600)`.
4. **Resume UX: `/sessions` palette only** — home screen unchanged (new
   session by default on launch); `/new` resets thread; `--continue`
   resumes latest directly.
5. **Observability: tokens only** — no price table, no currency.

## Architecture

### Storage (`console/session_store.py`, new)

- Location: `$CODING_AGENT_HOME/sessions.db`, default
  `~/.config/coding-agent/` (the directory already used for the first-run
  sentinel). `state_dir()` resolves env override → default.
- Tables: LangGraph's own checkpoint tables (created by `SqliteSaver.setup()`)
  plus `sessions`:
  `thread_id TEXT PK, title TEXT, model_alias TEXT, project_name TEXT,
  sandbox_id TEXT, created_at REAL, updated_at REAL,
  input_tokens INTEGER, output_tokens INTEGER, last_error TEXT`.
- `SessionStore` API: `create_or_update(thread_id, **fields)`,
  `get(thread_id)`, `list_recent(limit)`, `latest()`,
  `add_tokens(thread_id, in, out)`, `touch(thread_id)`.
- `make_checkpointer(db_path)` returns a `SqliteSaver`; any exception during
  open/setup logs a warning and returns `None` (callers fall back to
  `InMemorySaver`).

Sync `SqliteSaver` (not async) is used because runner construction happens in
the controller's `asyncio.to_thread` factory; checkpoint writes from the
async graph loop are small local sqlite operations.

### Session identity and wiring

- A mutable holder (in `console/__main__.py`, shared by closure) carries the
  current `thread_id` (UUID hex per new session), `sandbox_id`, and store.
- Thread IDs replace today's constant `"session"`: `RealRunner(session_id=…)`
  already plumbs `thread_id` into the graph config — now it receives the
  real session id, and `create_deep_agent(checkpointer=…)` receives the
  injected saver (constructor parameter, default `InMemorySaver`).
- The session row is created lazily on the first `UserMessage`
  (title = first task, truncated), and updated on `AgentStarted`
  (sandbox_id, model, project) and on finish/error (timestamps, tokens).
- Model switch still invalidates the cached runner, but the rebuild reuses
  the same thread_id + checkpointer, so conversation survives `/model`.
- `steer` reuses the runner via `continue_with(brief)` after cancel
  (`_begin_turn` already resets the cancelled flag) instead of building a
  fresh runner and discarding checkpoint state.

### Sandbox lifecycle (`_SandboxLease` in `console/__main__.py`)

- Fresh path unchanged: create → backend → uploads (stage-tagged errors).
- Resume path: `get_or_create(resume_sandbox_id=…)` tries
  `Sandbox.connect(id, timeout=3600)`; on success skips uploads (sandbox
  trusted as-is) and wraps in a fresh backend; on failure logs a warning,
  records it on the lease (`last_resume_warning`), and falls through to the
  fresh-create path (uploads included). The app surfaces the recorded
  warning as a progress line on the next turn.
- `close()` becomes `pause_and_close()`: sync-back first (existing finally
  path), then `sandbox.pause(keep_memory=True)`; pause failure logs a
  warning and falls back to `kill()` so paused sandboxes don't leak billing.

### Resume flow

1. `/sessions` (or `--continue` at launch) picks a session row.
2. Holder thread_id := row.thread_id; lease resume id := row.sandbox_id;
   controller runner invalidated (rebuilt against same thread/checkpointer
   on next turn); sandbox_id shown in status bar immediately.
3. Next user message goes through the existing `continue_with` path on the
   resumed graph. The first checkpoint snapshot re-emits thread history
   through the existing normalization (fresh `_seen` on the new runner
   instance), rebuilding the transcript in chat. This emergent behavior
   must be covered by a test with two runner instances sharing one saver
   (fake graphs) and verified live.

### Observability

- Runner accumulates `usage_metadata` from *complete* AI messages only
  (updates/values paths — never streaming chunks, to avoid double counting),
  including subgraph (subagent) messages. Counters reset per turn in
  `_begin_turn`.
- `AgentFinished` gains `input_tokens`/`output_tokens`; controller adds them
  to the session row on finish.
- Status bar shows cumulative session tokens compactly (`12.3k tok`) when
  > 0; finish summary appends per-run tokens (`· 1.2k tokens`) when > 0.
  Missing usage data (provider omits it) shows nothing.

### UI

- `console/commands.py`: add `sessions` and `new` command kinds.
- `console/widgets/session_select.py` (new): palette modal reusing the modal
  design system — search header (`Search sessions` + `esc`), two-tone rows
  (title primary; `model · project · updated <relativetime> · <tokens> tok`
  secondary), section-less flat list in `updated_at` desc order, footer
  hints (`resume enter · close esc`). Selecting dismisses with thread_id.
- `/new`: fresh thread_id, invalidate runner, clear plan pane + diff-shown
  set; sandbox and project lock unchanged (same console session).
- `--continue`: launches straight into the latest session's main screen
  with a `Resumed session: <title>` progress line; falls back to normal
  home launch when no session exists.

## Error handling

| Failure | Behavior |
|---|---|
| DB open/setup fails | Warn once, ephemeral `InMemorySaver`, no session rows; runs unaffected |
| `pause()` fails on exit | Log warning, fall back to `kill()` |
| `connect()` fails on resume | Lease falls back to fresh sandbox + uploads (conversation still restored from checkpoint); recorded warning shown as a progress line `⚠ Could not resume sandbox <id>: … — starting a fresh sandbox` |
| Usage metadata absent | Token fields stay 0; UI shows nothing |
| Session row missing on resume (deleted DB) | Palette simply won't list it; `--continue` falls back to home |

## Testing

- Saver round-trip + thread isolation against a tmp-dir DB.
- `SessionStore` CRUD: create/update, `add_tokens` accumulation, `latest()`
  ordering, missing-row behavior.
- Lease pause/connect/resume with fake E2B modules (pattern from
  `test_project_selection.py`): resume skips uploads; connect failure raises
  staged `SandboxSetupError`.
- Runner token accumulation from fake-graph messages carrying
  `usage_metadata` (incl. a subgraph-namespaced message), chunk-only usage
  not double-counted.
- Controller: token totals land on the session row; steer reuses runner
  (`continue_with` called with brief, factory not re-invoked).
- Pilot/`app` tests: `/sessions` palette rows + selection wires thread_id
  into the factory; `/new` resets thread; `--continue` picks latest;
  status-bar token formatting; finish-line token suffix.
- Degraded mode: store raising on open → ephemeral fallback still runs.

## Files touched

- `pyproject.toml` — add `langgraph-checkpoint-sqlite`.
- `console/session_store.py` (new), `console/widgets/session_select.py` (new)
- `console/runner.py` — checkpointer injection, token counters, finish fields
- `console/events.py` — `AgentFinished` token fields
- `console/controller.py` — token aggregation to store, steer reuse
- `console/app.py` — session wiring, `/sessions` + `/new`, status tokens
- `console/commands.py` — new command kinds
- `console/__main__.py` — lease pause/connect, `--continue`, holder + factory
- `console/widgets/status_bar.py`, `console/widgets/chat_pane.py` — token display
- `tests/test_session_store.py`, `tests/test_persistence.py` (new)

## Risks / open questions

- Sync `SqliteSaver` writes from the async graph loop: brief blocking local
  IO per step; acceptable, revisit if profiling shows stalls.
- Paused-sandbox accumulation: no cleanup UI in v1; snapshots persist in E2B
  until manually deleted or expired by E2B retention. Documented limitation.
- Host edits made while a session is paused are not re-uploaded on resume.
- History rebuild on resume relies on snapshot re-emission through a fresh
  runner; covered by test but should be live-verified after implementation.
