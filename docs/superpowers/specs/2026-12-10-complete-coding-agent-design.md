# Complete Coding Agent — Enhancement Design (Post-Console)

**Date:** 2026-12-10
**Status:** Approved design (roadmap-level; each phase gets its own spec → plan → build cycle)
**Posture:** Personal power tool.
**Supersedes:** `2026-12-10-coding-agent-enhancement-roadmap.md` (pre-console). The console
plan has since landed (14 tasks, merged to `master` @ `64213df`), which delivered the
`AgentEvent`/`SessionRunner` spine, HITL approvals, Nebius catalog, sandbox lease
(create-once), and preflight — this design builds the remaining completeness on top of it.

## 1. Hard constraints (user-decided)

- **E2B only.** No local-exec sandbox option. The host↔sandbox trust boundary
  (keys + host tools stay on host; only file/exec crosses) is preserved.
- **Current providers only.** The Nebius OpenAI-compatible catalog (5 aliases) is the
  model registry for both skins. No new providers in this design.
- **Headless CLI surface preserved:** `uv run python coding_agent.py "task"` keeps working
  (internals may be rewritten — see G1).

## 2. Current state (verified against the merged tree)

| Surface | State |
|---|---|
| Headless `coding_agent.py` (361 lines) | Deep Agents over E2B, Rich display, DuckDuckGo `web_search`, 1 subagent (`researcher`), skills `planning`/`code-review`. Module-level model construction (OpenRouter free model + Requesty `llm` in the dirty working copy). **No checkpointer**, fixed `thread_id`, ungated tool execution, download-everything sync with no traversal guard. |
| TUI `console/` (~1,400 lines, 143 tests) | Event spine, controller (start/approve/cancel/steer), `RealRunner` with nested+parallel HITL approvals, live diffs, Nebius `/model`, create-once sandbox lease, blocking preflight, demo mode. A **second parallel runtime**: duplicates `coding_agent`'s upload/sync logic (`console/sandbox.py`) and ignores its model wiring beyond a guarded import. |
| Config | Env read ad-hoc in three places (`coding_agent.py` module level, `console/__main__`, `console/models.py` mappings). No typed settings, no config file. |
| Packaging | `pyproject.toml` has no `[project.scripts]`; description is placeholder text; `textual-dev` is a runtime dependency. |

## 3. Design principles

1. **One spine, two skins.** A single runtime — `Settings → SandboxLease → RealRunner →
   AgentEvent stream` — consumed by a Rich headless skin and the Textual skin.
   `coding_agent.py` becomes a shim; its CLI surface is preserved, its globals
   (module-level `llm`/`model` construction, `sandbox`/`backend` globals, duplicated
   `_upload_*`/`_download_*`) are deleted into shared modules.
2. **Journal-first.** Every run appends `AgentEvent`s to a per-run JSONL journal.
   Resume, replay, restart-briefs, and any future cost accounting read that one stream.
3. **Selective sync-back.** Sandbox changes land on the host only for files the operator
   includes, and only if the host file hasn't changed since run start (hash check).
4. **Policy-driven tools.** Tools carry `safe`/`gated` tags from a registry; the tag set
   drives `interrupt_on` — no hardcoded gated-tool list, no ungated headless path.

## 4. Grilled decisions (user-approved 2026-12-10)

- **G1 — Headless rewrite:** `coding_agent.py` becomes a shim over the shared runtime.
  `uv run python coding_agent.py "task"` still works; internals are not preserved.
- **G2 — Sync-back mode:** selective copy-back (per-file include/exclude with host-hash
  conflict refusal), **not** patch-apply hunks, **not** download-everything.
- **G3 — MCP trust:** stdio MCP servers run operator-trusted code on the host, puncturing
  the E2B boundary. Accepted **only** as explicit `agent.yaml` opt-in entries; MCP tools
  default to `gated` unless the server declares them read-only.
- **G4 — Embeddings deferred.** v1 context = AST/grep RepoMap. Embeddings are revisited
  only if the map proves insufficient on real projects (current projects are tiny).

## 5. Phases

Effort: **S** < 0.5 day, **M** 1–3 days, **L** > 3 days. Each phase is a separate
spec → plan → implementation cycle, in this order.

### P0 — Guardrails

| Item | Sketch | Acceptance | Effort |
|---|---|---|---|
| Sync guard | One shared sync module: reject remote paths escaping `projects/` (resolve + prefix check, reject symlinks), filter caches/dot-dirs on download | `../../x` refused; `.pytest_cache` not pulled back | S |
| Typed settings | `pydantic-settings` `Settings`: secrets from env, non-secrets from `agent.yaml` (default model alias, checkpoint/journal dirs, MCP servers, tool policy); `.env.example` generated from the schema | Missing key fails fast with one clear message; same settings object in both skins | S |
| Subagent tool bug | Unknown tool in `subagents.yaml` raises at load (today silently dropped, `coding_agent.py:243-245`) | Startup error names the unknown tool | S |
| Skill path fix | `code-review` skill helper path corrected to the uploaded location | Lint helper runs inside the sandbox | S |
| Dep hygiene | `textual-dev` → dev dependency group | `uv sync` prod install excludes it | S |

### P1 — Spine consolidation

| Item | Sketch | Acceptance | Effort |
|---|---|---|---|
| Shared runtime | `console/` agent layer generalized: `Settings`, `SandboxLease` (create-once → reconnect-by-id → expiry snapshot → recreate+restore → kill-on-exit), shared sync; `RealRunner` consumes all three | Both skins drive the same `SessionRunner`; lease survives steer without re-upload | M |
| Headless shim | `coding_agent.py` parses argv, builds runtime from `Settings`, pumps events to the existing Rich `AgentDisplay` (adapted to `AgentEvent`) | `uv run python coding_agent.py "task"` works; scripted task produces the same journal as TUI demo | M |
| Dedupe | Delete `coding_agent._upload_*`/`console/sandbox.py` copies in favor of shared sync | One sync implementation in the tree | S |

### P2 — Reliability & resume

| Item | Sketch | Acceptance | Effort |
|---|---|---|---|
| Persistent checkpointer | `AsyncSqliteSaver` keyed by `run_id`; run registry (task, sandbox_id, model, status, journal path) | Kill mid-run, restart, `--resume <run_id>` continues in either skin | M |
| Run journal | Append-only JSONL of `AgentEvent`s per run under the runs dir; replay reconstructs summary/brief | Journal replay reproduces final state of a scripted run | M |
| Retry policy | `tenacity` wrappers; transient (429/5xx/network/sandbox) vs terminal (auth/validation); exponential + jitter + cap | Injected 429s recover without restart | S–M |
| Sandbox lease hardening | `ensure_alive()`, reconnect-by-id, pre-expiry snapshot of `projects/` to host, recreate+restore on resume | Expired sandbox → resume restores working tree | M |
| Error taxonomy | `AgentError.kind ∈ {transient, terminal, user, config}` with actionable messages; no bare `except` on run paths | Missing key vs bad model vs sandbox timeout show distinct guidance | S |
| Graceful cancel parity | Headless Ctrl-C: cooperative cancel → journal flush → selective sync-back offer (same as TUI) | Cancelled headless run is resumable | S |

### P3 — Tools, context & MCP

| Item | Sketch | Acceptance | Effort |
|---|---|---|---|
| `ToolProvider` protocol | `load(settings) -> list[BaseTool]` with per-tool `safe/gated` policy tags; `LocalTools` (web_search migrated in) + `McpTools` (`langchain-mcp-adapters`, stdio + http) | Add an MCP server in `agent.yaml`; its tools appear, gated by default | M |
| Policy-driven gating | `interrupt_on` derived from tags in both skins (headless gains approvals too, non-interactive deny-by-default config) | A new write-capable MCP tool prompts without code change | S |
| RepoMap | Budgeted tree + symbol digest of the target project (AST/grep), refreshed per run, injected as context; no embeddings (G4) | Map fits token budget on the largest current project; agent cites real symbols | M |
| Subagent registry | YAML validated against providers at startup; per-subagent model alias from the Nebius catalog | Bad tool name fails loudly; researcher runs on a cheap alias | S |
| Memory file | Host-side per-project `.agent/memory.md` (learnings appended by agent, loaded as memory) | Second run on same project uses prior learnings | S |

### P4 — Git, safety & review UX

| Item | Sketch | Acceptance | Effort |
|---|---|---|---|
| Selective sync-back | Changed-files list (from diff cache + hash snapshot); TUI toggles include/exclude; host-hash conflict refusal; secret scan on included files before copy | Operator excludes a file → host copy untouched; host-edited file → refusal with message | M |
| Rollback | Pre-run host snapshot (content-addressed under runs dir); one-command restore | Rollback returns `projects/` to pre-run state | S–M |
| Approval `edit` decisions | Modal can edit gated tool args (HITL `edit` decision type) before approving | Edited command is what executes | M |
| Host-side git | After apply: optional branch creation + commit on host (identity ensured), never inside sandbox | Applied run ends as a clean host commit on a named branch | S |

### P5 — Packaging

| Item | Sketch | Acceptance | Effort |
|---|---|---|---|
| Installable CLI | `[project.scripts] coding-agent` → shared entry (`--headless` flag selects skin) | `uvx coding-agent` / `uv tool install` runs | S |
| Config examples + docs | `agent.yaml.example`, README architecture section, headless→shim migration note | Fresh clone reaches demo run from README alone | S |

## 6. Dependency graph

```
P0 guardrails ──► Settings ──┬──► Spine (P1) ──► Checkpointer/Journal (P2) ──► Resume
                             │                    Sandbox lease ──────────────► Resume across expiry
                             └──► Sync guard ────► Selective sync-back (P4) ──► Rollback/Git
Settings ──► ToolProvider(Local/MCP) + policy ──► RepoMap/Memory (P3) ──► both skins
Journal ──► (future) cost accounting / eval replay   [deferred, hooks only]
```

## 7. Deferred (explicitly out of scope)

- **Evals & cost dashboards** — not in the chosen clusters. The journal leaves hooks;
  a golden-task bench (e.g. scoring the 5 Nebius aliases) is a later spec.
- **Embeddings / vector search** — G4; revisit on evidence.
- **Local execution, new model providers, multi-session UI, production auth/quotas** —
  excluded by constraint/posture. Session *resume* (P2) is CLI-level, not a session manager UI.

## 8. Risks & calls

- **P1 is the dangerous step:** rewriting `coding_agent.py` internals while preserving its
  CLI is where regressions hide. Mitigation: scripted-runner journal equivalence test
  (same events both skins) lands *in* P1, before P2 builds on it.
- **MCP host trust (G3)** is accepted consciously: `agent.yaml` is operator-authored config,
  same trust level as shell rc files. Default-gated policy is the mitigation, not a sandbox.
- **Selective sync-back (G2)** depends on the P2 host-hash snapshot; P4 cannot start before P2.
- **Keep E2B + current providers** (hard constraints) removes the two largest migration
  risks; the Nebius catalog already in `console/models.py` becomes the single registry.
