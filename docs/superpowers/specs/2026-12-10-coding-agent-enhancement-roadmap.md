# Enhancement Roadmap: Coding Agent

**Date:** 2026-12-10
**Status:** Approved (roadmap, not a deep-dive spec)
**Posture:** Personal power tool — robustness, safety, and good UX over multi-tenant concerns.
**Focus axes:** Reliability & resumability; Extensibility (tools / MCP / providers).

---

## 1. Success criteria

1. **A crash never loses a run** — resume from the last checkpoint, same sandbox or a restored one.
2. **Transient failures self-heal** — model 429s, sandbox blips, and network errors retry with backoff instead of dying.
3. **Model/tool swaps are config, not code** — add an MCP server or switch model by editing settings.
4. **The seams are shared** — the headless CLI and the (planned) Textual console ride the same event/journal spine, so neither forks the runtime.

---

## 2. Sequencing decision

Chosen: **C — Thin-substrate hybrid.** Land cheap guardrails plus the shared **Settings + event/run-journal + sandbox-lease** spine first; run reliability items against that stable spine; then plug provider/MCP implementations into seams already defined.

Rejected:
- **A — Reliability-first:** the later tool/provider refactor would re-touch the just-stabilized runner.
- **B — Seam-first:** abstractions designed before real failure modes are known tend to churn.

Rationale: both focus axes need the same three primitives (settings, event journal, sandbox lease), so they are defined once.

---

## 3. Roadmap

Effort scale: **S** < 0.5 day, **M** 1–3 days, **L** > 3 days.

### Phase 0 — Guardrails (cheap, protects everything after)

| Item | Sketch | Acceptance | Effort |
|---|---|---|---|
| Sync safety | Reject remote paths that escape `projects/` (resolve + prefix check, reject symlinks); filter caches on download | A path like `../../x` is refused; `.pytest_cache` is not pulled back | S |
| Typed settings | `pydantic-settings` `Settings` for keys, model, fallback list, timeouts, checkpoint path; generate `.env.example` from it | App fails fast with one clear message on a missing key; docs match code | S |
| Subagent tool bug | Unknown tools in `subagents.yaml` are silently dropped today (`if t in available_tools`); raise instead | Unknown tool name → startup error naming it | S |
| Skill path fix | `code-review` SKILL.md points at `/skills/...`; correct to `${REMOTE}/skills/...` | Lint helper runs inside the sandbox | S |
| Commit step | Ensure git `user.name`/`user.email` before the "commit" phase | Deliver phase can commit cleanly | S |

### Phase 1 — Reliability core

| Item | Sketch | Acceptance | Effort |
|---|---|---|---|
| Checkpointer + run registry | LangGraph `AsyncSqliteSaver`; `run_id` → `thread_id`; runs table (task, sandbox_id, status, model) | Kill process mid-run, restart, `--resume <run_id>` continues | M |
| Run journal | Append-only JSONL of `AgentEvent`s per run; the same events the TUI consumes | Journal can replay a run and reconstruct the restart brief | M |
| Retry/backoff policy | `tenacity` wrappers classifying transient (429/5xx/network/sandbox) vs terminal (auth/validation); exponential + jitter + cap | Injected 429s recover without a restart | S–M |
| Sandbox lease | `ensure_alive()`, `reconnect(sandbox_id)`, pre-expiry snapshot of `projects/` to host; recreate + restore on resume | Expire/kill the sandbox, then resume restores the working tree | M |
| Error taxonomy | Structured error kinds (transient / terminal / user / config) with actionable messages; no bare `except` | Missing key, bad model, and sandbox timeout each show distinct guidance | S |
| Graceful cancel | Cooperative cancel that still syncs back and flushes the journal | Ctrl-C mid-run leaves a resumable state | S |

Reuse: the Textual console plan already defines `AgentEvent` / `SessionRunner`; this phase promotes them to **the** runtime spine rather than a console detail.

### Phase 2 — Extensibility seams

| Item | Sketch | Acceptance | Effort |
|---|---|---|---|
| `ModelRegistry` | Resolve `provider:model`, build the right chat client, honor a fallback chain; remove the dead `ChatOpenRouter`/drift | Switch model via settings; primary 429 → fallback used | M |
| `ToolProvider` protocol | `load(settings) -> list[BaseTool]`; implement `LocalTools` (web_search) + `McpTools` (`langchain-mcp-adapters`, stdio + http) | Add an MCP server in settings; its tools appear to the agent | M |
| Per-tool policy | Each tool tagged `safe` / `gated`; drives `interrupt_on` and the console's approval set | A new MCP write tool is gated without code change | S–M |
| Subagent registry | YAML → validated registry; tool allowlist checked against providers; per-subagent model override | Add a subagent by editing YAML; a bad tool name fails loudly | S |
| Config-driven providers | One `agent.yaml`/settings section: model, fallbacks, MCP servers, subagents, skill paths | A new capability is added without touching `coding_agent.py` | M |

### Phase 3 — Consolidation

| Item | Sketch | Acceptance | Effort |
|---|---|---|---|
| Single runtime | Headless CLI and TUI share `Settings` + event spine + sandbox lease | Both modes behave identically on the same run | S |
| Minimal regression gate | Scripted `SessionRunner` replay of 2–3 golden tasks in CI (supports reliability, not a full eval bench) | CI fails on an event/state regression | S |
| Packaging | Installable `coding-agent` CLI and optional Docker entrypoint | `uvx`/`pipx` run works | S |

---

## 4. Dependency graph

```
P0 Guardrails ──► Settings ──┬──► Checkpointer/Journal ──► Resume
                             ├──► Sandbox lease ─────────► Resume across expiry
                             └──► Retry policy ──────────► Reliability acceptance
Settings ──► ModelRegistry ──► ToolProvider(Local/MCP) ──► Per-tool policy ──► TUI approval
Subagent registry ──► (validates against) ToolProvider
```

---

## 5. Risks & calls

- **Journal-first is the keystone:** resume, replay, the TUI, and the restart-brief all consume one event stream — build it before checkpointer/sandbox resume.
- **E2B reconnect vs recreate:** prefer reconnect-by-id when alive, else recreate + restore from the last journal snapshot; verify E2B connect semantics early in Phase 1.
- **E2B is retained (recommendation, not a hard constraint):** the reliability work assumes a remote, expiring sandbox. Switching providers is out of scope.
- **Deferred (outside the chosen axes):** full observability/cost dashboards, a full eval bench, production auth/quotas. The run journal leaves hooks for basic cost accounting later.

---

## 6. Relationship to the Textual console

The console plan (`docs/superpowers/plans/2026-12-10-textual-operator-console.md`)
and this roadmap share the `AgentEvent` / `SessionRunner` spine. Phase 1's run
journal is the persistence layer the console treats as optional in v1, and
Phase 2's per-tool policy supplies the `safe`/`gated` metadata the console's
approval screen consumes. Execute the console plan first if interactive UX is
the priority; execute Phase 0 + Phase 1 first if durability is the priority.
