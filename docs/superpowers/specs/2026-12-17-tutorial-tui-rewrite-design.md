# Tutorial Update: "How to Build a TUI Coding Agent…" — Design

Date: 2026-12-17
Status: Approved design (brainstorming + documentation-writer session), pending spec review

## Context

The Notion page *"Build an Autonomous Coding Agent with LangChain Deep
Agents and E2B"* (`38e1c311-e21f-8036-a274-f4b957a734c5`, last edited
2026-12-10) documents the original headless build: `coding_agent.py` +
`ChatOpenRouter` + Rich `AgentDisplay`, sandbox created and killed per run,
only `researcher` subagent, two skills (`planning`, `code-review`).

The codebase has since become a Textual operator console (`uv run python
-m console`): streaming chat with approvals, full inline diffs, session
tabs, autosuggest, durable SQLite sessions with pause/connect sandbox
resume, Nebius model catalog, five skills, and five subagents. The tutorial
no longer matches the product it describes.

## Locked decisions (grilling session)

1. **Retitle the same page** to *"How to Build a TUI Coding Agent with
   LangChain Deep Agents, Textual and E2B"* (same page ID; external links
   keep resolving). Not a companion page; not title-retention.
2. **Provider-agnostic framing**: Nebius is the worked example (matches this
   repo), but the model layer is presented as a small alias catalog
   (alias → model id + base URL + API-key env var) that readers adapt to
   their provider. OpenRouter-as-default content is removed.
3. **Build-along depth to a working core**: the reader ends with a runnable
   console. Advanced polish (autosuggest internals, screen-remount quirks,
   palette internals) appears as callout boxes, not full steps.

## Document type (Diátaxis)

**Tutorial** — learning-oriented build-along. Audience: developers
comfortable with Python, the command line, virtual environments, and basic
LLM-agent concepts (tools, prompts, streaming), holding an LLM-provider API
key and an E2B API key. Goal: finish with a working TUI coding agent run via
`uv run python -m console`. Out of scope: enterprise/multi-provider
platform features, MCP, plugin systems, the headless CLI beyond a pointer.

## Approach

Full content replacement under the new title (`replace_content`), after
reading the Notion-flavored-markdown spec resource. Surgical patching was
rejected: the entry point, lifecycle, and display steps all change, so
patches would leave a Franken-page. Media blocks (intro video, sandbox
diagram) are preserved where they still fit.

## Step map (old spine → new)

Kept, updated:
- Sandbox-as-tool rationale and security model (now: pause-not-kill
  lifecycle, approval gating, secrets stay on host).
- Prerequisites, project setup, `AGENTS.md` / `skills/` / `subagents.yaml`
  configuration (expanded: five skills, five subagents, reliability trio).

Replaced/added:
1. Dependencies: `textual`, `langgraph-checkpoint-sqlite` in;
   `langchain-openrouter` (as the default path) and `rich`-as-primary-UI out.
2. `.env`: Nebius-catalog shape (`NEBIUS_API_KEY`, `NEBIUS_MODEL` /
   `NEBIUS_BASE_URL`, optional per-alias pairs, `E2B_API_KEY`) explained as
   the reader's provider equivalents.
3. Sandbox creator + tarball uploads (config + selected project only).
4. `DiffTrackingBackend` proxy, including the `SandboxBackendProtocol`
   registration requirement or `execute` is filtered from model requests.
5. Event model and `RealRunner`: streaming modes, updates-mode interrupt
   handling, token accounting from complete messages.
6. Controller state machine (start/steer/resume/cancel, session continuity).
7. Textual app: home screen, chat pane, plan sidebar, footer status bar.
8. Approval card: HITL middleware, scrollable/expandable previews, deny
   reasons.
9. Inline full diffs in chat at the edit point.
10. Persistence: SQLite checkpointer + session store, checkpoint-lineage
    reconstruction for replay, pause/connect lifecycle, `/sessions`,
    `/new`, `--continue`, selective sync-back (never deletes).
11. Polish callouts: session tabs, slash autosuggest, palette modals,
    reliability subagents/skills workflow.
12. Finale: `--demo` smoke run, first real task, next steps.

Removed as stale: OpenRouter-as-default provider narrative, `ChatOpenRouter`
wiring as the tutorial path, Rich `AgentDisplay` as the UI, kill-on-exit
lifecycle, `_download_project` full-download sync, researcher-only
subagents, two-skill directory listing. (OpenRouter may appear once as a
"swap in your provider" aside.)

## Accuracy rules

- Every code snippet is copied from the current repo files; no invented
  APIs, flags, or env vars.
- Env-var names, command names, and file paths cross-checked against
  `console/models.py`, `console/commands.py`, `console/__main__.py`, and
  the README (which is guarded by `tests/test_readme.py`).
- Claims checked against observed behavior this session (e.g. interrupts
  surface in updates-mode chunks; `execute` visibility requires protocol
  registration; checkpoints store messages in pending writes).

## Execution mechanics

1. Read `notion://docs/notion-flavored-markdown-spec` via the MCP fetch tool.
2. Fetch-verify the page (done in design phase; re-fetch before editing).
3. `update_properties` for the new title.
4. `replace_content` with the full new body (preserve fitting media blocks
   and exact `<page>`/`<database>` tags if any).
5. Fetch-verify the result; report any `warnings` verbatim.

## Testing / verification

- Post-edit fetch shows new title and section headings; spot-check three
  code snippets against repo files.
- Confirm no stale strings remain: `ChatOpenRouter`, `AgentDisplay`,
  "destroyed after" lifecycle claims.

## Risks

- `replace_content` scope: if the fetched content contains child pages/
  databases, stop and ask before allowing deletions (per MCP rules).
- Page length limits on a single replace: if rejected, fall back to
  section-by-section `update_content`/`insert_content`.
