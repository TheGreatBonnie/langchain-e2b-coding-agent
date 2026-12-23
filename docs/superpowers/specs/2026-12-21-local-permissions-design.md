# Local Permissions-Based Console (no sandbox) — Design

- **Date:** 2026-12-21
- **Status:** Approved by user 2026-12-21 (brainstorming + grilling); implementation plan follows in `docs/superpowers/plans/2026-12-21-local-permissions.md`.
- **Scope:** Convert the operator console from an E2B-sandboxed agent to a host-executing, permissions-based agent modeled on OpenCode: ordered allow/ask/deny rules, an approval card for `ask`, saved approvals, and an external-directory boundary. Sandbox lifecycle is removed from the console.

## 1. Context

Today the console runs every tool inside an E2B microVM: `console/__main__._default_sandbox_creator` builds the sandbox + `langchain_e2b` backend, wrapped by `DiffTrackingBackend` (`console/diff_backend.py`); `_SandboxLease` pauses (never kills) the sandbox on exit and reconnects it on resume; project files are uploaded as tarballs and synced back selectively (`console/sandbox.py`); risky tools (`execute`, `write_file`, `edit_file`) are gated by `HumanInTheLoopMiddleware` via a static `interrupt_on`.

OpenCode does the opposite: per its V2 docs, tools run with the host user's filesystem/process/network authority, guarded by an ordered permission model (`allow`/`ask`/`deny`, last match wins, `external_directory` boundary, saved “Allow always” approvals, best-effort shell scanning). deepagents already ships `LocalShellBackend` (host shell + files, implements `SandboxBackendProtocol`, so the `execute` tool stays visible), and `create_deep_agent` accepts `middleware=` for custom enforcement.

## 2. Decisions (grilling record, 2026-12-21)

| # | Question | Decision |
|---|----------|----------|
| 1 | Scope | **Local-only.** Replace E2B entirely; no `--sandbox` mode. |
| 2 | Rules sources | **Global + repo file + saved approvals.** `~/.config/coding-agent/permissions.jsonc` → `./permissions.jsonc` (working root) → saved approvals in `sessions.db`. Last match wins. |
| 3 | Default posture | **OpenCode parity:** `*` allow, `.env` reads ask, everything else follows rules; no match → ask. |
| 4 | E2B code | **Delete entirely** (creator/lease/sync-back/preflight/bindings), keeping only what the legacy headless entry needs (see §7). |
| 5 | Working root | **cwd**, or `projects/<name>` with `--project`. Everything outside is `external_directory`. |

## 3. Design

### 3.1 Execution backend (host)

- `_default_sandbox_creator` → `deepagents.backends.local_shell.LocalShellBackend(root_dir=<root>)`, wrapped by `DiffTrackingBackend(inner, on_diff)` so inline unified diffs are unchanged (the proxy is backend-agnostic). `SandboxBackendProtocol` is already satisfied (`LocalShellBackend` inherits it), so `execute` stays visible to the model.
- Root: `Path.cwd()` by default; `projects/<name>` when `--project <name>` is given (names still discovered from `projects/`). `ProjectSelection.locked` no longer applies (no upload step) — the selection simply fixes the root for the session.
- Removed: `_SandboxLease` (pause/resume/connect), sandbox creation and tarball upload, `sync_back` and its exit hook, `SandboxSetupError`/lease stages, `E2B_API_KEY` preflight check, the `Ctrl+G`/`/connect` sandbox-status command, and `sandbox_id` in the status bar (slot now shows the root path; session rows write `sandbox_id = None`).
- Sessions/checkpoints, tabs, steering, `/provider`, plan pane, picker, inline diffs, and `/quit` are unchanged.

### 3.2 Permission engine (`console/permissions.py`, dependency-free)

- `PermissionRule(action: str, resource: str, effect: str /*allow|ask|deny*/)`; matching by whole-value wildcards (`*` = any run incl. `/`, `?` = one char), case-sensitive except on Windows-style paths.
- `@dataclass PermissionRules` loads sources in precedence order (defaults → global file → repo file → saved approvals) and exposes `decide(action: str, resource: str) -> Effect` using **last match wins**; no match → `ask`.
- Built-in defaults (lowest precedence): `{ "*", "*", allow }`, `{ "read", "*.env", ask }`, `{ "read", "*.env.*", ask }`, `{ "read", "*.env.example", allow }`.
- Files are JSONC-style arrays (comments tolerated by stripping `//` / `/* */` before `json.loads`). A malformed rule is skipped with a notice; an unreadable file logs a warning and the remaining sources still load. Evaluation errors resolve to `ask` — never `allow`.
- Actions checked per tool call: `read`, `edit` (write/edit/patch target path), `glob`, `grep`, `shell`, `webfetch`, `subagent` (agent id), `question`, `external_directory` (canonical parent dir of any path outside the root, checked before the path action), and `<server>_<tool>` for MCP tools; unknown tools fall back to their tool name as the action.
- **Shell scanning.** Split the command into subcommands (`shlex`, honoring `&&`, `||`, `;`, `|`, newlines) and match each against `shell` rules: any `deny` subcommand → deny the whole call; else any `ask` → ask (card shows the offending subcommand); else allow. Unparseable commands are treated as one opaque resource (an exact `deny` pattern still applies; otherwise `ask`).
- **external_directory.** Paths are canonicalized (`Path.resolve()`); a path outside the root is checked as `external_directory: <dir>/*` before the read/edit rule. Default policy for it is `allow` unless a rule says otherwise (parity with OpenCode's default).

### 3.3 Enforcement

Two layers, no second interrupt protocol:

1. **`PermissionMiddleware(AgentMiddleware)`** (new, passed via `create_deep_agent(middleware=[...])` from `console/runner.py`): in `wrap_tool_call` it resolves the call's action/resource. `deny` → return a `ToolMessage` error (`"denied by permission rule: <action> <resource>"`) without executing, so the model can adapt. `allow`/`ask` pass through.
2. **`ask` → the existing HITL path.** `interrupt_on` is a static superset (`execute`, `write_file`, `edit_file`, `read_file`). The runner resolves the permission when an interrupt arrives: `allow` → auto-resume approve (no UI); `ask` → emit `ApprovalRequested` (approval card as today); `deny` → auto-resume reject with the rule reason. This reuses the proven resume handling (messages/updates/list-shaped payloads, exactly-once dedup) instead of a parallel interrupt mechanism.

### 3.4 Saved approvals

The approval card gains **Allow always** (`A`): persists the proposed pattern as a project-scoped `allow` rule in `sessions.db` (new `saved_approvals(project_root, action, resource, created_at)` table; pattern proposal per tool: shell → command prefix ending in ` *` (first word, or first two words when the second isn't a flag), edit → `<parent>/*`, read → the exact path, others → `*`). Saved approvals load as the highest-precedence source and can never override a configured `deny` (deny is terminal during resolution: a later `allow` from saved approvals is ignored if any matching configured rule is `deny`).

### 3.5 UI touches

- Approval card: `A` “Allow always” button/hint beside approve/deny.
- Status bar: sandbox slot → root path (shortened with `~`); `/connect` command and `Ctrl+G` binding removed; `/help` text updated.
- Home screen: E2B check gone; model catalog check unchanged.
- `.env.example`: drop `E2B_API_KEY` (keep a comment that local mode needs no sandbox key).
- README: local permissions section replacing sandbox lifecycle docs.

## 4. Out of scope

Any sandbox mode; OAuth-style provider changes; per-agent permission profiles beyond the shared global rules (subagents inherit the same rules); policy/enterprise hard-deny layer; shell AST analysis beyond best-effort splitting; Windows-specific path handling beyond case-insensitive matching.

## 5. Error handling

Rules file unreadable/malformed → warn + continue with remaining sources. Permission evaluation exception → `ask` (fail closed). Denied tool → transcript error line, run continues. Saved-approval write failure → warning, approval still applies once. External path resolution failure → treat as external and ask.

## 6. Testing

- Unit (`tests/test_permissions.py`): precedence (defaults < global < repo < saved), last-match-wins, wildcards, `.env` defaults, malformed rule skipped, evaluation error → ask, shell splitting (`&&`, `|`, quotes), deny-wins over allow, external_directory canonicalization.
- Middleware/runner: deny short-circuits with a tool error message; ask emits `ApprovalRequested`; allow auto-resumes without UI; saved approval stops re-prompting (pilot test on the approval card's `A` action).
- App tests: migrate seeded-store fixtures to `LocalShellBackend(tmp_path)` roots; delete sandbox/lease/sync-back tests; add a pilot that a file written by the agent lands on the host tmp_path.

## 7. Files touched (expected)

- **Modify:** `console/__main__.py` (local creator, drop lease/sync-back/connect, root selection), `console/runner.py` (middleware wiring, interrupt pre-resolution), `console/app.py` (status bar root, remove connect), `console/widgets/approval.py` (Allow always), `console/widgets/status_bar.py`, `console/widgets/home.py`, `console/commands.py`, `console/preflight.py`, `console/session_store.py` (saved_approvals table), `README.md`, `.env.example`.
- **Create:** `console/permissions.py`, `console/middleware.py` (PermissionMiddleware), `tests/test_permissions.py`.
- **Delete:** `console/sandbox.py`, lease/upload/sync-back code and their tests (`tests/test_sync_back.py`, sandbox/lease tests inside `tests/test_persistence.py`).
- **Dependencies:** `e2b` and `langchain-e2b` stay in `pyproject.toml` for now because the legacy headless entry `coding_agent.py` still imports them at module level; the console stops importing them. Removal happens when that entry retires.
