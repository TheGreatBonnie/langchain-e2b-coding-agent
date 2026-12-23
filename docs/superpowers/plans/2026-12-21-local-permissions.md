# Local Permissions-Based Console Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Convert the operator console from an E2B-sandboxed agent to a host-executing, permissions-based agent (OpenCode-style allow/ask/deny rules, approval card for `ask`, saved “Allow always” approvals, external-directory boundary); delete the sandbox lifecycle from the console.

**Architecture:** `deepagents.backends.local_shell.LocalShellBackend` (wrapped by the existing `DiffTrackingBackend`) replaces the E2B backend; a pure `console/permissions.py` engine resolves ordered rules from defaults → global file → repo file → saved approvals; enforcement is two-layer — a custom `PermissionMiddleware` short-circuits `deny` before execution, and the runner pre-resolves HITL interrupts (`allow` auto-resumes without UI, `deny` auto-rejects with the rule reason, `ask` emits `ApprovalRequested` for the ask subset only, merged with auto decisions on resume).

**Tech Stack:** Python 3.11, Textual 8.2.8, deepagents/langchain (installed: `AgentMiddleware.wrap_tool_call/awrap_tool_call`, `create_deep_agent(middleware=...)`), SQLite (stdlib), pytest + pytest-asyncio (auto mode). No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-21-local-permissions-design.md`

## Global Constraints

- Local-only: no sandbox mode, no `--sandbox` flag. E2B code is deleted from the console; `e2b`/`langchain-e2b` stay in `pyproject.toml` only because legacy `coding_agent.py` imports them at module level (console stops importing them).
- Rules sources, lowest→highest precedence: built-in defaults → `~/.config/coding-agent/permissions.jsonc` (`CODING_AGENT_HOME` respected) → `./permissions.jsonc` at the working root → saved approvals in `sessions.db`. Last match wins; a configured `deny` is terminal (saved `allow` never overrides it).
- Default posture (OpenCode parity): `*` allow; `read *.env` / `*.env.*` ask; `read *.env.example` allow; no rule match → `ask`. Permission evaluation errors resolve to `ask`, never `allow`.
- Working root = `Path.cwd()`, or `projects/<name>` with `--project <name>`. Everything outside the root is subject to `external_directory`.
- Kept unchanged: sessions/checkpoints, `/provider`, tabs, steering, plan pane, picker, inline diffs, slash autosuggest, `/quit` (including home direct exit).
- Stage only named files per commit; never `git add .`. `coding_agent.py` and `opencode.json` working-tree changes are the user's — do not stage them. `docs/` is gitignored: `git add -f` for spec/plan files.

---

### Task 1: Permission engine (pure module)

**Files:**
- Create: `console/permissions.py`
- Test: `tests/test_permissions.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `@dataclass(frozen=True) PermissionRule(action: str, resource: str, effect: str, source: str = "config")` — effect ∈ `{"allow", "ask", "deny"}`.
  - `DEFAULT_RULES: tuple[PermissionRule, ...]` = `("*","*",allow)`, `("read","*.env",ask)`, `("read","*.env.*",ask)`, `("read","*.env.example",allow)`.
  - `wildcard_match(pattern: str, value: str) -> bool` — whole-value match, `*` any run (incl. `/`), `?` one char.
  - `strip_jsonc(text: str) -> str` — removes `//` line comments and `/* */` blocks (naive scanner, no string awareness needed beyond skipping `"…"` spans).
  - `load_rules(root: Path, home: Path | None = None, saved: Iterable[PermissionRule] = ()) -> PermissionRules` — reads `<home>/permissions.jsonc` then `<root>/permissions.jsonc` (each: JSON array of `{action, resource, effect}` objects; malformed entries skipped; unreadable file → `logging.warning`, continue). Final rule list = DEFAULT_RULES + global + repo + saved (saved marked via their own `source`).
  - `class PermissionRules(rules)` with:
    - `decide(action: str, resource: str) -> str` — last-match-wins over configured (non-saved) rules; if that is `deny` → `deny` (terminal); else last matching saved rule if any; else the configured result; no match at all → `"ask"`. Any exception inside → `"ask"`.
    - `decide_shell(command: str) -> tuple[str, str | None]` — splits via `shell_subcommands`; any deny → `("deny", sub)`; else any ask → `("ask", sub)`; else `("allow", None)`. Empty command → `("ask", None)`.
    - `decide_path(action: str, path: str | Path, root: Path) -> str` — if `external_dir_for(path, root)` is not None and `decide("external_directory", ext) == "deny"` → deny; if external and that decide is `ask` and action decide is `allow` → `ask`; else the action decide on the path string. (Deny from the path rule itself also honored.)
  - `shell_subcommands(command: str) -> list[str]` — `shlex.split(command, posix=True, punctuation_chars=True)`; split tokens on `&&`, `||`, `;`, `|`, `&`, newline tokens absorbed; drop empty segments; on `ValueError` return `[command]`.
  - `external_dir_for(path, root) -> str | None` — canonicalize both (`Path.resolve()`), return `None` if path is root or under root, else `str(parent) + "/*"`.
  - `tool_call_action(name: str, args: Mapping, root: Path) -> tuple[str, str]` — map: `execute`→`("shell", args["command"])`; `write_file|edit_file`→`("edit", args["file_path"])`; `read_file|ls`→`("read", args.get("file_path") or args.get("path") or ".")`; `glob`→`("glob", args.get("pattern") or args.get("glob_pattern") or "*")`; `grep`→`("grep", args.get("pattern") or "*")`; `web_fetch`→`("webfetch", args.get("url") or "*")`; `web_search`→`("websearch", args.get("query") or "*")`; `task`→`("subagent", args.get("subagent_type") or "*")`; anything else → `(name, first str arg value or "*")`. Missing keys → `"*"`.
  - `proposed_pattern(action: str, resource: str) -> str` — shell: first word, plus second word if it doesn't start with `-`, + `" *"` (`"git status *"`); edit: parent dir + `"/*"` (`PurePosixPath(resource).parent` as_posix, `"."`→ `"./*"`); read/glob/grep/webfetch/subagent: resource unchanged; other actions: `"*"`.

- [ ] **Step 1: Write failing tests**

```python
# tests/test_permissions.py
import pytest
from console.permissions import (
    PermissionRule, PermissionRules, external_dir_for, load_rules,
    proposed_pattern, shell_subcommands, tool_call_action, wildcard_match,
)


def R(action, resource, effect, source="config"):
    return PermissionRule(action, resource, effect, source)


def test_wildcard_match():
    assert wildcard_match("git status *", "git status --short")
    assert wildcard_match("git status *", "git status")
    assert wildcard_match("*.env", "a/b/.env")
    assert wildcard_match("a?c", "abc") and not wildcard_match("a?c", "ac")
    assert not wildcard_match("git *", "hg status")


def test_decide_last_match_wins_and_default_ask():
    rules = PermissionRules([R("*", "*", "allow"), R("shell", "git push *", "deny")])
    assert rules.decide("shell", "git push origin main") == "deny"
    assert rules.decide("shell", "ls") == "allow"
    assert PermissionRules([]).decide("shell", "ls") == "ask"


def test_decide_saved_allow_never_overrides_configured_deny():
    rules = PermissionRules([
        R("shell", "*", "deny"),
        R("shell", "git status *", "allow", source="saved"),
    ])
    assert rules.decide("shell", "git status --short") == "deny"


def test_defaults_ask_on_env(tmp_path):
    rules = load_rules(tmp_path)
    assert rules.decide("read", "config/.env") == "ask"
    assert rules.decide("read", "config/.env.example") == "allow"
    assert rules.decide("shell", "ls") == "allow"


def test_load_rules_precedence_and_malformed_entries(tmp_path):
    (tmp_path / "permissions.jsonc").write_text(
        '{ // comment\n'
        '  "bad": true},\n'
        '  {"action": "shell", "resource": "make test *", "effect": "allow"},\n'
        '  {"action": "shell"},\n'
        '  {"action": "shell", "resource": "rm *", "effect": "deny"}\n]')
    rules = load_rules(tmp_path)
    assert rules.decide("shell", "make test unit") == "allow"
    assert rules.decide("shell", "rm -rf x") == "deny"


def test_shell_subcommands_and_decide_shell():
    assert shell_subcommands("git status && ls | head -5; echo done") == \
        ["git status", "ls | head -5", "echo done"] or \
        shell_subcommands("git status && ls | head -5; echo done") == \
        ["git status", "ls", "head -5", "echo done"]
    rules = PermissionRules([R("shell", "git status *", "allow"), R("*", "*", "ask")])
    assert rules.decide_shell("git status --short && ls") == ("ask", "ls")
    assert rules.decide_shell("git status") == ("allow", None)


def test_external_dir_and_decide_path(tmp_path):
    root = tmp_path / "proj"; root.mkdir()
    outside = tmp_path / "secret.txt"
    assert external_dir_for(outside, root) == str(tmp_path) + "/*"
    assert external_dir_for(root / "a.py", root) is None
    rules = PermissionRules([R("read", "*", "allow"),
                             R("external_directory", str(tmp_path) + "/*", "deny")])
    assert rules.decide_path("read", outside, root) == "deny"
    assert rules.decide_path("read", root / "a.py", root) == "allow"


def test_tool_call_action_and_proposed_pattern():
    from pathlib import Path
    assert tool_call_action("execute", {"command": "git status"}, Path(".")) == ("shell", "git status")
    assert tool_call_action("read_file", {"file_path": "a.py"}, Path(".")) == ("read", "a.py")
    assert tool_call_action("task", {"subagent_type": "tester"}, Path(".")) == ("subagent", "tester")
    assert proposed_pattern("shell", "git status --short") == "git status *"
    assert proposed_pattern("shell", "pytest -q tests/") == "pytest *"
    assert proposed_pattern("edit", "projects/calc/main.py") == "projects/calc/*"
```

(Note on `test_shell_subcommands_and_decide_shell`: pipes may either stay attached to the preceding segment or split — the test accepts both; the implementation must pick one and the decide assertions must hold for it. Simplest conforming split: split on `&&`, `||`, `;` only, leaving pipes inside segments.)

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/test_permissions.py -v`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement `console/permissions.py`** per Interfaces (stdlib only: `fnmatch`-style manual translator for `*`/`?` — do NOT use `fnmatch` directly since it also treats `[...]` as character classes; write a small translator escaping everything except `*`→`.*`, `?`→`.`; case-sensitive).

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_permissions.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add console/permissions.py tests/test_permissions.py
git commit -m "feat(console): permission engine (ordered allow/ask/deny rules, shell splitting, external-directory)"
```

---

### Task 2: Saved approvals in the session store

**Files:**
- Modify: `console/session_store.py` (schema + 2 methods)
- Test: `tests/test_permissions.py` (append store tests)

**Interfaces:**
- Consumes: `PermissionRule` (Task 1).
- Produces:
  - Table `saved_approvals(project_root TEXT, action TEXT, resource TEXT, created_at REAL, PRIMARY KEY(project_root, action, resource))` created in `SessionStore.__init__` alongside the other tables.
  - `SessionStore.save_approval(project_root: str, action: str, resource: str) -> None` — upsert (no-op when store unavailable).
  - `SessionStore.saved_approvals(project_root: str) -> list[PermissionRule]` — `PermissionRule(action, resource, "allow", source="saved")`, oldest first; `[]` when unavailable.

- [ ] **Step 1: Append failing tests**

```python
def test_saved_approvals_roundtrip(tmp_path):
    from console.session_store import SessionStore
    store = SessionStore(tmp_path / "s.db")
    store.save_approval("/work/proj", "shell", "git status *")
    store.save_approval("/work/proj", "shell", "git status *")  # upsert, no dup
    store.save_approval("/work/other", "shell", "ls *")
    rules = store.saved_approvals("/work/proj")
    assert [(r.action, r.resource, r.effect, r.source) for r in rules] == \
        [("shell", "git status *", "allow", "saved")]
    store.close()
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_permissions.py::test_saved_approvals_roundtrip -v`
Expected: FAIL.

- [ ] **Step 3: Implement** in `session_store.py` following the existing table/method patterns (`time.time()`, `_conn is None` guards).

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_permissions.py tests/test_session_store.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add console/session_store.py tests/test_permissions.py
git commit -m "feat(console): saved_approvals table (durable Allow-always rules per project root)"
```

---

### Task 3: PermissionMiddleware (deny layer)

**Files:**
- Create: `console/middleware.py`
- Test: `tests/test_permissions_middleware.py`

**Interfaces:**
- Consumes: `PermissionRules`, `tool_call_action`, `external_dir_for` (Task 1).
- Produces:
  - `class PermissionMiddleware(AgentMiddleware)` with `__init__(self, rules: PermissionRules, root: Path)`; mutable `.rules` attribute (Task 5 reloads it).
  - `async def awrap_tool_call(self, request, handler)`: read `request.tool_call` (dict with `name`/`args`/`id`, tolerant of attribute access via a local `_field` helper copied from `console/runner.py:70`); compute `(action, resource)`; for `read`/`edit` also compute `external_dir_for(Path(resource), self.root)` — if external and `rules.decide("external_directory", ext) == "deny"` → short-circuit. Effect: `rules.decide_shell(resource)` for shell else `rules.decide(action, resource)`. On `deny`: return `ToolMessage(content=f"Permission denied by rule: {action} {pattern}", tool_call_id=str(id), name=name)` where pattern is the offending subcommand for shell else resource. On `allow`/`ask`: `return await handler(request)`.
  - Sync `wrap_tool_call` may delegate to the same logic with the sync handler (implement both; the console drives the graph async — `awrap_tool_call` is the exercised path).

- [ ] **Step 1: Write failing tests**

```python
# tests/test_permissions_middleware.py
from pathlib import Path
from types import SimpleNamespace
import pytest
from langchain_core.messages import ToolMessage
from console.middleware import PermissionMiddleware
from console.permissions import PermissionRule, PermissionRules


def _mw(*rules):
    return PermissionMiddleware(PermissionRules(list(rules)), Path("/work/proj"))


def _req(name, args, tid="call-1"):
    return SimpleNamespace(tool_call={"name": name, "args": args, "id": tid})


async def _handler(request):
    return ToolMessage(content="ran", tool_call_id="call-1", name=request.tool_call["name"])


@pytest.mark.asyncio
async def test_deny_short_circuits_without_handler():
    mw = _mw(PermissionRule("shell", "git push *", "deny"))
    called = []
    async def handler(request):
        called.append(request)
        return ToolMessage(content="ran", tool_call_id="call-1", name="execute")
    out = await mw.awrap_tool_call(_req("execute", {"command": "git push origin main"}), handler)
    assert called == []
    assert "denied by rule" in out.content and "git push" in out.content


@pytest.mark.asyncio
async def test_allow_and_ask_pass_through_to_handler():
    mw = _mw(PermissionRule("shell", "git status *", "allow"),
             PermissionRule("*", "*", "ask"))
    out = await mw.awrap_tool_call(_req("execute", {"command": "git status --short"}), _handler)
    assert out.content == "ran"
    out = await mw.awrap_tool_call(_req("execute", {"command": "make coffee"}), _handler)
    assert out.content == "ran"  # ask is handled by the HITL interrupt layer, not here


@pytest.mark.asyncio
async def test_external_directory_deny_blocks_read():
    mw = _mw(PermissionRule("read", "*", "allow"),
             PermissionRule("external_directory", "/etc/*", "deny"))
    out = await mw.awrap_tool_call(_req("read_file", {"file_path": "/etc/passwd"}), _handler)
    assert "denied by rule" in out.content and "external_directory" in out.content
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_permissions_middleware.py -v`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement** per Interfaces (`from langchain.agents.middleware.types import AgentMiddleware`; `from langchain_core.messages import ToolMessage`).

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_permissions_middleware.py tests/test_permissions.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add console/middleware.py tests/test_permissions_middleware.py
git commit -m "feat(console): PermissionMiddleware — deny short-circuits tool calls with a rule error"
```

---

### Task 4: Runner enforcement — interrupt pre-resolution

**Files:**
- Modify: `console/runner.py` (`GATED_TOOLS`, `ApprovalDecision`, `RealRunner.__init__`, `_emit_all`, `_pump` pause points, `resume`, new helpers)
- Modify: `console/events.py` only if `ApprovalRequested` needs no change (it doesn't — ask subset is a filtered `actions` list)
- Test: `tests/test_runner_permissions.py`

**Interfaces:**
- Consumes: `PermissionRules`, `tool_call_action`, `external_dir_for`, `PermissionMiddleware` (Tasks 1–3).
- Produces:
  - `GATED_TOOLS` gains `"read_file": True` (superset so rule-driven asks on reads interrupt).
  - `ApprovalDecision(approve: bool, reason: str = "", always: bool = False)` (adds `always`).
  - `RealRunner.__init__(..., permissions: PermissionRules | None = None, root: Path | None = None)` — stores both; when permissions given, passes `middleware=[PermissionMiddleware(permissions, root or Path.cwd())]` to `create_deep_agent` and keeps `self._perm_mw` reference.
  - `RealRunner.set_permissions(rules)` sets `self._permission_rules` and `self._perm_mw.rules`.
  - `RealRunner._partition_actions(actions: list[dict]) -> tuple[list[dict], dict[int, dict]]` — for each action dict (`{"name", "args"}`): resolve effect (external_directory deny counts as deny; shell via `decide_shell`); deny → decision `{"type": "reject", "message": f"Permission denied by rule: {action} {pattern}"}`; allow → `{"type": "approve"}`; ask → index goes to the ask list (action preserved verbatim). Returns `(ask_actions, auto_by_index)`. When `self._permission_rules is None` → `(actions, {})` (legacy behavior).
  - `_emit_all` on `ApprovalRequested`: `self._pending_count = max(1, len(e.actions))` (original count, before filtering); partition; store `self._auto_decisions: dict[int, dict]` and `self._last_ask_actions`; if no ask actions → set `self._auto_resume = [decisions in index order]` and yield nothing for this event; else yield `replace(e, actions=ask_actions)`.
  - `_pump` pause points (updates `__interrupt__` branch and values `interrupted` branch): after emitting, if `getattr(self, "_auto_resume", None)`: take the list, clear it, `async for e in self._pump(Command(resume={"decisions": decisions})): yield e`, then return. (Recursive pump mirrors `resume()`.)
  - `resume(decision)`: build the full ordered decisions list — for each index `0.._pending_count-1`: auto decision if present in `_auto_decisions`, else user's (`approve` → `{"type": "approve"}`, else reject with `decision.reason` or default message). Clear `_auto_decisions` after use. Legacy path (no `_auto_decisions`) unchanged via `_resume_command`.
  - Pump/resume tests observe `Command` inputs by replacing `runner._pump` with a recording async generator in the resume test, and by feeding ApprovalRequested events through `_emit_all` directly in partition tests (no graph needed): construct `RealRunner(model=SimpleNamespace(model_name="m"), sandbox=None, backend=FakeBackend(), build_graph=False, permissions=..., root=Path("/work"))` where `FakeBackend` is a minimal object with `read/write/edit/execute/glob/grep/ls` async no-ops (mirror the fakes in `tests/test_runner_real_interrupt.py`).

- [ ] **Step 1: Write failing tests**

```python
# tests/test_runner_permissions.py
from pathlib import Path
from types import SimpleNamespace
import pytest
from console.permissions import PermissionRule, PermissionRules
from console.runner import RealRunner
from console.events import ApprovalRequested


class FakeBackend:
    async def aread(self, p): return ""
    async def awrite(self, p, c): return SimpleNamespace(error=None)
    async def aedit(self, p, o, n, replace_all=False): return SimpleNamespace(error=None)
    async def aexecute(self, c, timeout=None): return SimpleNamespace(error=None, output="", exit_code=0)
    async def aglob(self, p, path=None): return []
    async def agrep(self, p, path=None): return []
    async def als(self, p): return []


def _runner(rules):
    return RealRunner(SimpleNamespace(model_name="m"), None, FakeBackend(),
                      build_graph=False, permissions=rules, root=Path("/work"))


def _req(actions):
    return ApprovalRequested(interrupt_id="i1", actions=actions, review_configs=[])


@pytest.mark.asyncio
async def test_allow_rule_auto_resumes_without_approval_event():
    r = _runner(PermissionRules([PermissionRule("shell", "git status *", "allow")]))
    events = [e async for e in r._emit_all([
        _req([{"name": "execute", "args": {"command": "git status --short"}}])])]
    assert events == []                       # nothing shown to the user
    assert r._auto_resume == [{"type": "approve"}]


@pytest.mark.asyncio
async def test_deny_rule_auto_rejects_with_reason():
    r = _runner(PermissionRules([PermissionRule("shell", "git push *", "deny")]))
    events = [e async for e in r._emit_all([
        _req([{"name": "execute", "args": {"command": "git push origin main"}}])])]
    assert events == []
    assert r._auto_resume[0]["type"] == "reject"
    assert "git push" in r._auto_resume[0]["message"]


@pytest.mark.asyncio
async def test_mixed_batch_asks_only_for_undetermined_and_merges_on_resume():
    r = _runner(PermissionRules([PermissionRule("shell", "git status *", "allow")]))
    out = [e async for e in r._emit_all([_req([
        {"name": "execute", "args": {"command": "git status"}},
        {"name": "execute", "args": {"command": "make coffee"}},
    ])])]
    assert len(out) == 1 and isinstance(out[0], ApprovalRequested)
    assert out[0].actions == [{"name": "execute", "args": {"command": "make coffee"}}]
    assert r._pending_count == 2
    seen = {}
    async def fake_pump(command):
        seen["command"] = command
        if False:
            yield
    r._pump = fake_pump
    from console.runner import ApprovalDecision
    [e async for e in r.resume(ApprovalDecision(approve=True))]
    assert seen["command"].resume["decisions"] == [
        {"type": "approve"}, {"type": "approve"}]  # auto + user, original order
```

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/test_runner_permissions.py -v`
Expected: FAIL (no partition/auto-resume; `always` field missing is fine here).

- [ ] **Step 3: Implement** per Interfaces. Note `_emit_all` is an async generator — partitioning there keeps both pump pause points (updates + values) consistent.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_runner_permissions.py tests/test_runner_real_interrupt.py tests/test_runner_scripted.py -q`
Expected: PASS (legacy no-permissions behavior unchanged).

- [ ] **Step 5: Commit**

```bash
git add console/runner.py tests/test_runner_permissions.py
git commit -m "feat(console): rule-driven interrupt pre-resolution (allow auto-resume, deny auto-reject, ask subset)"
```

---

### Task 5: Approval card “Allow always” + save/reload plumbing

**Files:**
- Modify: `console/widgets/approval.py` (`ApprovalResult.always`, button + `A` binding)
- Modify: `console/controller.py` (`approve(..., always=False)`, `set_permissions`)
- Modify: `console/runner.py` (record last ask actions for pattern saving — expose `last_ask_actions`)
- Modify: `console/app.py` (`work_root` param, `_on_approval_result` save + reload)
- Test: `tests/test_approval_card.py` (append), `tests/test_provider_wiring.py` (append app-level save test)

**Interfaces:**
- Consumes: `proposed_pattern` (Task 1), `store.save_approval/saved_approvals` (Task 2), `load_rules` (Task 1), `runner.set_permissions` (Task 4).
- Produces:
  - `ApprovalResult(approve: bool, reason: str = "", always: bool = False)`.
  - Approval card: `Button("Allow always", id="always")` in the decision bar + binding `("A", "always", "Allow always")` → dismisses `ApprovalResult(True, "", always=True)`. Existing `a`/`d` unchanged.
  - `AgentController.approve(approved, reason="", always=False)` forwards `always` into `ApprovalDecision`; `AgentController.set_permissions(rules)` delegates to `self._runner.set_permissions(rules)` when the runner supports it.
  - `RealRunner` records `self._last_ask_actions` (the ask-subset actions from the last partition; all actions when permissions are None).
  - `OperatorConsole.__init__(..., work_root: Path | None = None)` → `self.work_root = Path(work_root) if work_root else Path.cwd()`.
  - `OperatorConsole._save_always(request: ApprovalRequested) -> None`: for each action in `request.actions`, compute `(action, resource)` via `tool_call_action` + root, `pattern = proposed_pattern(action, resource)`, `store.save_approval(str(self.work_root), action, pattern)` (guarded try/except + notify on failure); then reload: `rules = load_rules(self.work_root, state_dir(), store.saved_approvals(str(self.work_root)))`, `controller.set_permissions(rules)`. No-op when `session_store is None`.
  - App approval-result callback: if `result.always and result.approve` → `_save_always(request)` before/after `controller.approve(...)` (save first, then resume).

- [ ] **Step 1: Write failing tests**

In `tests/test_approval_card.py`, following its existing pilot harness:

```python
@pytest.mark.asyncio
async def test_approval_card_always_key_returns_always_result():
    req = ApprovalRequested("i1", [{"name": "execute", "args": {"command": "git status --short"}}], [])
    class App2(App):
        def on_mount(self): self.push_screen(ApprovalScreen(req), self._got)
        def _got(self, result): self.result = result
    app = App2()
    async with app.run_test() as pilot:
        await pilot.press("A")
        await pilot.pause()
        assert app.result is not None and app.result.approve and app.result.always
```

In `tests/test_provider_wiring.py`:

```python
@pytest.mark.asyncio
async def test_always_saves_rule_and_reloads_runner_permissions(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    captured = {}
    class FakeRunner:
        def set_permissions(self, rules): captured["rules"] = rules
    app = OperatorConsole(lambda t: ScriptedRunner([]), env={},
                          session_store=store, work_root=tmp_path)
    app.controller._runner = FakeRunner()
    req = ApprovalRequested("i1", [{"name": "execute", "args": {"command": "git status --short"}}], [])
    app._save_always(req)
    saved = store.saved_approvals(str(tmp_path))
    assert [(r.action, r.resource) for r in saved] == [("shell", "git status *")]
    assert captured["rules"].decide("shell", "git status --short") == "allow"
    store.close()
```

(Adjust imports to each file's existing ones.)

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/test_approval_card.py tests/test_provider_wiring.py -q`
Expected: FAIL (no `always`).

- [ ] **Step 3: Implement** per Interfaces. `state_dir` import: `from console.session_store import state_dir` (already used in `__main__`).

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_approval_card.py tests/test_provider_wiring.py tests/test_runner_permissions.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add console/widgets/approval.py console/controller.py console/runner.py console/app.py tests/test_approval_card.py tests/test_provider_wiring.py
git commit -m "feat(console): Allow always on approval card — persist pattern as saved approval and reload rules"
```

---

### Task 6: Local backend swap; delete sandbox lifecycle

**Files:**
- Modify: `console/__main__.py` (local creator + `_real_runner` signature, remove lease/sync-back/connect handling, root wiring), `console/app.py` (drop `sync_back` param + `_maybe_sync_back` calls, `sandbox_id` → root label in status writes, remove `action_connect`), `console/widgets/status_bar.py` (`update_status` root slot), `console/commands.py` (remove `connect` entry), `console/preflight.py` (catalog-only checks; keep `check_env` for headless compat but stop using E2B in the app), `console/session_store.py` (stop writing sandbox_id values — column stays)
- Delete: `console/sandbox.py`, `tests/test_sync_back.py`
- Test: `tests/test_local_backend.py` (create); update `tests/test_persistence.py` (delete lease tests), `tests/test_app_smoke.py`/`test_home_switch.py` (remove sync-back assertions if any)

**Interfaces:**
- Consumes: Tasks 1–5 (`load_rules`, `PermissionRules`, `saved_approvals`).
- Produces:
  - `console/__main__._local_backend(root: Path)` → `LocalShellBackend(root_dir=str(root))` (import inside function like other optional deps).
  - `console/__main__._real_runner(task, alias, *, root: Path, holder=None, saver=None, store=None)` — signature replaces `lease=`; body: resolve model (existing store-aware resolve), `backend = _local_backend(root)`, tools/subagents via existing `_headless_tools_and_subagents(base)` with memory/skills pointing at repo-base `AGENTS.md`/`skills/` absolute paths, permissions = `load_rules(root, state_dir(), store.saved_approvals(str(root)) if store else ())` (guarded), `RealRunner(model, None, backend, ..., checkpointer=saver, permissions=permissions, root=root)`.
  - `main()`: `root = (base / "projects" / args.project) if args.project else Path.cwd()`; factory closure passes `root=root`; `OperatorConsole(..., work_root=root, ...)` and **no** `sync_back=` kwarg; finally block: only `store.close()` (no pause/sync-back).
  - Deleted symbols: `_default_sandbox_creator`, `_sandbox_sync_back`, `_SandboxLease`, `console/sandbox.py` (whole module), `SandboxSetupError`, `OperatorConsole.sync_back`/`_maybe_sync_back`, `action_connect`, `connect` CommandInfo + `ctrl+g` binding, E2B entries from `_recompute_preflight` (checks = `check_models(...)` only).
  - `StatusBar.update_status(status, model, root_label, done, total, ...)` renders `root: <label>` (`~`-shortened by caller); `AgentStarted.sandbox_id` is ignored (runner passes `sandbox_id=None` — change `_run_turn` to not read it).

- [ ] **Step 1: Write failing tests**

```python
# tests/test_local_backend.py
import pytest
from console.__main__ import _local_backend


@pytest.mark.asyncio
async def test_local_backend_writes_to_host_root(tmp_path):
    backend = _local_backend(tmp_path)
    result = await backend.awrite("hello.py", "print('hi')\n")
    assert getattr(result, "error", None) is None
    assert (tmp_path / "hello.py").read_text() == "print('hi')\n"
    out = await backend.aexecute("python3 hello.py")
    assert "hi" in (getattr(out, "output", "") or "")
```

Plus update `tests/test_persistence.py::test_real_runner_uses_holder_thread_and_saver` to the new signature (pass `root=tmp_path`, seed store as today, assert captured runner kwargs include `permissions` and backend root): adapt its FakeRunner capture accordingly.

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/test_local_backend.py -q`
Expected: FAIL (no `_local_backend`).

- [ ] **Step 3: Implement** per Interfaces. Deletion sweep: after edits, `grep -rn "sandbox\|Sandbox\|sync_back\|E2B" console/ --include="*.py"` must return only the legacy-compat comment in `coding_agent.py` (untouched) — fix every remaining hit in `console/` (session column name `sandbox_id` in SQL is allowed to remain as schema, but stop writing non-None values).

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_local_backend.py tests/test_persistence.py tests/test_app_smoke.py tests/test_home_switch.py tests/test_chat_streaming.py tests/test_provider_wiring.py -q`
Expected: PASS (delete `tests/test_sync_back.py` and lease-specific tests in `test_persistence.py` — `test_pause_and_close_pauses_not_kills` and `_fake_e2b_modules` helpers — as part of this step; grep tests for `SandboxLease|sync_back|E2B` and migrate/delete each hit).

- [ ] **Step 5: Commit**

```bash
git add console/__main__.py console/app.py console/widgets/status_bar.py console/commands.py console/preflight.py console/session_store.py console/runner.py tests/test_local_backend.py tests/test_persistence.py tests/test_app_smoke.py tests/test_home_switch.py tests/test_chat_streaming.py tests/test_provider_wiring.py
git rm -q console/sandbox.py tests/test_sync_back.py
git commit -m "feat(console): local LocalShellBackend execution; delete E2B sandbox lifecycle (lease, upload, sync-back, connect)"
```

---

### Task 7: Docs + full verification

**Files:**
- Modify: `README.md`, `.env.example`
- Test: full suite

**Interfaces:**
- Consumes: Tasks 1–6. Produces: documentation only.

- [ ] **Step 1: Docs**

`README.md`: replace sandbox-lifecycle/sync-back passages with a “Local execution & permissions” section (host execution, rules files + precedence, defaults, approval card incl. Allow always, external-directory); remove `E2B_API_KEY` from setup/config tables; update architecture diagram labels (sandbox → local backend). Keep `tests/test_readme.py` green (its banned-stale-string guards must still pass — check its list and avoid those phrases).

`.env.example`: remove the `E2B_API_KEY` block; add a comment that local mode needs no sandbox key and permissions live in `permissions.jsonc` (global + repo).

- [ ] **Step 2: Full verification**

Run: `uv run pytest -q`
Expected: PASS (entire suite).
Run: `git diff --stat HEAD~6..HEAD` review each modified file end-to-end; confirm no key logging, no `console/` import of e2b, `/quit` + `/provider` unaffected.

- [ ] **Step 3: Operator live smoke (manual, reported not automated)**

1. `uv run python -m console --demo` — launches, no sandbox.
2. In a scratch repo: `/provider` connect Nebius → run a task that writes a file → file lands on disk, diff renders inline, approval card appears for `ask` shell calls.
3. Add a repo `permissions.jsonc` denying `shell rm *` → matching command is refused with a rule error in-chat.

- [ ] **Step 4: Commit**

```bash
git add README.md .env.example
git commit -m "docs: local execution + permissions model (remove sandbox/E2B setup)"
```

---

## Self-review notes (coverage)

- Spec §3.1 backend/root/deletions → Task 6; §3.2 engine → Task 1; §3.3 enforcement layers → Tasks 3–4; §3.4 saved approvals → Tasks 2+5; §3.5 UI touches → Tasks 5–6; §5 error handling → Tasks 1/3/4/5 guards; §6 testing → per-task tests + Task 7 full run. §4 out-of-scope items are exclusions, no task implements them.
- No placeholders: every task carries concrete test code and implementation signatures; deletion tasks name exact symbols/files.
- Type consistency: `PermissionRule`, `PermissionRules.decide/decide_shell/decide_path`, `load_rules(root, home, saved)`, `tool_call_action`, `proposed_pattern`, `PermissionMiddleware(rules, root)`, `RealRunner(permissions=, root=)`, `set_permissions`, `ApprovalDecision.always`, `ApprovalResult.always`, `save_approval/saved_approvals`, `_local_backend(root)`, `_real_runner(root=...)`, `work_root` — identical across tasks.
