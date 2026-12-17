# TUI Tutorial Rewrite Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Retitle the Notion tutorial page to "How to Build a TUI Coding Agent with LangChain Deep Agents, Textual and E2B" and replace its body with a build-along tutorial matching the current console codebase.

**Architecture:** Read the Notion-flavored-markdown spec resource, re-fetch the page, source all snippets from current repo files, rename via `update_properties`, replace the full body via `replace_content` (preserving the video/image media blocks), then fetch-verify title, headings, snippet fidelity, and absence of stale strings.

**Tech Stack:** Notion MCP (`notion-fetch`, `notion-update-page`), this repo's `console/` sources as snippet truth.

**Spec:** `docs/superpowers/specs/2026-12-17-tutorial-tui-rewrite-design.md`

## Global Constraints

- Page ID `38e1c311-e21f-8036-a274-f4b957a734c5` — same page, new title, never create a replacement page.
- Every code snippet copied from current repo files; no invented APIs/flags/env vars.
- Provider framing: alias = model id + base URL + API-key env var; Nebius is the worked example.
- Never retry a content-deleting replace with `allow_deleting_content: true` without the user's confirmation; if validation lists child pages/databases that would be deleted, STOP and ask.
- Report any `warnings` from update calls verbatim to the user.
- Steps are `execute` tool calls to `tools.notion["notion-fetch"]` / `tools.notion["notion-update-page"]` (discover exact names via the code-mode `search` helper if a call name errors).

---

### Task 1: Read Notion spec + re-fetch page (pre-flight)

**Files:** none modified (Notion read-only).

**Interfaces:**
- Consumes: page ID above.
- Produces: confirmed markdown dialect rules; fresh page content incl. exact media block tags to preserve in Task 4.

- [ ] **Step 1: Read the markdown spec resource**

Call `notion-fetch` with `id: "notion://docs/notion-flavored-markdown-spec"`. Note rules for headings, code blocks, mentions, and any block syntax needed by Task 4's body.

- [ ] **Step 2: Re-fetch the page**

Call `notion-fetch` with the page ID. Record: current title tag, the `<video source="https://youtu.be/I5T39LYDwns" />` block, the `<image source="notion-file-block://..." />` block (verbatim, incl. full URL), any `<page>`/`<database>` child tags, and `truncated`/`unknown_block_ids` metadata. If child pages/databases exist, STOP and ask the user before Task 4.

- [ ] **Step 3: Source snippet inventory**

Open (read-only) these repo files and note the exact snippets Task 4 will adapt (title-case the tutorial prose around them, do not alter code):
`pyproject.toml` (deps), `.env.example`, `console/models.py` (`_ALIAS_ENV_PREFIX`, `discover`), `console/sandbox.py` (`upload_config`/`upload_project`/`sync_back_projects`), `console/diff_backend.py` (proxy + registration note), `console/events.py` (event types), `console/runner.py` (`create_deep_agent` call, `GATED_TOOLS`), `console/controller.py` (start/steer), `console/__main__.py` (`--demo/--project/--continue`, lease pause), `console/widgets/approval.py`, `subagents.yaml`, `skills/*/SKILL.md` (frontmatter lines).

---

### Task 2: Rename the page

**Files:** none in repo (Notion property update).

**Interfaces:**
- Consumes: Task 1 preflight (no child-content blockers).
- Produces: page titled "How to Build a TUI Coding Agent with LangChain Deep Agents, Textual and E2B".

- [ ] **Step 1: Update title property**

Call `notion-update-page` with `page_id` = page ID, `command: "update_properties"`, `properties: {"title": "How to Build a TUI Coding Agent with LangChain Deep Agents, Textual and E2B"}`.

- [ ] **Step 2: Verify**

Re-fetch; title property shows the new title. Note any `warnings` verbatim for the final report.

---

### Task 3: Draft the replacement body (local file first)

**Files:**
- Create: `docs/tutorial-tui-draft.md` (gitignored via `docs/`; commit NOT required — scratch artifact for this task only, delete after successful publish or keep as record per user preference)

**Interfaces:**
- Consumes: Task 1 spec rules + snippet inventory.
- Produces: complete Notion-flavored markdown body.

- [ ] **Step 1: Write the draft**

Structure (Diátaxis Tutorial, build-along):
1. TL;DR + what you'll build + preview video block (verbatim from Task 1)
2. Why sandboxes (updated: pause-not-kill, approval gating, secrets on host) + diagram image block (verbatim)
3. Prerequisites (Python 3.11+, uv, provider key, E2B key)
4. Step 1 — Project & dependencies (`textual`, `langgraph-checkpoint-sqlite`; no OpenRouter default)
5. Step 2 — Environment & the alias catalog (Nebius worked example; "alias = model id + base URL + key env var — substitute your provider's")
6. Step 3 — Config files: `AGENTS.md` workflow, five skills, five subagents (table)
7. Step 4 — Sandbox creator + tarball uploads (`sandbox.py`)
8. Step 5 — Diff-tracking backend proxy + protocol registration gotcha
9. Step 6 — Events + runner (streaming modes, updates-mode interrupts, token accounting)
10. Step 7 — Controller state machine (start/steer/resume/cancel)
11. Step 8 — The Textual app: home screen, chat pane, plan sidebar, footer status bar
12. Step 9 — Approval card (HITL, scrollable previews, deny reasons)
13. Step 10 — Inline diffs in chat
14. Step 11 — Persistence: SQLite checkpointer + session store, checkpoint-lineage replay, pause/connect lifecycle, `/sessions`, `/new`, `--continue`, selective sync-back
15. Step 12 — Polish callouts (session tabs, autosuggest, palette modals) + finale (`--demo`, first real task, next steps)

Accuracy checklist while writing: no `ChatOpenRouter` as the tutorial path, no `AgentDisplay`, no "destroyed after session", no `_download_project` full-sync claim, env vars match `.env.example`, commands match `console/commands.py` registry.

- [ ] **Step 2: Self-check draft against repo**

For each code block, confirm it matches the sourced file (spot-check at least: deps list, `.env` block, `create_deep_agent` call, `GATED_TOOLS`, approval bindings `a/d/esc`, CLI flags `--demo/--project/--continue`).

---

### Task 4: Publish + verify

**Files:** none in repo (Notion write). Optional: delete `docs/tutorial-tui-draft.md` after success.

**Interfaces:**
- Consumes: Task 2 (renamed page), Task 3 draft, Task 1 media blocks.
- Produces: published updated tutorial; verification evidence for the final report.

- [ ] **Step 1: Replace content**

Call `notion-update-page` with `command: "replace_content"`, `new_str` = draft body with the verbatim `<video ... />` and `<image ... />` blocks from Task 1 placed per the draft. Do NOT set `allow_deleting_content` unless validation demands it — if it errors listing child pages/databases, STOP and ask the user.

- [ ] **Step 2: If replace is rejected for size**

Split: replace with the first half, then `insert_content` at `{"type": "end"}` with the remainder. Preserve order.

- [ ] **Step 3: Fetch-verify**

Re-fetch the page. Assert in the fetched text: new title; headings for Steps 1–12; `python -m console` present; `--continue` present; `NEBIUS_API_KEY` present; and ABSENT: `ChatOpenRouter`, `AgentDisplay`, `destroyed after` (lifecycle claim). Report any update `warnings` verbatim.

- [ ] **Step 4: Report to user**

Summarize: new title + URL, sections published, verification results, any warnings, and the operator-run follow-ups (none for Notion; repo untouched except this plan/spec commits).
