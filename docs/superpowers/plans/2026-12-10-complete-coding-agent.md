# Complete Coding Agent (P0–P5) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Evolve the merged headless+TUI coding agent into one spine-based runtime with a sync guard, typed settings, persistent resumable runs (journal + SQLite checkpointer + retries), policy-driven tools incl. MCP, RepoMap context, selective sync-back with rollback and host-side git, and installable packaging — in phases P0–P5.

**Architecture:** Promote the console's existing agent layer (`AgentEvent`, `SessionRunner`, `RealRunner`, `AgentController`) into the single runtime spine in `console/`: `Settings` (pydantic-settings + `agent.yaml`) → `SandboxLease` (E2B create-once/reconnect/snapshot/kill) → `make_real_runner_factory` (`RunRequest → RealRunner` with policy-derived `interrupt_on` and a persistent checkpointer) → `AgentEvent` stream journalled per run → two skins (Textual panes; Rich headless display in `console/headless.py`). `coding_agent.py` becomes a thin shim preserving its CLI surface. File sync lives once in `console/sync.py` with a traversal guard; sync-back is selective (host-hash conflicts refused, secrets blocked).

**Tech Stack:** Python 3.11, Textual 8.2.8, deepagents 0.6.12, langchain-core/openai, langchain-e2b/e2b, pydantic-settings, tenacity, langgraph-checkpoint-sqlite + aiosqlite, langchain-mcp-adapters, Rich, pytest + pytest-asyncio.

**Spec:** `docs/superpowers/specs/2026-12-10-complete-coding-agent-design.md`

> **Scope note (writing-plans scope check):** the skill normally splits multi-subsystem specs into one plan per subsystem. Per explicit user request this is a *single* plan covering P0–P5. Phase boundaries are hard gates: every phase ends green and testable, and execution may stop at any phase boundary. Tasks are ordered so later phases consume earlier interfaces exactly as named in each task's **Produces** block.

## Global Constraints

- **E2B only.** No local-exec sandbox option. Keys + host tools stay on host; only file/exec crosses into the sandbox.
- **Current providers only.** The Nebius OpenAI-compatible catalog (5 aliases in `console/models.py`) is the model registry for both skins. No new providers.
- **Headless CLI surface preserved:** `uv run python coding_agent.py "task"` keeps working (internals may be rewritten — spec G1).
- UI layer (`console/widgets/**`, `console/app.py`) must NOT import `langchain`, `deepagents`, or `e2b`. `console/models.py` stays dependency-free (stdlib only).
- Agent layer (`console/runner.py`, `console/controller.py`, `console/tools*.py`, `console/lease.py`, `console/sync.py`, `console/settings.py`, `console/journal.py`, `console/runs.py`, `console/repomap.py`, `console/headless.py`, `console/spine.py`) must NOT import `textual`.
- MCP stdio servers are explicit `agent.yaml` opt-in only (spec G3); MCP tools default `gated` unless listed in that server's `readonly_tools`.
- Embeddings are out of scope (spec G4). RepoMap is AST/grep-based.
- Approval gating is policy-derived (`safe`/`gated` tool tags), never a hardcoded tool-name set after Task 13.
- Diff/sync failures are non-fatal to the run: log/skip with a reported reason, never raise out of a run loop.
- Every state rendered must include a text label; color is never the only signal.
- Python `>=3.11`. Dependency additions go through `uv` (`uv add …`), updating `pyproject.toml` + `uv.lock`, in the task that needs them.
- **Pre-existing dirty files are user work:** the working tree starts with uncommitted changes to `coding_agent.py`, `opencode.json`, and untracked `.DS_Store`. Until Task 8 replaces `coding_agent.py`, NO task may stage or modify those files except the exact hunks its steps name (`load_subagents` guard in Task 3). Stage only files named in each task's commit step; never `git add .`.
- Console defaults already in-tree and to preserve: `load_dotenv(find_dotenv(usecwd=True))` before `discover()` in `console/__main__.main()`; sentinel first-run plumbing; cancel lands `IDLE` (no synthetic `AgentError`); `_resume_command(approve, reason, count)` multi-decision shape.

---

## File Structure (locked before tasks)

```
console/
  __init__.py            (exists)
  events.py              (exists; Task 9 adds AgentError.kind/guidance)
  render.py              (exists)
  models.py              (exists, dependency-free Nebius catalog)
  settings.py            NEW  # pydantic Settings + agent.yaml + .env.example generator
  sync.py                NEW  # guards, upload/download, hashes, selective sync-back, snapshots, secret scan
  subagents.py           NEW  # validated subagent loader (raises on unknown tools)
  tools_local.py         NEW  # web_search + remember host tools (moved out of coding_agent.py)
  tools.py               NEW  # ToolEntry/policy + ToolProvider protocol + LocalToolsProvider
  tools_mcp.py           NEW  # McpToolsProvider (langchain-mcp-adapters, lazy)
  lease.py               NEW  # SandboxLease (moved/generalized from __main__._SandboxLease)
  errors.py              NEW  # exception classification -> AgentError kind/guidance
  journal.py             NEW  # JSONL AgentEvent writer/reader (replay)
  runs.py                NEW  # RunRecord + JSON registry file (runs_dir/runs.json)
  repomap.py             NEW  # budgeted AST/grep repository map
  hostgit.py             NEW  # host-side branch/commit after sync-back
  spine.py               NEW  # RunRequest + make_real_runner_factory (shared by both skins)
  headless.py            NEW  # RichEventDisplay + run_task pump (headless skin)
  diff_backend.py        (exists)
  runner.py              (exists; Tasks 9/10/13/20 modify: taxonomy, retry, sqlite checkpointer, policy interrupt_on, edit decisions)
  controller.py          (exists; Tasks 9/10 modify: factory errors already wrapped; RunRequest factory + journaling + resume)
  commands.py            (exists; Task 10 adds resume, Task 18 rollback kinds)
  preflight.py           (exists; Task 7 adopts Settings-backed checks)
  sandbox.py             (exists; Task 1 turns into re-export shim, Task 5 deletes it)
  app.py                 (exists; Tasks 10/19/20 modify: resume dispatch, review screen wiring, approval edit)
  widgets/
    approval.py          (exists; Task 19 previews already in; Task 20 adds edit UI)
    review.py            NEW  # selective sync-back review screen (Task 19)
    model_select.py      (exists)
    ...others            (exist)
  console.tcss / theme.tcss (exist; Task 19 appends review styles)
  __main__.py            (exists; Tasks 5/6/10/22 modify: lease module, spine factory, --resume/--headless, sentinel preserved)
coding_agent.py          (REWRITTEN as shim in Task 8; preserved until then)
agent.yaml.example       NEW  (Task 2)
.env.example             NEW  (Task 2, generated)
tests/
  test_sync.py (T1)  test_settings.py (T2)  test_subagents.py (T3)  test_dep_hygiene.py (T4)
  test_lease.py (T5)  test_tools_local.py (T6)  test_journal.py (T7)  test_headless.py (T8)
  test_errors.py (T9)  test_runs.py (T10)  test_resume.py (T10/T11)  test_tools.py (T13)
  test_tools_mcp.py (T14)  test_repomap.py (T15)  test_sync_back.py (T17)  test_rollback.py (T18)
  test_hostgit.py (T21)  test_packaging.py (T22)
  existing suites keep passing (env fixtures updated in Tasks 7/10 where noted)
```

**Phase gate rule:** finish each phase with `uv run pytest -q` green before starting the next. The live-E2B smoke (`uv run python -m console "Write tests for main.py"`) is a human gate before Task 8 rewrites `coding_agent.py`; everything else is offline-testable.

---

## P0 — Guardrails

### Task 1: Shared sync module with traversal guard

**Files:**
- Create: `console/sync.py`
- Modify: `console/sandbox.py` (becomes a re-export shim over `sync.py`)
- Test: `tests/test_sync.py`

**Interfaces:**
- Produces:
  - `IGNORE_DIRS: set[str]`, `should_skip(rel: Path) -> bool`
  - `safe_local_path(projects_dir: Path, remote_path: str, remote_root: str) -> Path | None` — resolves the target, returns `None` when the resolved path escapes `projects_dir` or any component is a symlink.
  - `collect_upload_files(projects_dir: Path, remote_root: str) -> list[tuple[str, bytes]]`
  - `list_remote_files(sandbox, remote_root: str) -> list[str]` — via `sandbox.commands.run("find …")`, `.pyc` excluded.
  - `download_project(backend, sandbox, projects_dir: Path, remote_root: str, include: set[str] | None = None) -> DownloadResult` with `@dataclass DownloadResult: written: list[str]; skipped: list[tuple[str, str]]` (skip reasons: `"traversal"`, `"cache"`, `"excluded"`). `include=None` means all safe files.
  - `upload_config(backend, sandbox, base: Path, remote: str = "/home/user") -> None` and `upload_project(backend, sandbox, projects_dir: Path, remote: str = "/home/user/projects") -> None` — moved here verbatim in behavior from `console/sandbox.py`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_sync.py
from pathlib import Path
from console.sync import collect_upload_files, download_project, safe_local_path, should_skip


def test_should_skip_caches_and_dotfiles():
    assert should_skip(Path(".pytest_cache/x.py"))
    assert should_skip(Path("pkg/.env"))
    assert should_skip(Path("node_modules/a.js"))
    assert not should_skip(Path("pkg/main.py"))


def test_safe_local_path_rejects_escape_and_symlink(tmp_path):
    root = tmp_path / "projects"
    root.mkdir()
    assert safe_local_path(root, "/home/user/projects/a/b.py", "/home/user/projects") == root / "a/b.py"
    assert safe_local_path(root, "/home/user/projects/../../etc/passwd", "/home/user/projects") is None
    assert safe_local_path(root, "/etc/passwd", "/home/user/projects") is None
    (root / "real.py").write_text("x")
    (root / "link.py").symlink_to(root / "real.py")
    assert safe_local_path(root, "/home/user/projects/link.py", "/home/user/projects") is None


def test_collect_upload_files_skips_caches(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/main.py").write_text("x=1")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv/lib.py").write_text("y")
    files = collect_upload_files(tmp_path, "/home/user/projects")
    assert files == [("/home/user/projects/pkg/main.py", b"x=1")]


class FakeCmdResult:
    def __init__(self, stdout): self.stdout = stdout


class FakeSandbox:
    def __init__(self, listing): self._listing = listing; self.commands = self
    def run(self, _cmd): return FakeCmdResult(self._listing)


class FakeDownload:
    def __init__(self, path, content): self.path = path; self.content = content


class FakeBackend:
    def __init__(self, files): self.files = files
    def download_files(self, paths): return [FakeDownload(p, self.files[p]) for p in paths]


def test_download_project_guards_traversal_and_caches(tmp_path):
    remote = "/home/user/projects"
    backend = FakeBackend({
        f"{remote}/ok.py": b"ok",
        f"{remote}/.pytest_cache/x": b"cache",
    })
    sandbox = FakeSandbox(f"{remote}/ok.py\n{remote}/.pytest_cache/x\n{remote}/../../evil.py\n")
    result = download_project(backend, sandbox, tmp_path, remote)
    assert result.written == ["ok.py"]
    assert (tmp_path / "ok.py").read_bytes() == b"ok"
    reasons = {p: r for p, r in result.skipped}
    assert reasons[".pytest_cache/x"] == "cache"
    assert any(r == "traversal" for r in reasons.values())
    assert not (tmp_path / "evil.py").exists()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_sync.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.sync'`

- [ ] **Step 3: Implement console/sync.py**

```python
# console/sync.py
"""Shared host<->sandbox file sync with path-traversal guard. Agent layer: no textual."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

IGNORE_DIRS = {
    ".venv", ".git", "__pycache__", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", "node_modules",
}


def should_skip(rel_path: Path) -> bool:
    return any(p in IGNORE_DIRS or p.startswith(".") for p in rel_path.parts)


def safe_local_path(projects_dir: Path, remote_path: str, remote_root: str) -> Path | None:
    """Map a remote path under remote_root to a local path, or None if unsafe."""
    root = Path(remote_root)
    try:
        rel = Path(remote_path).relative_to(root)
    except ValueError:
        return None
    if should_skip(rel):
        return None
    base = projects_dir.resolve()
    target = (base / rel).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    # Reject symlinked components (resolve() already followed them; a target
    # outside base is caught above, but an in-tree symlink alias is still unsafe).
    cur = base
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            return None
    return target


@dataclass
class DownloadResult:
    written: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)


def collect_upload_files(projects_dir: Path, remote_root: str) -> list[tuple[str, bytes]]:
    files: list[tuple[str, bytes]] = []
    if not projects_dir.exists():
        return files
    for f in sorted(projects_dir.rglob("*")):
        if not f.is_file() or f.is_symlink():
            continue
        rel = f.relative_to(projects_dir)
        if should_skip(rel):
            continue
        files.append((f"{remote_root}/{rel}", f.read_bytes()))
    return files


def list_remote_files(sandbox, remote_root: str) -> list[str]:
    result = sandbox.commands.run(
        f"find {remote_root} -type f ! -name '*.pyc' 2>/dev/null || true"
    )
    return [f.strip() for f in result.stdout.split("\n") if f.strip()]


def download_project(backend, sandbox, projects_dir: Path, remote_root: str,
                     include: set[str] | None = None) -> DownloadResult:
    result = DownloadResult()
    remote_files = list_remote_files(sandbox, remote_root)
    if not remote_files:
        return result
    root = Path(remote_root)
    for r in backend.download_files(remote_files):
        if r.content is None:
            continue
        try:
            rel = str(Path(r.path).relative_to(root))
        except ValueError:
            result.skipped.append((r.path, "traversal"))
            continue
        if include is not None and rel not in include:
            result.skipped.append((rel, "excluded"))
            continue
        local = safe_local_path(projects_dir, r.path, remote_root)
        if local is None:
            reason = "cache" if should_skip(Path(rel)) else "traversal"
            result.skipped.append((rel, reason))
            continue
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(r.content)
        result.written.append(rel)
    return result


def upload_config(backend, sandbox, base: Path, remote: str = "/home/user") -> None:
    files = []
    agents_md = base / "AGENTS.md"
    if agents_md.exists():
        files.append((f"{remote}/AGENTS.md", agents_md.read_bytes()))
    skills = base / "skills"
    if skills.exists():
        for f in sorted(skills.rglob("*")):
            if f.is_file() and not f.is_symlink():
                files.append((f"{remote}/{f.relative_to(base)}", f.read_bytes()))
    if files:
        backend.upload_files(files)


def upload_project(backend, sandbox, projects_dir: Path, remote: str = "/home/user/projects") -> None:
    sandbox.commands.run(f"mkdir -p {remote}")
    files = collect_upload_files(projects_dir, remote)
    if files:
        backend.upload_files(files)
```

- [ ] **Step 4: Replace console/sandbox.py with a re-export shim**

```python
# console/sandbox.py  (whole file — deleted in Task 5 after imports migrate)
"""Deprecated shim: sync helpers moved to console.sync (Task 1)."""
from console.sync import upload_config, upload_project

__all__ = ["upload_config", "upload_project"]
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_sync.py tests/test_main_lease.py -v`
Expected: PASS (shim keeps `console/__main__.py` imports working)

- [ ] **Step 6: Commit**

```bash
git add console/sync.py console/sandbox.py tests/test_sync.py
git commit -m "feat(sync): shared sync module with traversal guard"
```

### Task 2: Typed settings (+ .env.example, pydantic-settings direct dep)

**Files:**
- Create: `console/settings.py`, `agent.yaml.example`, `.env.example`
- Modify: `pyproject.toml` (via `uv add pydantic-settings`)
- Test: `tests/test_settings.py`

**Interfaces:**
- Produces:
  - `class Settings(BaseSettings)` fields: `nebius_api_key: str = ""` (env `NEBIUS_API_KEY`), `e2b_api_key: str = ""`, `default_model_alias: str = "deepseek-pro"` (yaml `default_model`), `runs_dir: Path = Path("~/.local/share/coding-agent/runs")` (yaml `runs_dir`), `sandbox_timeout: int = 3600`, `headless_approval: str = "deny"` (yaml `headless_approval`, `"deny"|"prompt"`), `git_after_apply: bool = False`, `mcp_servers: list[dict] = []`, `tool_policy: dict[str, str] = {}` (tool name → `"safe"|"gated"`).
  - `SettingsError(ValueError)`, `settings.require_secrets() -> None` (raises listing ALL missing secret names), `settings.env() -> dict[str, str]` (os.environ copy with resolved secrets injected back), `settings.expanded_runs_dir() -> Path`.
  - `load_settings(cwd: Path | None = None) -> Settings` — loads `.env` via `find_dotenv(usecwd=True)` semantics then `Settings(_env_file=..., _yaml_file=cwd/"agent.yaml" if exists)`. Implementation detail: pydantic-settings yaml source needs `pydantic-settings[yaml]` extra for yaml_file; simpler and dependency-light: read `agent.yaml` with `yaml.safe_load` in `load_settings` and pass values as init kwargs over env-backed defaults. **Lock this in:** `load_settings` does env-first via `Settings()` (env_file=".env" via dotenv already loaded by caller — see code), then overrides with yaml keys present. No yaml-settings source.
  - `generate_env_example() -> str` — one `KEY=` line per field from `model_fields` with env names/comments.
- Consumes: `console/models.py` env names (`NEBIUS_API_KEY`, `E2B_API_KEY`).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_settings.py
import pytest
from console.settings import Settings, SettingsError, generate_env_example, load_settings


def test_settings_read_env_secrets(monkeypatch):
    monkeypatch.setenv("NEBIUS_API_KEY", "nk")
    monkeypatch.setenv("E2B_API_KEY", "ek")
    s = Settings()
    assert s.nebius_api_key == "nk" and s.e2b_api_key == "ek"
    assert s.default_model_alias == "deepseek-pro"
    s.require_secrets()  # no raise


def test_require_secrets_lists_all_missing(monkeypatch):
    monkeypatch.delenv("NEBIUS_API_KEY", raising=False)
    monkeypatch.delenv("E2B_API_KEY", raising=False)
    with pytest.raises(SettingsError) as exc:
        Settings(nebius_api_key="", e2b_api_key="").require_secrets()
    assert "NEBIUS_API_KEY" in str(exc.value) and "E2B_API_KEY" in str(exc.value)


def test_load_settings_yaml_overrides_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("NEBIUS_API_KEY", "nk")
    monkeypatch.setenv("E2B_API_KEY", "ek")
    (tmp_path / "agent.yaml").write_text(
        "default_model: glm-flash\nheadless_approval: prompt\n"
        "mcp_servers:\n  - name: fetch\n    transport: stdio\n    command: uvx\n    args: [mcp-server-fetch]\n    readonly_tools: [fetch]\n"
    )
    s = load_settings(tmp_path)
    assert s.default_model_alias == "glm-flash"
    assert s.headless_approval == "prompt"
    assert s.mcp_servers[0]["name"] == "fetch"


def test_generate_env_example_covers_secret_fields():
    text = generate_env_example()
    assert "NEBIUS_API_KEY=" in text and "E2B_API_KEY=" in text


def test_env_roundtrip_for_model_discover(monkeypatch):
    from console.models import discover
    monkeypatch.setenv("NEBIUS_MODEL", "deepseek-ai/DeepSeek-V4-Pro-0813")
    monkeypatch.setenv("NEBIUS_BASE_URL", "https://api.tokenfactory.uk-south1.nebius.com/v1")
    s = Settings()
    assert "deepseek-pro" in discover(s.env())
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv add pydantic-settings pyyaml && uv run pytest tests/test_settings.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.settings'` (install step runs first per command order)

- [ ] **Step 3: Implement console/settings.py**

```python
# console/settings.py
"""Typed settings: secrets from environment, non-secrets from agent.yaml.

Agent layer: no textual import. The Nebius catalog env keys stay read via
console.models.discover(os.environ-copy); Settings.env() returns that copy
with secrets resolved, so both skins share one settings object.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import yaml
from pydantic import Field
from pydantic_settings import BaseSettings


class SettingsError(ValueError):
    pass


class Settings(BaseSettings):
    nebius_api_key: str = Field(default="", validation_alias="NEBIUS_API_KEY")
    e2b_api_key: str = Field(default="", validation_alias="E2B_API_KEY")
    default_model_alias: str = "deepseek-pro"
    runs_dir: Path = Path("~/.local/share/coding-agent/runs")
    sandbox_timeout: int = 3600
    headless_approval: str = "deny"
    git_after_apply: bool = False
    mcp_servers: list[dict] = Field(default_factory=list)
    tool_policy: dict[str, str] = Field(default_factory=dict)

    def require_secrets(self) -> None:
        missing = []
        if not self.nebius_api_key:
            missing.append("NEBIUS_API_KEY")
        if not self.e2b_api_key:
            missing.append("E2B_API_KEY")
        if missing:
            raise SettingsError(
                "Missing required environment variables: " + ", ".join(missing)
                + " — set them in .env (see .env.example)"
            )

    def env(self) -> dict[str, str]:
        import os
        env = dict(os.environ)
        if self.nebius_api_key:
            env["NEBIUS_API_KEY"] = self.nebius_api_key
        if self.e2b_api_key:
            env["E2B_API_KEY"] = self.e2b_api_key
        return env

    def expanded_runs_dir(self) -> Path:
        return Path(self.runs_dir).expanduser()


_SECRET_FIELDS = {"nebius_api_key": "NEBIUS_API_KEY", "e2b_api_key": "E2B_API_KEY"}


def generate_env_example() -> str:
    lines = ["# Secrets — copy to .env and fill in. Non-secrets live in agent.yaml."]
    for field_name, env_name in _SECRET_FIELDS.items():
        lines.append(f"{env_name}=")
    lines.append("# Model catalog keys (NEBIUS_MODEL / NEBIUS_BASE_URL and per-alias")
    lines.append("# *_MODEL/*_BASE_URL pairs) are read from the environment as-is;")
    lines.append("# see console/models.py for the alias -> env-prefix map.")
    return "\n".join(lines) + "\n"


def load_settings(cwd: Path | None = None) -> Settings:
    from dotenv import find_dotenv, load_dotenv
    dotenv_path = find_dotenv(usecwd=True)
    if dotenv_path:
        load_dotenv(dotenv_path)
    settings = Settings()
    base = cwd or Path.cwd()
    cfg_path = base / "agent.yaml"
    if cfg_path.exists():
        data = yaml.safe_load(cfg_path.read_text()) or {}
        overrides: dict = {}
        if "default_model" in data:
            overrides["default_model_alias"] = data["default_model"]
        for key in ("runs_dir", "sandbox_timeout", "headless_approval",
                    "git_after_apply", "mcp_servers", "tool_policy"):
            if key in data:
                overrides[key] = data[key]
        if overrides:
            settings = settings.model_copy(update=overrides)
    return settings
```

- [ ] **Step 4: Create agent.yaml.example and .env.example**

```yaml
# agent.yaml.example — copy to agent.yaml. Secrets stay in .env.
default_model: deepseek-pro
runs_dir: ~/.local/share/coding-agent/runs
sandbox_timeout: 3600
headless_approval: deny        # deny | prompt  (headless approval behavior)
git_after_apply: false
mcp_servers: []                # explicit opt-in only, e.g.:
#  - name: fetch
#    transport: stdio
#    command: uvx
#    args: [mcp-server-fetch]
#    readonly_tools: [fetch]
tool_policy: {}                # tool_name: safe | gated
```

`.env.example`: write the exact output of `generate_env_example()` (run the function and save it; do not hand-invent differing content).

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_settings.py -v`
Expected: PASS (5 passed)

- [ ] **Step 6: Commit**

```bash
git add console/settings.py agent.yaml.example .env.example pyproject.toml uv.lock tests/test_settings.py
git commit -m "feat(settings): typed settings, agent.yaml keys, env example"
```

---

### Task 3: Subagent validation (+ skill path fix)

**Files:**
- Create: `console/subagents.py`
- Modify: `coding_agent.py` `load_subagents` (delegate; guard unknown tools) — **only this function**, no other hunk; stage with `git add -p` if the working tree has unrelated dirty hunks, otherwise the file hunk for `load_subagents` only.
- Modify: `skills/code-review/SKILL.md`, `skills/code-review/lint_check.py` (docstring path)
- Test: `tests/test_subagents.py`, `tests/test_skill_paths.py`

**Interfaces:**
- Produces: `console.subagents.load_subagents(config_path: Path, available_tools: Mapping[str, object]) -> list[dict]` — same dict shape as today (`name`, `description`, `system_prompt`, optional `model`, optional `tools`); raises `UnknownToolError(ValueError)` naming unknown tools; missing file → `[]`, empty yaml → `[]`.
- Produces: `UnknownToolError` exported from `console.subagents`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_subagents.py
import pytest
from console.subagents import UnknownToolError, load_subagents


def _write(tmp_path, text):
    p = tmp_path / "subagents.yaml"
    p.write_text(text)
    return p


def test_missing_file_returns_empty(tmp_path):
    assert load_subagents(tmp_path / "nope.yaml", {"web_search": object()}) == []


def test_unknown_tool_raises_naming_it(tmp_path):
    p = _write(tmp_path, "r:\n  description: d\n  system_prompt: s\n  tools: [web_search, bogus]\n")
    with pytest.raises(UnknownToolError) as exc:
        load_subagents(p, {"web_search": object()})
    assert "bogus" in str(exc.value)


def test_tools_wired_and_model_passthrough(tmp_path):
    sentinel = object()
    p = _write(tmp_path, "r:\n  description: d\n  system_prompt: s\n  model: glm-flash\n  tools: [web_search]\n")
    subs = load_subagents(p, {"web_search": sentinel})
    assert subs[0]["tools"] == [sentinel] and subs[0]["model"] == "glm-flash"
```

```python
# tests/test_skill_paths.py
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_code_review_skill_uses_uploaded_path():
    skill = (ROOT / "skills/code-review/SKILL.md").read_text()
    doc = (ROOT / "skills/code-review/lint_check.py").read_text()
    assert "/home/user/skills/code-review/lint_check.py" in skill
    assert "python /skills/code-review/lint_check.py" not in skill
    assert "python /home/user/skills/code-review/lint_check.py" in doc
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_subagents.py tests/test_skill_paths.py -v`
Expected: FAIL (`ModuleNotFoundError: console.subagents`; skill path assertions fail)

- [ ] **Step 3: Implement console/subagents.py**

```python
# console/subagents.py
"""Validated subagent loader. Agent layer: no textual import."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import yaml


class UnknownToolError(ValueError):
    pass


def load_subagents(config_path: Path, available_tools: Mapping[str, object]) -> list[dict]:
    if not config_path.exists():
        return []
    config = yaml.safe_load(config_path.read_text())
    if not config:
        return []
    subagents = []
    for name, spec in config.items():
        subagent = {
            "name": name,
            "description": spec["description"],
            "system_prompt": spec["system_prompt"],
        }
        if "model" in spec:
            subagent["model"] = spec["model"]
        if "tools" in spec:
            unknown = [t for t in spec["tools"] if t not in available_tools]
            if unknown:
                raise UnknownToolError(
                    f"subagent '{name}' references unknown tool(s): {', '.join(unknown)}"
                    f" (available: {', '.join(sorted(available_tools))})"
                )
            subagent["tools"] = [available_tools[t] for t in spec["tools"]]
        subagents.append(subagent)
    return subagents
```

- [ ] **Step 4: Delegate coding_agent.load_subagents and fix skill paths**

In `coding_agent.py`, replace the body of `load_subagents` (keep its signature `(config_path: Path) -> list`):

```python
def load_subagents(config_path: Path) -> list:
    """Load subagent definitions from YAML and wire up tools (validated)."""
    from console.subagents import load_subagents as _load
    return _load(config_path, {"web_search": web_search})
```

In `skills/code-review/SKILL.md` replace every `python /skills/code-review/lint_check.py` with `python /home/user/skills/code-review/lint_check.py` and the standalone `` `/skills/code-review/lint_check.py` `` reference likewise. In `skills/code-review/lint_check.py` docstring line 13, replace the same path. (Uploaded location is `/home/user/skills/...` because `REMOTE_CONFIG="/home/user"` and uploads are `<remote>/skills/...`.)

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_subagents.py tests/test_skill_paths.py -v`
Expected: PASS (3 + 1)

- [ ] **Step 6: Commit**

```bash
git add console/subagents.py skills/code-review/SKILL.md skills/code-review/lint_check.py tests/test_subagents.py tests/test_skill_paths.py
git add -p coding_agent.py   # stage ONLY the load_subagents hunk
git commit -m "fix(guardrails): raise on unknown subagent tools; fix code-review skill path"
```

---

### Task 4: Dependency hygiene (textual-dev → dev group)

**Files:**
- Modify: `pyproject.toml`, `uv.lock` (via `uv`)
- Test: `tests/test_dep_hygiene.py`

**Interfaces:**
- Produces: `textual` stays a runtime dependency; `textual-dev` only under `[dependency-groups].dev`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_dep_hygiene.py
import tomllib
from pathlib import Path


def test_textual_dev_is_dev_only():
    data = tomllib.loads(Path("pyproject.toml").read_text())
    runtime = data["project"]["dependencies"]
    dev = data["dependency-groups"]["dev"]
    assert any(d.startswith("textual>=") or d.startswith("textual==") for d in runtime)
    assert not any(d.startswith("textual-dev") for d in runtime)
    assert any(d.startswith("textual-dev") for d in dev)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_dep_hygiene.py -v`
Expected: FAIL (`textual-dev` currently in runtime dependencies)

- [ ] **Step 3: Move the dependency**

Run: `uv remove textual-dev && uv add --dev textual-dev`
Expected: `pyproject.toml` runtime deps no longer list `textual-dev`; dev group gains it; `uv.lock` updated. Verify the resulting `[dependency-groups]` section still contains `pytest` and `pytest-asyncio`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_dep_hygiene.py -v && uv run python -c "import textual; print(textual.__version__)"`
Expected: PASS + version printed

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml uv.lock tests/test_dep_hygiene.py
git commit -m "chore(deps): move textual-dev to dev group"
```

**Phase 0 gate:** `uv run pytest -q` green (143 prior + new P0 tests).

---

## P1 — Spine consolidation

### Task 5: SandboxLease module (generalized from `__main__._SandboxLease`)

**Files:**
- Create: `console/lease.py`
- Modify: `console/__main__.py` (import lease from `console.lease`; keep `_SandboxLease` name importable for existing tests via `from console.lease import SandboxLease as _SandboxLease`)
- Delete: `console/sandbox.py` (after migrating `console/__main__.py` imports to `console.sync`)
- Test: `tests/test_lease.py`

**Interfaces:**
- Produces:
  - `class SandboxLease:` `__init__(self, creator: Callable[[], tuple[object, object]], *, remote_root: str = "/home/user/projects")`
  - `get_or_create() -> tuple[sandbox, backend]` — creator called once, pair cached.
  - `ensure_alive(restore_snapshot: Path | None = None) -> tuple[sandbox, backend]` — pings `sandbox.commands.run("true")`; on exception recreates via creator and, if `restore_snapshot` is an existing dir, uploads its files (`sync.collect_upload_files(restore_snapshot, remote_root)` → `backend.upload_files`), then returns pair.
  - `snapshot_now(dest: Path) -> list[str]` — `sync.download_project(backend, sandbox, dest, remote_root)` after `get_or_create()`; returns `written`.
  - `sandbox_id -> str | None` property; `close() -> None` — clears cache, best-effort `sandbox.kill()`, logs warning on failure.
  - `default_creator(base: Path, projects_dir: Path, timeout: int = 3600) -> Callable[[], tuple]` — lazy e2b/langchain_e2b imports inside the returned creator; creator does `Sandbox.create(timeout=…)`, `E2BBackend(sandbox=…, workdir=remote)`, `sync.upload_config`, `sync.upload_project`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_lease.py
import pytest
from console.lease import SandboxLease


class FakeSandbox:
    def __init__(self, sid, fail=False):
        self.sandbox_id = sid; self.killed = False; self._fail = fail
        self.commands = self
    def run(self, _cmd):
        if self._fail: raise RuntimeError("dead")
        return object()
    def kill(self): self.killed = True


class FakeBackend:
    def __init__(self): self.uploads = []
    def upload_files(self, files): self.uploads.append(files)
    def download_files(self, paths): return []


def test_get_or_create_cached_and_close_kills_once():
    calls = []
    def creator():
        calls.append(1)
        return FakeSandbox(f"sb-{len(calls)}"), FakeBackend()
    lease = SandboxLease(creator)
    first = lease.get_or_create()
    assert lease.get_or_create() is first and len(calls) == 1
    assert lease.sandbox_id == "sb-1"
    lease.close()
    assert first[0].killed is True and lease.sandbox_id is None
    lease.close()  # idempotent


def test_ensure_alive_recreates_dead_sandbox_with_snapshot(tmp_path):
    made = []
    def creator():
        sb = FakeSandbox(f"sb-{len(made)+1}", fail=(len(made) == 0))
        made.append(sb)
        return sb, FakeBackend()
    lease = SandboxLease(creator)
    snap = tmp_path / "snap"; snap.mkdir()
    (snap / "restored.py").write_text("x=1")
    sandbox, backend = lease.ensure_alive(restore_snapshot=snap)
    assert sandbox.sandbox_id == "sb-2"
    flat = [f for batch in backend.uploads for f in batch]
    assert ("/home/user/projects/restored.py", b"x=1") in flat
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_lease.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.lease'`

- [ ] **Step 3: Implement console/lease.py**

```python
# console/lease.py
"""E2B sandbox lease: create-once, reconnect/snapshot/restore, kill-on-close."""
from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from console import sync

REMOTE_CONFIG = "/home/user"
REMOTE_HOME = f"{REMOTE_CONFIG}/projects"


class SandboxLease:
    def __init__(self, creator: Callable[[], tuple[object, object]], *,
                 remote_root: str = REMOTE_HOME):
        self._creator = creator
        self._remote_root = remote_root
        self._sandbox = None
        self._backend = None
        self._pair = None

    @property
    def sandbox(self):
        return self._sandbox

    @property
    def backend(self):
        return self._backend

    @property
    def sandbox_id(self) -> str | None:
        return getattr(self._sandbox, "sandbox_id", None)

    def get_or_create(self):
        if self._pair is None:
            self._sandbox, self._backend = self._creator()
            self._pair = (self._sandbox, self._backend)
        return self._pair

    def ensure_alive(self, restore_snapshot: Path | None = None):
        sandbox, backend = self.get_or_create()
        try:
            sandbox.commands.run("true")
            return sandbox, backend
        except Exception as exc:  # noqa: BLE001 - dead sandbox: recreate below
            logging.warning("sandbox %s unresponsive (%s); recreating", self.sandbox_id, exc)
        self._sandbox = self._backend = self._pair = None
        sandbox, backend = self.get_or_create()
        if restore_snapshot is not None and Path(restore_snapshot).exists():
            files = sync.collect_upload_files(Path(restore_snapshot), self._remote_root)
            if files:
                backend.upload_files(files)
        return sandbox, backend

    def snapshot_now(self, dest: Path) -> list[str]:
        sandbox, backend = self.get_or_create()
        return sync.download_project(backend, sandbox, Path(dest), self._remote_root).written

    def close(self) -> None:
        sandbox = self._sandbox
        self._sandbox = self._backend = self._pair = None
        if sandbox is not None:
            try:
                sandbox.kill()
            except Exception as exc:  # noqa: BLE001 - best-effort cleanup
                logging.warning("Failed to kill sandbox on exit: %s", exc)


def default_creator(base: Path, projects_dir: Path, timeout: int = 3600):
    def create():
        from e2b import Sandbox as E2BSandbox
        from langchain_e2b import E2BSandbox as E2BBackend
        sandbox = E2BSandbox.create(timeout=timeout)
        backend = E2BBackend(sandbox=sandbox, workdir=REMOTE_HOME)
        sync.upload_config(backend, sandbox, base, remote=REMOTE_CONFIG)
        sync.upload_project(backend, sandbox, projects_dir, remote=REMOTE_HOME)
        return sandbox, backend
    return create
```

- [ ] **Step 4: Migrate __main__ to console.lease; delete sandbox.py**

In `console/__main__.py`: delete the local `_SandboxLease` class and `_default_sandbox_creator`; add `from console.lease import SandboxLease, default_creator, REMOTE_CONFIG, REMOTE_HOME` and keep `from console.lease import SandboxLease as _SandboxLease` (existing `tests/test_main_lease.py` imports it). Construct the lease as `lease = SandboxLease(default_creator(base, base / "projects", timeout=settings.sandbox_timeout))` — at this task `settings` is not yet wired in `__main__` (Task 6), so use `timeout=3600` literally here and let Task 6 switch to `Settings`. Ensure `import console.__main__` still loads no `e2b`/`langchain_e2b`/`coding_agent` (existing laziness test must pass). Then `git rm console/sandbox.py` after `grep -rn "console.sandbox\|from console import sandbox" console tests` returns no hits outside `console/lease.py` docstrings.

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_lease.py tests/test_main_lease.py tests/test_sync.py -v`
Expected: PASS (all)

- [ ] **Step 6: Commit**

```bash
git add console/lease.py console/__main__.py tests/test_lease.py
git rm console/sandbox.py
git commit -m "refactor(lease): SandboxLease module with reconnect/snapshot; drop sandbox.py"
```

---

### Task 6: Host tools module + spine factory; RealRunner new params

**Files:**
- Create: `console/tools_local.py`, `console/spine.py`
- Modify: `console/runner.py` (`RealRunner.__init__` gains `checkpointer=None, interrupt_on=None, system_prompt=None`), `console/__main__.py` (factory via spine; drop `_headless_tools_and_subagents` + `coding_agent` import)
- Test: `tests/test_tools_local.py`, `tests/test_spine.py`

**Interfaces:**
- Produces:
  - `tools_local.web_search` — the existing `@tool` (DuckDuckGo) moved verbatim from `coding_agent.py:182-209`.
  - `spine.RunRequest`: `@dataclass(task: str, run_id: str, model_alias: str | None = None, resume_only: bool = False)`.
  - `spine.make_real_runner_factory(settings: Settings, lease: SandboxLease, selection: ModelSelection | None = None, *, base: Path) -> Callable[[RunRequest | str], RealRunner]` — resolves alias (`request.model_alias` → `selection.alias` → `settings.default_model_alias`), builds model via `build_chat_model(resolve(alias, settings.env()), settings.env())`, gets `(sandbox, backend)` from `lease.get_or_create()` (or `ensure_alive` when `request.resume_only`), tools `[tools_local.web_search]`, subagents via `console.subagents.load_subagents(base/"subagents.yaml", {"web_search": web_search})`, returns `RealRunner(model, sandbox, backend, memory=[…], skills=[…], tools=…, subagents=…, session_id=request.run_id)` and sets `runner._task = request.task`. Accepts plain `str` (treated as task with generated run_id `uuid4().hex[:12]`) for transition compatibility until Task 10.
  - `RealRunner.__init__(…, checkpointer=None, interrupt_on=None, system_prompt=None)`: `checkpointer` defaults to `InMemorySaver()`; `interrupt_on` defaults to `GATED_TOOLS`; `system_prompt` passed to `create_deep_agent` only when not `None`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_tools_local.py
from console.tools_local import web_search


def test_web_search_empty_query_errors_without_network():
    assert web_search.invoke({"query": "  "}) == {"error": "Empty query"}
```

```python
# tests/test_spine.py
from pathlib import Path
from console.lease import SandboxLease
from console.models import ModelSelection
from console.settings import Settings
from console.spine import RunRequest, make_real_runner_factory


class FakeSandbox:
    sandbox_id = "sb-test"
    class commands:
        @staticmethod
        def run(_cmd): return object()
    def kill(self): pass


class FakeBackend:
    def upload_files(self, files): pass


def _settings(tmp_path):
    return Settings(nebius_api_key="k", e2b_api_key="e",
                    runs_dir=tmp_path / "runs")


def test_factory_builds_runner_offline(tmp_path, monkeypatch):
    import console.runner as runner_mod
    captured = {}
    def fake_create_deep_agent(**kw):
        captured.update(kw)
        class G: pass
        return G()
    monkeypatch.setattr("deepagents.create_deep_agent", fake_create_deep_agent)
    env = {"NEBIUS_MODEL": "deepseek-ai/DeepSeek-V4-Pro-0813",
           "NEBIUS_BASE_URL": "https://api.tokenfactory.uk-south1.nebius.com/v1"}
    monkeypatch.setenv("NEBIUS_MODEL", env["NEBIUS_MODEL"])
    monkeypatch.setenv("NEBIUS_BASE_URL", env["NEBIUS_BASE_URL"])
    lease = SandboxLease(lambda: (FakeSandbox(), FakeBackend()))
    factory = make_real_runner_factory(_settings(tmp_path), lease,
                                       ModelSelection("deepseek-pro"),
                                       base=Path(__file__).resolve().parent.parent)
    runner = factory(RunRequest(task="do it", run_id="run-1"))
    assert runner._task == "do it"
    assert captured["model"].model_name == "deepseek-ai/DeepSeek-V4-Pro-0813"
    assert captured["checkpointer"] is not None
    assert captured["interrupt_on"] == {"execute": True, "write_file": True, "edit_file": True}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_tools_local.py tests/test_spine.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.tools_local'`

- [ ] **Step 3: Create tools_local.py (web_search) and spine.py; extend RealRunner**

`console/tools_local.py`: move `web_search` verbatim from `coding_agent.py` (keep `@tool`, docstring, `DuckDuckGoSearchAPIWrapper` lazy usage as-is). Do **not** delete it from `coding_agent.py` yet (Task 8 shim re-imports it from here).

`console/runner.py` `RealRunner.__init__` signature becomes:

```python
def __init__(self, model, sandbox, backend, *, memory=None, skills=None,
             tools=None, subagents=None, session_id: str = "session", build_graph: bool = True,
             checkpointer=None, interrupt_on=None, system_prompt=None):
    ...
    if build_graph:
        kwargs = dict(model=model, memory=memory, skills=skills, tools=tools or [],
                      subagents=subagents or [], backend=self.backend,
                      interrupt_on=interrupt_on if interrupt_on is not None else GATED_TOOLS,
                      checkpointer=checkpointer if checkpointer is not None else InMemorySaver())
        if system_prompt is not None:
            kwargs["system_prompt"] = system_prompt
        self._graph = create_deep_agent(**kwargs)
```

`console/spine.py`:

```python
"""Shared runner factory used by both skins. Agent layer: no textual."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from console import tools_local
from console.lease import REMOTE_CONFIG, REMOTE_HOME, SandboxLease
from console.models import ModelSelection, resolve
from console.runner import RealRunner, build_chat_model
from console.settings import Settings
from console.subagents import load_subagents

BASE = Path(__file__).resolve().parent.parent


@dataclass
class RunRequest:
    task: str
    run_id: str
    model_alias: str | None = None
    resume_only: bool = False


def make_real_runner_factory(settings: Settings, lease: SandboxLease,
                             selection: ModelSelection | None = None,
                             *, base: Path = BASE):
    def factory(request: RunRequest | str) -> RealRunner:
        if isinstance(request, str):
            request = RunRequest(task=request, run_id=uuid.uuid4().hex[:12])
        alias = (request.model_alias or (selection.alias if selection else None)
                 or settings.default_model_alias)
        env = settings.env()
        model = build_chat_model(resolve(alias, env), env)
        if request.resume_only:
            sandbox, backend = lease.ensure_alive()
        else:
            sandbox, backend = lease.get_or_create()
        subagents = load_subagents(base / "subagents.yaml",
                                   {"web_search": tools_local.web_search})
        runner = RealRunner(
            model, sandbox, backend,
            memory=[f"{REMOTE_CONFIG}/AGENTS.md"],
            skills=[f"{REMOTE_CONFIG}/skills/"],
            tools=[tools_local.web_search],
            subagents=subagents,
            session_id=request.run_id,
        )
        runner._task = request.task
        return runner
    return factory
```

- [ ] **Step 4: Rewire __main__ factory through spine**

In `console/__main__.py`: delete `_headless_tools_and_subagents` and the old `_real_runner` body. `main()` keeps dotenv-first + sentinel logic, then:

```python
settings = load_settings()
lease = SandboxLease(default_creator(base, base / "projects", timeout=settings.sandbox_timeout))
spine_factory = make_real_runner_factory(settings, lease, selection, base=base)
if args.demo:
    factory = _demo_factory
else:
    def factory(task: str, _f=spine_factory):
        return _f(RunRequest(task=task, run_id=uuid.uuid4().hex[:12]))
```

(`RunRequest` migration completes in Task 10; the str-compat shim in `spine.factory` covers interim callers.) Preserve `first_run=` and `initial_task=` kwargs and `lease.close()` in `finally`.

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_tools_local.py tests/test_spine.py tests/test_main_lease.py tests/test_runner_real_interrupt.py -v`
Expected: PASS (all; laziness test in `test_main_lease.py` still green — `coding_agent` no longer imported by `__main__` at all)

- [ ] **Step 6: Commit**

```bash
git add console/tools_local.py console/spine.py console/runner.py console/__main__.py tests/test_tools_local.py tests/test_spine.py
git commit -m "feat(spine): shared runner factory + host tools module; RealRunner params"
```

---

### Task 7: Run journal (JSONL write/replay)

**Files:**
- Create: `console/journal.py`
- Test: `tests/test_journal.py`

**Interfaces:**
- Produces:
  - `event_to_dict(event: AgentEvent) -> dict` — `{"type": type(event).__name__, **asdict(event)}`.
  - `dict_to_event(data: dict) -> AgentEvent` — inverse via a type map over all event classes in `console.events`.
  - `class JournalWriter:` `__init__(self, path: Path)` (creates parent dirs), `write(self, event: AgentEvent) -> None` (append one JSON line, flush), `close(self) -> None`, context-manager support.
  - `read_events(path: Path) -> list[AgentEvent]`.
  - `replay(path: Path) -> AgentController` — builds `AgentController(lambda req: ScriptedRunner([]))`, applies every journaled event via `_apply`, returns it (status/todos/last_error reconstructed).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_journal.py
from console.events import AgentError, AgentFinished, AgentStarted, Message, PlanUpdated
from console.journal import JournalWriter, read_events, replay


def test_journal_roundtrip_and_replay(tmp_path):
    path = tmp_path / "run-1" / "journal.jsonl"
    events = [
        AgentStarted("run-1", "task", "m", "sb-1"),
        PlanUpdated([{"content": "step", "status": "in_progress"}]),
        Message("assistant", "hello"),
        AgentError(message="boom"),
    ]
    with JournalWriter(path) as w:
        for e in events:
            w.write(e)
    assert read_events(path) == events
    ctrl = replay(path)
    assert ctrl.status.value == "error"
    assert ctrl.last_error == "boom"
    assert ctrl.todos[0]["content"] == "step"


def test_replay_finished(tmp_path):
    path = tmp_path / "j.jsonl"
    with JournalWriter(path) as w:
        w.write(AgentFinished(text="done"))
    assert replay(path).status.value == "finished"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_journal.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.journal'`

- [ ] **Step 3: Implement console/journal.py**

```python
# console/journal.py
"""Append-only JSONL journal of AgentEvents per run. Agent layer: no textual."""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from console import events as ev
from console.events import AgentEvent
from console.runner import ScriptedRunner

_TYPES = {
    name: getattr(ev, name)
    for name in dir(ev)
    if isinstance(getattr(ev, name), type) and issubclass(getattr(ev, name), AgentEvent)
}


def event_to_dict(event: AgentEvent) -> dict:
    return {"type": type(event).__name__, **asdict(event)}


def dict_to_event(data: dict) -> AgentEvent:
    cls = _TYPES[data["type"]]
    payload = {k: v for k, v in data.items() if k != "type"}
    return cls(**payload)


class JournalWriter:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("a", encoding="utf-8")

    def write(self, event: AgentEvent) -> None:
        self._fh.write(json.dumps(event_to_dict(event)) + "\n")
        self._fh.flush()

    def close(self) -> None:
        if not self._fh.closed:
            self._fh.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def read_events(path: Path) -> list[AgentEvent]:
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(dict_to_event(json.loads(line)))
    return out


def replay(path: Path):
    """Rebuild controller state from a journal. Local import: controller
    imports JournalWriter from this module (Task 10), so a top-level import
    here would be circular."""
    from console.controller import AgentController
    controller = AgentController(lambda req: ScriptedRunner([]))
    for event in read_events(path):
        controller._apply(event)
    return controller
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_journal.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add console/journal.py tests/test_journal.py
git commit -m "feat(journal): JSONL run journal with replay"
```

---

### Task 8: Headless shim — `console/headless.py` + `coding_agent.py` rewrite

> **Gate before this task:** human live smoke of the console (`uv run python -m console "Write tests for main.py"`) — see plan header. Tasks 1–7 do not depend on it; this one rewrites the headless entry point.

**Files:**
- Create: `console/headless.py`
- Rewrite: `coding_agent.py` (whole file, ~120 lines)
- Test: `tests/test_headless.py`

**Interfaces:**
- Produces:
  - `headless.RichEventDisplay(console: rich.console.Console)` with `consume(event: AgentEvent) -> None` (Message→Markdown; ToolCallStarted→icon+name+args line; ToolCallResult→`ok`/`failed(N)`; PlanUpdated→todo lines with `TODO_STATUS_ICONS`; DiffProduced→header + ≤400 diff lines styled; AgentStarted→dim line `model … sandbox …`; AgentFinished→green text; AgentError→red panel incl. `kind`/`guidance` via `getattr(event, "kind", "terminal")`).
  - `headless.async run_task(task: str, *, runner_factory, display: RichEventDisplay, journal: JournalWriter | None = None, approval_mode: str = "deny", input_fn=input) -> int` — pumps `AgentController` (factory returns the single `runner`), writes journal per event, on `ApprovalRequested`: mode `deny` → `controller.approve(False, "Headless mode: denied by default — set headless_approval: prompt in agent.yaml to review interactively.")`; mode `prompt` → `input_fn("Approve? [y/N] ")` (`y`/`yes` approve, else deny with reason `input_fn("Reason (optional): ")`). Recursion mirrors app `_pump_stream` (nested approvals). Returns `0` on `AgentFinished`, `1` on `AgentError`/exception. `KeyboardInterrupt` → `await controller.cancel()`, journal close, return `130`.
  - `coding_agent.py` shim exports (compat): `EXAMPLE_DIR`, `PROJECTS_DIR`, `REMOTE_CONFIG`, `REMOTE_HOME`, `web_search` (from `console.tools_local`), `load_subagents(config_path)` wrapper, `async def main(argv: list[str] | None = None) -> int`, `if __name__ == "__main__": sys.exit(asyncio.run(main()))`. CLI: positional task words, `--model ALIAS`, `--resume RUN_ID` (Task 10 wires resume semantics; flag accepted here, implemented there — Task 8 stores it unused? **No:** Task 8 implements task-only; `--resume` lands in Task 10's shim update. Do not add dead flags.)

- [ ] **Step 1: Write the failing test**

```python
# tests/test_headless.py
import io

import pytest
from rich.console import Console

from console.events import AgentFinished, ApprovalRequested, Message
from console.headless import RichEventDisplay, run_task
from console.journal import JournalWriter, read_events
from console.runner import ScriptedRunner


class FakeRunner:
    """stream -> approval; resume -> finished. Records decisions."""
    def __init__(self): self.decisions = []
    async def stream(self):
        yield Message("assistant", "working")
        yield ApprovalRequested("i1", [{"name": "execute", "args": {"command": "ls"}}], [])
    async def resume(self, decision):
        self.decisions.append(decision)
        yield AgentFinished(text="done")
    async def cancel(self): pass


@pytest.mark.asyncio
async def test_headless_deny_by_default_and_journal(tmp_path):
    runner = FakeRunner()
    buf = io.StringIO()
    display = RichEventDisplay(Console(file=buf, width=100, force_terminal=False))
    journal_path = tmp_path / "j.jsonl"
    with JournalWriter(journal_path) as j:
        code = await run_task("t", runner_factory=lambda req: runner,
                                display=display, journal=j, approval_mode="deny")
    assert code == 0
    assert runner.decisions[0].approve is False
    assert "working" in buf.getvalue()
    types = [type(e).__name__ for e in read_events(journal_path)]
    assert types[-1] == "AgentFinished"


@pytest.mark.asyncio
async def test_headless_prompt_approves(tmp_path):
    runner = FakeRunner()
    answers = iter(["y"])
    display = RichEventDisplay(Console(file=io.StringIO(), force_terminal=False))
    code = await run_task("t", runner_factory=lambda req: runner, display=display,
                            approval_mode="prompt", input_fn=lambda _p="": next(answers))
    assert code == 0 and runner.decisions[0].approve is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_headless.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.headless'`

- [ ] **Step 3: Implement console/headless.py**

```python
# console/headless.py
"""Headless (Rich) skin over the shared spine. Agent layer: no textual."""
from __future__ import annotations

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel

from console.controller import AgentController
from console.events import (
    AgentError, AgentEvent, ApprovalRequested, DiffProduced, Message, PlanUpdated,
    ToolCallResult, ToolCallStarted, AgentFinished, AgentStarted,
)
from console.journal import JournalWriter
from console.render import TODO_STATUS_ICONS, TOOL_ICONS

DENY_REASON = ("Headless mode: denied by default — set headless_approval: prompt "
               "in agent.yaml to review interactively.")


class RichEventDisplay:
    def __init__(self, console: Console):
        self.console = console

    def consume(self, event: AgentEvent) -> None:
        if isinstance(event, AgentStarted):
            self.console.print(f"[dim]model={event.model} sandbox={event.sandbox_id or 'pending'}[/dim]")
        elif isinstance(event, Message):
            self.console.print(Markdown(event.text))
        elif isinstance(event, PlanUpdated):
            for todo in event.todos:
                icon = TODO_STATUS_ICONS.get(str(todo.get("status", "pending")), "•")
                self.console.print(f"{icon} {todo.get('content', '')}")
        elif isinstance(event, ToolCallStarted):
            icon = TOOL_ICONS.get(event.name, "⚙️")
            self.console.print(f"{icon} {event.name} {event.args_preview}")
        elif isinstance(event, ToolCallResult):
            status = "ok" if event.ok else f"failed({event.exit_code})"
            self.console.print(f"  -> {status}")
        elif isinstance(event, DiffProduced):
            self.console.print(f"[bold cyan]{event.path}  +{event.added} -{event.removed}[/bold cyan]")
            for line in event.unified_diff.splitlines()[:400]:
                style = "green" if line.startswith("+") else "red" if line.startswith("-") else "dim"
                self.console.print(f"[{style}]{line}[/{style}]")
        elif isinstance(event, AgentFinished):
            self.console.print(f"[bold green]Done.[/bold green] {event.text}")
        elif isinstance(event, AgentError):
            kind = getattr(event, "kind", "terminal")
            guidance = getattr(event, "guidance", "") or event.message
            self.console.print(Panel(f"{guidance}", title=f"error ({kind})", style="red"))


async def run_task(task: str, *, runner_factory, display: RichEventDisplay,
                   journal: JournalWriter | None = None,
                   approval_mode: str = "deny", input_fn=input) -> int:
    controller = AgentController(runner_factory)
    code = 0

    async def consume(stream) -> None:
        nonlocal code
        async for event in stream:
            if journal is not None:
                journal.write(event)
            display.consume(event)
            if isinstance(event, ApprovalRequested):
                if approval_mode == "prompt":
                    answer = input_fn("Approve? [y/N] ").strip().lower()
                    if answer in ("y", "yes"):
                        await consume(controller.approve(True))
                    else:
                        reason = input_fn("Reason (optional): ").strip()
                        await consume(controller.approve(False, reason))
                else:
                    await consume(controller.approve(False, DENY_REASON))
            elif isinstance(event, AgentError):
                code = 1
            elif isinstance(event, AgentFinished):
                code = 0

    try:
        await consume(controller.start(task))
    except KeyboardInterrupt:
        await controller.cancel()
        return 130
    return code
```

- [ ] **Step 4: Rewrite coding_agent.py as shim**

```python
#!/usr/bin/env python3
"""Coding Agent (headless shim).

Preserves the original CLI: ``uv run python coding_agent.py "task"``.
All runtime logic lives in the shared spine (console.spine / console.headless);
this file only parses argv, builds Settings/lease/factory, and pumps events
to the Rich display. See docs/superpowers/specs/2026-12-10-complete-coding-agent-design.md.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from pathlib import Path

from console import tools_local
from console.headless import RichEventDisplay, run_task
from console.journal import JournalWriter
from console.lease import REMOTE_CONFIG, REMOTE_HOME, SandboxLease, default_creator
from console.settings import load_settings
from console.spine import RunRequest, make_real_runner_factory
from console.subagents import load_subagents as _load_subagents
from rich.console import Console

EXAMPLE_DIR = Path(__file__).resolve().parent
PROJECTS_DIR = EXAMPLE_DIR / "projects"
web_search = tools_local.web_search


def load_subagents(config_path: Path) -> list:
    """Compat wrapper (old signature); validated loader underneath."""
    return _load_subagents(config_path, {"web_search": web_search})


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="coding-agent")
    parser.add_argument("task", nargs="*", default=["Explore the current codebase and suggest improvements"])
    parser.add_argument("--model", default=None, help="Nebius model alias (see /models in TUI)")
    args = parser.parse_args(argv)
    task = " ".join(args.task)

    settings = load_settings(EXAMPLE_DIR)
    base = EXAMPLE_DIR
    lease = SandboxLease(default_creator(base, base / "projects",
                                         timeout=settings.sandbox_timeout))
    factory = make_real_runner_factory(settings, lease, base=base)
    run_id = uuid.uuid4().hex[:12]
    runs_dir = settings.expanded_runs_dir() / f"run-{run_id}"
    display = RichEventDisplay(Console())
    try:
        with JournalWriter(runs_dir / "journal.jsonl") as journal:
            return await run_task(
                task,
                runner_factory=lambda req: factory(
                    RunRequest(task=req.task if hasattr(req, "task") else req,
                               run_id=run_id, model_alias=args.model)),
                display=display, journal=journal,
                approval_mode=settings.headless_approval,
            )
    finally:
        lease.close()


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        Console().print("\n[yellow]Interrupted[/yellow]")
        sys.exit(130)
```

Note: `run_task`'s controller factory receives plain task strings until Task 10 migrates it to `RunRequest`; the lambda above tolerates both shapes. `AgentDisplay` (old Rich consumer) is superseded by `RichEventDisplay` — leave `agent_display.py` in place (unused after this task; deletion is optional cleanup, not required).

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_headless.py tests/test_tools_local.py tests/test_spine.py -v && uv run python coding_agent.py --help`
Expected: PASS + help text exit 0 (argparse). Full suite: `uv run pytest -q` green.

- [ ] **Step 6: Commit**

```bash
git add console/headless.py coding_agent.py tests/test_headless.py
git commit -m "feat(headless): coding_agent.py shim over shared spine with Rich event display"
```

**Phase 1 gate:** `uv run pytest -q` green; `grep -rn "_upload_project\|_download_project" coding_agent.py console/sandbox.py` returns nothing (one sync implementation).

---

## P2 — Reliability & resume

### Task 9: Error taxonomy + transient retry

**Files:**
- Create: `console/errors.py`
- Modify: `console/events.py` (`AgentError.kind/guidance`), `console/runner.py` (classify in except paths; `_stream_with_retry`), `console/controller.py` (classify factory errors)
- Test: `tests/test_errors.py`, append `tests/test_runner_real_interrupt.py`

**Interfaces:**
- Produces:
  - `AgentError(message: str = "", kind: str = "terminal", guidance: str = "")` — new fields appended after `message` (positional compat kept).
  - `errors.classify_error(exc: Exception) -> tuple[str, str]` returning `(kind, guidance)`, kind ∈ `{"transient","terminal","user","config"}`.
  - `errors.make_error(exc: Exception) -> AgentError`.
  - `runner._stream_with_retry(make_iter) -> AsyncIterator` — tenacity `AsyncRetrying(stop_after_attempt(3), wait_exponential_jitter(min=1,max=8), retry_if_exception(transient-only))` around iterator creation + first item only; errors after first item propagate.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_errors.py
from console.errors import classify_error, make_error


def test_classify_table():
    cases = [
        (Exception("429 Too Many Requests"), "transient"),
        (Exception("503 Service Unavailable"), "transient"),
        (Exception("connection reset by peer"), "transient"),
        (Exception("request timed out"), "transient"),
        (Exception("401 Unauthorized"), "config"),
        (Exception("NEBIUS_API_KEY is not set"), "config"),
        (Exception("Unknown model 'x'. Choose one of: deepseek-pro"), "config"),
        (Exception("invalid literal for int()"), "terminal"),
    ]
    for exc, kind in cases:
        got_kind, guidance = classify_error(exc)
        assert got_kind == kind, (exc, got_kind)
        assert guidance  # every kind carries actionable guidance


def test_make_error_carries_kind_and_guidance():
    e = make_error(Exception("429 rate limited"))
    assert e.kind == "transient" and "rate" in e.message.lower()
    assert e.guidance
```

```python
# tests/test_runner_real_interrupt.py (append)
import pytest
from console.events import AgentError, AgentFinished
from console.runner import RealRunner


class FlakyGraph:
    def __init__(self, fail_first=0, fail_after=False):
        self.calls = 0; self.fail_first = fail_first; self.fail_after = fail_after
    async def astream(self, _inp, **_kw):
        self.calls += 1
        if self.calls <= self.fail_first:
            raise Exception("429 Too Many Requests")
        yield {"messages": []}
        if self.fail_after:
            raise Exception("503 Service Unavailable")
        yield {"messages": []}


def _runner_with_graph(graph):
    class FakeBackend:
        async def aread(self, *a, **k): ...
    r = RealRunner(model="fake", sandbox=object(), backend=FakeBackend(), build_graph=False)
    r._graph = graph
    r._task = "t"
    return r


@pytest.mark.asyncio
async def test_transient_before_first_event_retries():
    r = _runner_with_graph(FlakyGraph(fail_first=2))
    events = [e async for e in r.stream()]
    assert isinstance(events[-1], AgentFinished)


@pytest.mark.asyncio
async def test_failure_after_first_event_does_not_retry():
    g = FlakyGraph(fail_after=True)
    r = _runner_with_graph(g)
    events = [e async for e in r.stream()]
    assert isinstance(events[-1], AgentError) and g.calls == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv add tenacity && uv run pytest tests/test_errors.py tests/test_runner_real_interrupt.py -v`
Expected: FAIL (`ModuleNotFoundError: console.errors`; retry tests fail/no attribute)

- [ ] **Step 3: Implement errors.py; extend AgentError; wire runner+controller**

`console/events.py` — `AgentError` becomes:

```python
@dataclass(frozen=True)
class AgentError(AgentEvent):
    message: str = ""
    kind: str = "terminal"
    guidance: str = ""
```

`console/errors.py`:

```python
"""Map exceptions to AgentError kind + operator guidance."""
from __future__ import annotations

from console.events import AgentError

_GUIDANCE = {
    "transient": "Transient failure — the run retries automatically where safe; resume with --resume <run_id> if it persists.",
    "terminal": "This failure is not retryable. Fix the cause and start a new run.",
    "user": "Action needed from you (see message).",
    "config": "Check your .env / agent.yaml (see .env.example), then restart.",
}

_CONFIG_TOKENS = ("api key", "apikey", "unauthorized", "401", "403",
                  "is not set", "unknown model", "missing required")
_TRANSIENT_TOKENS = ("429", "rate limit", "too many", "503", "502", "504",
                     "timeout", "timed out", "connection", "temporarily",
                     "service unavailable", "bad gateway")


def classify_error(exc: Exception) -> tuple[str, str]:
    text = str(exc).lower()
    if any(t in text for t in _CONFIG_TOKENS):
        kind = "config"
    elif any(t in text for t in _TRANSIENT_TOKENS):
        kind = "transient"
    elif isinstance(exc, (ValueError, TypeError, KeyError)):
        kind = "terminal"
    else:
        kind = "terminal"
    return kind, _GUIDANCE[kind]


def make_error(exc: Exception) -> AgentError:
    kind, guidance = classify_error(exc)
    return AgentError(message=str(exc), kind=kind, guidance=guidance)
```

`console/runner.py`: add imports (`asyncio` not needed; `from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt, wait_exponential` at top is acceptable — runner is agent layer, tenacity is not textual), add helper:

```python
async def _stream_with_retry(make_iter):
    """Yield from make_iter(); retry only failures before the first item."""
    from console.errors import classify_error
    iterator = None
    first = None
    exhausted = False
    async for attempt in AsyncRetrying(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.1, min=0.1, max=2),
        retry=retry_if_exception(lambda e: classify_error(e)[0] == "transient"),
        reraise=True,
    ):
        with attempt:
            iterator = make_iter()
            try:
                first = await iterator.__anext__()
            except StopAsyncIteration:
                exhausted = True
    if exhausted:
        return
    yield first
    async for item in iterator:
        yield item
```

Use it in `stream()`/`resume()`: replace `async for snapshot in self._graph.astream(...)` with `async for snapshot in _stream_with_retry(lambda: self._graph.astream(...)):`. Replace both `except Exception as exc: yield AgentError(message=str(exc))` with `yield make_error(exc)`.

`console/controller.py`: in the three except blocks, `error = make_error(exc)` (import from `console.errors`). The synthetic `AgentError(message="busy")` stays kind `terminal` default but is never applied to status (app handles busy; controller-internal `_apply` is not called for it — keep as-is).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_errors.py tests/test_runner_real_interrupt.py tests/test_controller.py -v`
Expected: PASS (all; existing AgentError constructions unaffected)

- [ ] **Step 5: Commit**

```bash
git add console/errors.py console/events.py console/runner.py console/controller.py pyproject.toml uv.lock tests/test_errors.py tests/test_runner_real_interrupt.py
git commit -m "feat(reliability): error taxonomy (kind/guidance) + transient retry on stream open"
```

---

### Task 10: Run registry + journaling controller + SQLite checkpointer + resume

**Files:**
- Create: `console/runs.py`
- Modify: `console/runner.py` (`checkpointer_path`, `resume_only`, lazy graph build), `console/controller.py` (`RunRequest` factory, journaling, `resume_run`, `run_id` attr), `console/spine.py` (checkpoint path + ensure_alive on resume), `console/commands.py` (`resume` kind), `console/app.py` (`auto_resume` param + resume dispatch), `console/__main__.py` (`--resume`), `coding_agent.py` (`--resume` flag)
- Modify tests: factory lambdas `lambda t:` → `lambda req:` across `tests/` (mechanical; each uses `req.task`)
- Test: `tests/test_runs.py`, `tests/test_resume.py`

**Interfaces:**
- Produces:
  - `runs.RunRecord` dataclass: `run_id, task, model_alias, sandbox_id: str | None, status, journal_path, checkpoint_path, snapshot_path, created_at, updated_at` (all str).
  - `runs.create_record(runs_dir, record)`, `runs.load_record(runs_dir, run_id) -> RunRecord` (raises `KeyError` if missing), `runs.update_record(runs_dir, run_id, **changes)`, `runs.list_records(runs_dir) -> list[RunRecord]` (newest first). Storage: `<runs_dir>/runs.json` (`{run_id: asdict}`), written atomically (tmp + replace).
  - `runs.run_dir(runs_dir, run_id) -> Path`.
  - `AgentController.__init__(runner_factory, runs_dir: Path | None = None)`; factory type is now `Callable[[RunRequest], SessionRunner | Awaitable[SessionRunner]]`; public attr `run_id: str | None`; `async def resume_run(self, run_id: str) -> AsyncIterator[AgentEvent]`.
  - `RealRunner(..., checkpointer_path: Path | None = None, resume_only: bool = False)`; graph built lazily in `_ensure_graph()` (async): if `_graph` preset (tests) use it; elif `build_graph` False → stays `None`; elif `checkpointer_path` → `aiosqlite.connect` + `AsyncSqliteSaver` + `await saver.setup()`; else `InMemorySaver()`. `stream()` calls `await self._ensure_graph()` inside its try; input is `None` when `resume_only` else `{"messages": [("user", self._task)]}`.
  - `spine.make_real_runner_factory` passes `checkpointer_path=runs/<run_id>/checkpoint.db` (parent created) and on `resume_only` calls `lease.ensure_alive()` instead of `get_or_create()`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_runs.py
import pytest
from console.runs import RunRecord, create_record, list_records, load_record, update_record


def _record(run_id="r1"):
    return RunRecord(run_id=run_id, task="t", model_alias="deepseek-pro",
                     sandbox_id="sb-1", status="running",
                     journal_path="/x/journal.jsonl", checkpoint_path="/x/checkpoint.db",
                     snapshot_path="/x/snapshot", created_at="2026-01-01T00:00:00Z",
                     updated_at="2026-01-01T00:00:00Z")


def test_registry_roundtrip(tmp_path):
    create_record(tmp_path, _record())
    got = load_record(tmp_path, "r1")
    assert got.task == "t" and got.model_alias == "deepseek-pro"
    update_record(tmp_path, "r1", status="finished", sandbox_id="sb-2")
    got = load_record(tmp_path, "r1")
    assert got.status == "finished" and got.sandbox_id == "sb-2"
    assert [r.run_id for r in list_records(tmp_path)] == ["r1"]
    with pytest.raises(KeyError):
        load_record(tmp_path, "nope")
```

```python
# tests/test_resume.py
import pytest
from console.controller import AgentController
from console.events import AgentFinished, Message
from console.journal import read_events
from console.runs import create_record, load_record, run_dir
from console.runner import ScriptedRunner
from console.spine import RunRequest


class RecordingRunner:
    def __init__(self, events): self._events = events; self.cancelled = False
    async def stream(self):
        for e in self._events: yield e
    async def resume(self, decision):
        if False: yield
    async def cancel(self): self.cancelled = True


@pytest.mark.asyncio
async def test_resume_run_records_request_and_journals(tmp_path):
    requests = []
    def factory(req: RunRequest):
        requests.append(req)
        return RecordingRunner([Message("assistant", "resumed"), AgentFinished("ok")])
    ctrl = AgentController(factory, runs_dir=tmp_path)
    got = [e async for e in ctrl.resume_run("run-42")]
    assert requests[0].run_id == "run-42" and requests[0].resume_only is True
    assert got[-1].text == "ok"
    events = read_events(run_dir(tmp_path, "run-42") / "journal.jsonl")
    assert [type(e).__name__ for e in events] == ["Message", "AgentFinished"]
    assert load_record(tmp_path, "run-42").status == "finished"


@pytest.mark.asyncio
async def test_start_registers_run(tmp_path):
    def factory(req: RunRequest):
        return ScriptedRunner([AgentFinished("done")])
    ctrl = AgentController(factory, runs_dir=tmp_path)
    _ = [e async for e in ctrl.start("my task")]
    assert ctrl.run_id
    rec = load_record(tmp_path, ctrl.run_id)
    assert rec.task == "my task" and rec.status == "finished"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv add langgraph-checkpoint-sqlite aiosqlite tenacity 2>/dev/null; uv run pytest tests/test_runs.py tests/test_resume.py -v`
Expected: FAIL (`ModuleNotFoundError: console.runs`; controller signature mismatches)

- [ ] **Step 3: Implement runs.py**

```python
# console/runs.py
"""Run registry: one JSON file mapping run_id -> RunRecord. Agent layer."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class RunRecord:
    run_id: str
    task: str
    model_alias: str
    sandbox_id: str | None
    status: str
    journal_path: str
    checkpoint_path: str
    snapshot_path: str
    created_at: str
    updated_at: str


def run_dir(runs_dir: Path, run_id: str) -> Path:
    return Path(runs_dir) / f"run-{run_id}"


def _registry_path(runs_dir: Path) -> Path:
    return Path(runs_dir) / "runs.json"


def _load_all(runs_dir: Path) -> dict[str, dict]:
    p = _registry_path(runs_dir)
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def _save_all(runs_dir: Path, data: dict[str, dict]) -> None:
    runs_dir = Path(runs_dir)
    runs_dir.mkdir(parents=True, exist_ok=True)
    tmp = _registry_path(runs_dir).with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(_registry_path(runs_dir))


def create_record(runs_dir: Path, record: RunRecord) -> RunRecord:
    data = _load_all(runs_dir)
    data[record.run_id] = asdict(record)
    _save_all(runs_dir, data)
    return record


def load_record(runs_dir: Path, run_id: str) -> RunRecord:
    data = _load_all(runs_dir)
    if run_id not in data:
        raise KeyError(f"unknown run_id: {run_id}")
    return RunRecord(**data[run_id])


def update_record(runs_dir: Path, run_id: str, **changes) -> RunRecord:
    record = load_record(runs_dir, run_id)
    for k, v in changes.items():
        setattr(record, k, v)
    record.updated_at = _now()
    data = _load_all(runs_dir)
    data[run_id] = asdict(record)
    _save_all(runs_dir, data)
    return record


def list_records(runs_dir: Path) -> list[RunRecord]:
    records = [RunRecord(**d) for d in _load_all(runs_dir).values()]
    return sorted(records, key=lambda r: r.created_at, reverse=True)
```

- [ ] **Step 4: Controller migration (RunRequest + journaling + resume_run)**

Rewrite `console/controller.py` factory handling (keep all existing semantics: busy refusal, approve gating, steer brief, cancel→IDLE, factory-error wrapping from Task 9):

- `__init__(self, runner_factory, runs_dir: Path | None = None)`; `self.run_id: str | None = None`; imports add `uuid`, `Path`, `RunRequest` is **not** imported (avoid cycle: controller defines requests via duck-typed attribute — actually import `RunRequest` from `console.spine` would cycle spine→runner→controller? spine imports controller? No: spine imports runner/settings/models/lease/subagents only. controller importing spine.RunRequest is safe ONLY if spine doesn't import controller — it doesn't. But cleaner: move `RunRequest` dataclass into `console/runner.py`? It already lives in spine (Task 6). Controller imports `from console.spine import RunRequest` — verify no cycle by running imports in Step 6.)
- `_make_request(task, *, resume_only=False, model_alias=None) -> RunRequest` — generates `run_id` on first start (`uuid4().hex[:12]`), reuses `self.run_id` for steer/resume.
- `_start_journal(run_id)` — when `runs_dir`: creates record (`status="running"`, paths via `run_dir()`), opens `JournalWriter(run/journal.jsonl)`, stores writer+record; `_journal(event)` writes + on terminal events updates registry status (`finished`/`error`, sandbox_id from `AgentStarted`).
- `start`/`steer`: build request, resolve awaitable factory: `runner = self._factory(request); if inspect.isawaitable(runner): runner = await runner`; wrap whole body try/except → `make_error` (Task 9) yielded + journaled; clear history in `start` (already), close journal in `finally`.
- `async def resume_run(self, run_id: str)`: load record (missing → yield `make_error(KeyError(...))`-style `AgentError(message=f"unknown run_id: {run_id}", kind="config", guidance="…")`); set `self.run_id`, `original_task=record.task`; request `resume_only=True, model_alias=record.model_alias`; journal append; pump `runner.stream()`; terminal status updates as above.
- `cancel()`: `try: await runner.cancel() finally: status=IDLE` (deferred-minor fix, cheap).
- Update every test factory: `lambda t: X` → `lambda req: X(req.task if needed)`. Grep: `grep -rn "lambda t" tests console` and `runner_factory` usages; `console/__main__.py` demo factory becomes `def _demo_factory(req: RunRequest)` using `req.task`.

- [ ] **Step 5: RealRunner lazy graph + sqlite checkpointer + resume_only**

In `RealRunner.__init__` add params `checkpointer_path: Path | None = None, resume_only: bool = False`; store them; replace eager `create_deep_agent(...)` block with `self._graph = None` + `self._build_graph_kwargs()` captured (model/memory/skills/tools/subagents/interrupt_on/system_prompt/checkpointer-or-path). Add:

```python
async def _ensure_graph(self):
    if self._graph is not None or not self._build_graph:
        return
    from deepagents import create_deep_agent
    if self._checkpointer_path is not None:
        import aiosqlite
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
        self._checkpointer_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(str(self._checkpointer_path))
        saver = AsyncSqliteSaver(self._conn)
        await saver.setup()
        checkpointer = saver
    else:
        checkpointer = self._checkpointer (param or InMemorySaver())
    self._graph = create_deep_agent(**{**self._graph_kwargs, "checkpointer": checkpointer})
```

(`__init__` keeps `checkpointer` param default `None` → `InMemorySaver()` unless `checkpointer_path` set; `Task 9`'s interrupt_on/system_prompt kwargs from Task 6 stay.) `stream()`: `await self._ensure_graph()` at try start; input `None if self._resume_only else {"messages": [("user", self._task)]}`. `resume()` also `await self._ensure_graph()` first. Existing fake-graph tests (assign `r._graph`) unaffected: `_ensure_graph` returns immediately.

`console/spine.py` factory: `checkpoint_path = settings.expanded_runs_dir() / f"run-{request.run_id}" / "checkpoint.db"`; pass `checkpointer_path=checkpoint_path, resume_only=request.resume_only`; when `resume_only` use `lease.ensure_alive()` (Task 5) else `get_or_create()`.

- [ ] **Step 6: Slash/CLI resume wiring**

`console/commands.py`: add `resume` to arg-carrying kinds (`{"diff", "steer", "model", "resume"}`). `console/app.py`: `OperatorConsole.__init__` gains `auto_resume: str | None = None`; `on_mount` pumps `controller.resume_run(auto_resume)` when set; `action_submit_task` dispatch: `resume` → `self._pump(lambda: self.controller.resume_run(cmd.arg))`. `console/__main__.py`: add `--resume RUN_ID` arg → `auto_resume=args.resume`. `coding_agent.py` shim: add `--resume RUN_ID`; when set, `run_task(..., resume_run_id=args.resume)` — `console/headless.py` `run_task` gains `resume_run_id: str | None = None` param: if set, `consume(controller.resume_run(resume_run_id))` instead of `start(task)` (task arg ignored).

- [ ] **Step 7: Run tests to verify they pass**

Run: `uv run pytest tests/test_runs.py tests/test_resume.py -v && uv run pytest -q`
Expected: PASS (all suites; factory migration complete). Manual note (not a step): live checkpoint continuation across process restart remains unverified offline — human smoke gate.

- [ ] **Step 8: Commit**

```bash
git add console/runs.py console/runner.py console/controller.py console/spine.py console/headless.py console/commands.py console/app.py console/__main__.py coding_agent.py pyproject.toml uv.lock tests/
git commit -m "feat(reliability): run registry + journaling controller + sqlite checkpointer + resume"
```

---

### Task 11: Lease reconnect-by-id + snapshot_now hardening

**Files:**
- Modify: `console/lease.py` (`remember`, reconnect path in `ensure_alive`)
- Test: `tests/test_lease.py` (append)

**Interfaces:**
- Produces: `SandboxLease.remember(sandbox_id: str) -> None`; `ensure_alive` gains reconnect: when no live sandbox but a remembered id exists, try the injected `connector: Callable[[str], tuple]` (default: lazy e2b `Sandbox.connect(sandbox_id)` + `E2BBackend(sandbox=…, workdir=remote)`); on connector failure fall through to recreate (+ snapshot restore). `SandboxLease.__init__(creator, *, connector=None, remote_root=…)`.
- Spine: on `resume_only` requests, `lease.remember(record.sandbox_id)` before `ensure_alive()` — needs registry access in spine factory: `make_real_runner_factory(settings, lease, selection, base=…, runs_dir=settings.expanded_runs_dir())` loads the record when `resume_only` to get `sandbox_id` (missing record → `ensure_alive(restore_snapshot=None)` plain).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_lease.py (append)
from console.lease import SandboxLease


def test_ensure_alive_reconnects_remembered_sandbox():
    created = []
    def creator():
        created.append(1)
        return FakeSandbox("sb-new"), FakeBackend()
    def connector(sid):
        assert sid == "sb-old"
        return FakeSandbox("sb-old"), FakeBackend()
    lease = SandboxLease(creator, connector=connector)
    lease.remember("sb-old")
    sandbox, _backend = lease.ensure_alive()
    assert sandbox.sandbox_id == "sb-old"
    assert created == []  # no recreation when reconnect works


def test_snapshot_now_writes_files(tmp_path):
    class DL:
        path = "/home/user/projects/a.py"; content = b"data"
    class Be(FakeBackend):
        def download_files(self, paths): return [DL()]
    sb = FakeSandbox("sb-1")
    sb.commands = type("C", (), {"run": staticmethod(lambda _c: type("R", (), {"stdout": "/home/user/projects/a.py\n"})())})()
    lease = SandboxLease(lambda: (sb, Be()))
    written = lease.snapshot_now(tmp_path / "snap")
    assert written == ["a.py"]
    assert (tmp_path / "snap" / "a.py").read_bytes() == b"data"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_lease.py -v`
Expected: FAIL (`SandboxLease.__init__` got unexpected keyword `connector` / no `remember`)

- [ ] **Step 3: Implement reconnect in lease.py**

Add `connector` param + `self._remembered_id`; `remember()` sets it (and updates `sandbox_id` property fallback: return live id or remembered). In `ensure_alive`, before `get_or_create()`:

```python
if self._pair is None and self._remembered_id:
    try:
        self._sandbox, self._backend = self._connector(self._remembered_id)
        self._pair = (self._sandbox, self._backend)
        self._remembered_id = None
        return self._pair
    except Exception as exc:  # noqa: BLE001 - fall through to recreate
        logging.warning("reconnect to %s failed (%s); recreating", self._remembered_id, exc)
        self._remembered_id = None
```

Default connector (in `default_creator` module or lease default): lazy-import e2b inside the function. `snapshot_now` already works via `sync.download_project` (Task 5) — the new test pins it.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_lease.py tests/test_resume.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add console/lease.py console/spine.py tests/test_lease.py
git commit -m "feat(lease): reconnect-by-id on resume; pinned snapshot_now"
```

---

### Task 12: Graceful cancel parity (headless)

**Files:**
- Modify: `console/headless.py` (resume hint + journal flush on cancel), `console/controller.py` (`cancel()` try/finally — done in Task 10 Step 4; verify present)
- Test: `tests/test_headless.py` (append)

**Interfaces:**
- Produces: `run_task` on `KeyboardInterrupt`: awaits `controller.cancel()`, closes journal (writer owned by caller shim `with` block — `run_task` also calls `journal.close()` defensively via `getattr`), prints via display console: `Run cancelled. Resume with: coding-agent --resume <run_id>`, returns `130`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_headless.py (append)
import io
import pytest
from rich.console import Console
from console.events import Message
from console.headless import RichEventDisplay, run_task
from console.journal import JournalWriter, read_events


class InterruptRunner:
    async def stream(self):
        yield Message("assistant", "before interrupt")
        raise KeyboardInterrupt
    async def resume(self, decision):
        if False: yield
    async def cancel(self): self.cancelled = True


@pytest.mark.asyncio
async def test_keyboard_interrupt_cancels_and_hint(tmp_path):
    buf = io.StringIO()
    display = RichEventDisplay(Console(file=buf, width=120, force_terminal=False))
    jp = tmp_path / "j.jsonl"
    journal = JournalWriter(jp)
    code = await run_task("t", runner_factory=lambda req: InterruptRunner(),
                            display=display, journal=journal)
    assert code == 130
    assert "--resume" in buf.getvalue()
    assert [type(e).__name__ for e in read_events(jp)] == ["Message"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_headless.py::test_keyboard_interrupt_cancels_and_hint -v`
Expected: FAIL (no resume hint in output; run_id unknown to shim)

- [ ] **Step 3: Implement cancel path in run_task**

`run_task` needs the controller's `run_id` for the hint: after `controller.start` begins, `controller.run_id` is set (Task 10). In the `except KeyboardInterrupt` block:

```python
except KeyboardInterrupt:
    await controller.cancel()
    if journal is not None:
        try: journal.close()
        except Exception: pass
    rid = controller.run_id or "<run_id>"
    display.console.print(f"Run cancelled. Resume with: coding-agent --resume {rid}")
    return 130
```

JournalWriter.close() must be idempotent (Task 7 implementation checks `closed` — verify). Note: `controller.start` catches `Exception` around the stream — `KeyboardInterrupt` is `BaseException`, not caught there, so it propagates to `run_task` as required. Confirm no `except Exception` in the pump swallows it.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_headless.py tests/test_controller.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add console/headless.py tests/test_headless.py
git commit -m "feat(headless): graceful cancel with resume hint + journal flush"
```

**Phase 2 gate:** `uv run pytest -q` green. Offline resume is covered at controller/runner/registry seams; true checkpoint continuation across processes is the human smoke gate.

---

## P3 — Tools, context & MCP

### Task 13: ToolProvider protocol + policy tags (LocalTools)

**Files:**
- Create: `console/tools.py`
- Modify: `console/spine.py` (async factory; entries drive tools + `interrupt_on`), `console/runner.py` (docstring only: `GATED_TOOLS` is now the default when `interrupt_on=None`)
- Test: `tests/test_tools.py`

**Interfaces:**
- Produces:
  - `SAFE = "safe"`, `GATED = "gated"`.
  - `@dataclass ToolEntry: name: str; tool: object; policy: str`.
  - `class ToolProvider(Protocol): async def load(self, settings: Settings) -> list[ToolEntry]`.
  - `resolve_policy(name: str, settings: Settings, default: str = SAFE) -> str` — `settings.tool_policy[name]` wins.
  - `class LocalToolsProvider:` `__init__(self, projects_dir: Path | None = None)`; `async load(settings) -> list[ToolEntry]` → `web_search` (default policy `safe`) via `console.tools_local.web_search`.
  - `gated_interrupt_on(entries: list[ToolEntry]) -> dict[str, bool]` → `{e.name: True for e in entries if e.policy == GATED}`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_tools.py
import pytest
from console.settings import Settings
from console.tools import GATED, SAFE, LocalToolsProvider, ToolEntry, gated_interrupt_on, resolve_policy


def test_resolve_policy_override():
    s = Settings(tool_policy={"web_search": "gated"})
    assert resolve_policy("web_search", s, SAFE) == GATED
    assert resolve_policy("other", s, SAFE) == SAFE


@pytest.mark.asyncio
async def test_local_provider_entries_and_gating():
    entries = await LocalToolsProvider().load(Settings())
    names = {e.name: e.policy for e in entries}
    assert names["web_search"] == SAFE
    assert gated_interrupt_on(entries) == {}
    s2 = Settings(tool_policy={"web_search": "gated"})
    entries2 = await LocalToolsProvider().load(s2)
    assert gated_interrupt_on(entries2) == {"web_search": True}
    assert ToolEntry("x", object(), SAFE).name == "x"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_tools.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.tools'`

- [ ] **Step 3: Implement console/tools.py**

```python
# console/tools.py
"""Tool provider protocol + safe/gated policy. Agent layer: no textual."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from console import tools_local
from console.settings import Settings

SAFE = "safe"
GATED = "gated"


@dataclass
class ToolEntry:
    name: str
    tool: object
    policy: str = SAFE


class ToolProvider(Protocol):
    async def load(self, settings: Settings) -> list[ToolEntry]: ...


def resolve_policy(name: str, settings: Settings, default: str = SAFE) -> str:
    return settings.tool_policy.get(name, default)


class LocalToolsProvider:
    def __init__(self, projects_dir: Path | None = None):
        self._projects_dir = projects_dir

    async def load(self, settings: Settings) -> list[ToolEntry]:
        entries = [ToolEntry("web_search", tools_local.web_search,
                             resolve_policy("web_search", settings, SAFE))]
        if self._projects_dir is not None:
            entries.append(ToolEntry(
                "remember", tools_local.make_remember_tool(self._projects_dir),
                resolve_policy("remember", settings, SAFE)))
        return entries


def gated_interrupt_on(entries: list[ToolEntry]) -> dict[str, bool]:
    return {e.name: True for e in entries if e.policy == GATED}
```

(`make_remember_tool` is created in Task 16 — until then `LocalToolsProvider(projects_dir=None)` is the only used form and the branch above is dead code that must not be committed broken: in THIS task implement `load` WITHOUT the remember branch; Task 16 adds it. Implementer: omit the `if self._projects_dir` block in Task 13.)

- [ ] **Step 4: Spine factory becomes async and policy-driven**

In `console/spine.py`: `make_real_runner_factory` returns an `async def factory(request)` that:

```python
providers = [LocalToolsProvider(base / "projects")]
entries: list[ToolEntry] = []
for provider in providers:
    entries.extend(await provider.load(settings))
tools = [e.tool for e in entries]
available = {e.name: e.tool for e in entries}
subagents = load_subagents(base / "subagents.yaml", available)
...
runner = RealRunner(..., tools=tools, subagents=subagents,
                    interrupt_on=gated_interrupt_on(entries) or None, ...)
```

(The `or None` keeps RealRunner's built-in default when nothing is gated — Task 14 MCP entries will normally gate. Controller already awaits awaitable factories (Task 10); demo/scripted factories stay sync.) Update `console/runner.py` docstring near `GATED_TOOLS`: note it is only the default when `interrupt_on=None`.

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_tools.py tests/test_spine.py tests/test_headless.py -v`
Expected: PASS (spine test's captured `interrupt_on` assertion: with local-only tools nothing is gated → `or None` → default `GATED_TOOLS` dict captured — adjust test expectation to the default dict, which is what `fake_create_deep_agent` captures)

- [ ] **Step 6: Commit**

```bash
git add console/tools.py console/spine.py console/runner.py tests/test_tools.py
git commit -m "feat(tools): ToolProvider protocol + safe/gated policy; spine derives interrupt_on"
```

---

### Task 14: MCP tools provider (opt-in, gated by default)

**Files:**
- Create: `console/tools_mcp.py`
- Modify: `console/spine.py` (append `McpToolsProvider` to providers), `pyproject.toml`/`uv.lock` (via `uv add langchain-mcp-adapters`)
- Test: `tests/test_tools_mcp.py`

**Interfaces:**
- Produces: `class McpToolsProvider:` `__init__(self, client_factory=None)`; `async load(settings) -> list[ToolEntry]` — returns `[]` when `settings.mcp_servers` empty; on any client/load exception logs warning and returns `[]` (degrade, never fatal). Server config built per entry: `{"transport": entry["transport"], "command":…, "args":…, "url":…}` (keys present only). Policy per tool: tool name in that server's `readonly_tools` → `SAFE` (still overridable by `settings.tool_policy`), else `GATED`.

- [ ] **Step 1: Verify installed API before coding**

Run: `uv add langchain-mcp-adapters && uv run python -c "from langchain_mcp_adapters.client import MultiServerMCPClient; import inspect; print(inspect.signature(MultiServerMCPClient.__init__)); print([m for m in dir(MultiServerMCPClient) if 'tool' in m.lower()])"`
Expected: constructor takes a connections dict; an async tool-listing method exists (typically `aget_tools`). Record the exact names in the task report and use them below; if the installed version differs, adapt the client call only (policy logic unchanged).

- [ ] **Step 2: Write the failing test**

```python
# tests/test_tools_mcp.py
import pytest
from console.settings import Settings
from console.tools import GATED, SAFE
from console.tools_mcp import McpToolsProvider


class FakeTool:
    def __init__(self, name): self.name = name


class FakeClient:
    def __init__(self, config): self.config = config
    async def aget_tools(self):
        return [FakeTool("fetch"), FakeTool("write_doc")]


SERVER = {"name": "fetch", "transport": "stdio", "command": "uvx",
          "args": ["mcp-server-fetch"], "readonly_tools": ["fetch"]}


@pytest.mark.asyncio
async def test_mcp_policies_readonly_safe_others_gated():
    provider = McpToolsProvider(client_factory=lambda cfg: FakeClient(cfg))
    entries = await provider.load(Settings(mcp_servers=[SERVER]))
    by_name = {e.name: e.policy for e in entries}
    assert by_name == {"fetch": SAFE, "write_doc": GATED}


@pytest.mark.asyncio
async def test_mcp_empty_config_and_failure_degrade():
    assert await McpToolsProvider().load(Settings(mcp_servers=[])) == []
    def boom(_cfg): raise RuntimeError("no server")
    entries = await McpToolsProvider(client_factory=boom).load(Settings(mcp_servers=[SERVER]))
    assert entries == []
```

- [ ] **Step 3: Implement console/tools_mcp.py**

```python
# console/tools_mcp.py
"""MCP tools provider: explicit agent.yaml opt-in only (spec G3).

MCP stdio servers run operator-trusted code on the host. Tools default to
GATED unless the server entry lists them in readonly_tools.
"""
from __future__ import annotations

import logging
from collections.abc import Callable

from console.settings import Settings
from console.tools import GATED, SAFE, ToolEntry, resolve_policy


def _server_config(entry: dict) -> dict:
    cfg: dict = {"transport": entry.get("transport", "stdio")}
    for key in ("command", "args", "url"):
        if key in entry:
            cfg[key] = entry[key]
    return cfg


class McpToolsProvider:
    def __init__(self, client_factory: Callable[[dict], object] | None = None):
        self._client_factory = client_factory

    def _make_client(self, config: dict):
        if self._client_factory is not None:
            return self._client_factory(config)
        from langchain_mcp_adapters.client import MultiServerMCPClient
        return MultiServerMCPClient(config)

    async def load(self, settings: Settings) -> list[ToolEntry]:
        if not settings.mcp_servers:
            return []
        entries: list[ToolEntry] = []
        for entry in settings.mcp_servers:
            name = entry.get("name", "mcp")
            try:
                client = self._make_client({name: _server_config(entry)})
                tools = await client.aget_tools()
            except Exception as exc:  # noqa: BLE001 - MCP is opt-in; degrade
                logging.warning("MCP server '%s' unavailable: %s", name, exc)
                continue
            readonly = set(entry.get("readonly_tools") or [])
            for tool in tools:
                tname = getattr(tool, "name", str(tool))
                default = SAFE if tname in readonly else GATED
                entries.append(ToolEntry(tname, tool, resolve_policy(tname, settings, default)))
        return entries
```

In `console/spine.py` providers list becomes `[LocalToolsProvider(base / "projects"), McpToolsProvider()]` (import at top of spine — `tools_mcp` itself imports the adapters lazily inside `_make_client`, keeping `console.spine` import light).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_tools_mcp.py tests/test_tools.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add console/tools_mcp.py console/spine.py pyproject.toml uv.lock tests/test_tools_mcp.py
git commit -m "feat(tools): MCP provider (agent.yaml opt-in, gated by default)"
```

---

### Task 15: RepoMap context injection

**Files:**
- Create: `console/repomap.py`
- Modify: `console/spine.py` (build map, write `repomap.md`, pass as `system_prompt`)
- Test: `tests/test_repomap.py`

**Interfaces:**
- Produces: `repomap.build_map(root: Path, max_chars: int = 12000) -> str` — deterministic (sorted paths); Python files contribute `path` + top-level defs/classes as `Name (line N)` via `ast`; other text files contribute path + first headings (`#` lines) or first 3 non-empty lines; skips via `console.sync.should_skip`; output truncated to `max_chars` with trailing `[truncated]` marker. Missing root → `""`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_repomap.py
from console.repomap import build_map


def test_build_map_symbols_headings_and_budget(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/core.py").write_text(
        "class Engine:\n    pass\n\ndef run_engine():\n    pass\n")
    (tmp_path / "README.md").write_text("# Title\n\nbody\n")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv/junk.py").write_text("def hidden():\n    pass\n")
    text = build_map(tmp_path)
    assert "pkg/core.py" in text and "Engine" in text and "run_engine" in text
    assert "# Title" in text
    assert "hidden" not in text
    small = build_map(tmp_path, max_chars=60)
    assert len(small) <= 60 and small.rstrip().endswith("[truncated]")
    assert build_map(tmp_path / "nope") == ""
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_repomap.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.repomap'`

- [ ] **Step 3: Implement console/repomap.py**

```python
# console/repomap.py
"""Budgeted AST/grep repository map injected as agent context. No embeddings (G4)."""
from __future__ import annotations

import ast
from pathlib import Path

from console.sync import should_skip

TRUNCATED = "[truncated]"


def _symbols(path: Path) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
    except SyntaxError:
        return []
    out = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append(f"{node.name} (line {node.lineno})")
    return out


def _headings(path: Path) -> list[str]:
    lines = []
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = raw.strip()
        if s.startswith("#"):
            lines.append(s)
        elif s and len(lines) < 3 and not s.startswith(("#", "-", "|")):
            lines.append(s)
        if len(lines) >= 5:
            break
    return lines


def build_map(root: Path, max_chars: int = 12000) -> str:
    root = Path(root)
    if not root.exists():
        return ""
    sections: list[str] = []
    for f in sorted(root.rglob("*")):
        if not f.is_file() or f.is_symlink():
            continue
        rel = f.relative_to(root)
        if should_skip(rel):
            continue
        if f.suffix == ".py":
            syms = _symbols(f)
            sections.append(f"{rel}:\n" + ("\n".join(f"  {s}" for s in syms) if syms else "  (no top-level symbols)"))
        elif f.suffix in (".md", ".txt", ".toml", ".yaml", ".yml"):
            heads = _headings(f)
            if heads:
                sections.append(f"{rel}:\n" + "\n".join(f"  {h}" for h in heads))
    text = "\n".join(sections)
    if len(text) > max_chars:
        cut = max_chars - len(TRUNCATED)
        text = text[:cut].rstrip() + "\n" + TRUNCATED
    return text
```

- [ ] **Step 4: Wire into spine factory**

In `console/spine.py` factory: `projects_dir = base / "projects"`; `repo_map = build_map(projects_dir)`; `memory_text = ""` for the projects `.agent/memory.md` if present (Task 16 adds memory loading; for Task 15 read it too if trivial — NO, keep Task 15 to repomap only). Build `system_prompt` and pass to `RealRunner(..., system_prompt=...)`:

```python
sections = []
if repo_map:
    sections.append(f"Repository map (auto-generated, may be truncated):\n{repo_map}")
system_prompt = "\n\n".join(sections) or None
```

Also write the map for debugging: `(settings.expanded_runs_dir() / f"run-{request.run_id}").mkdir(parents=True, exist_ok=True)` then write `repomap.md` (best-effort try/except OSError pass).

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_repomap.py tests/test_spine.py -v`
Expected: PASS (spine test captures `system_prompt` containing a symbol from a tmp projects fixture if the fixture is extended — at minimum existing assertions unaffected)

- [ ] **Step 6: Commit**

```bash
git add console/repomap.py console/spine.py tests/test_repomap.py
git commit -m "feat(context): RepoMap AST/grep digest injected as system prompt"
```

---

### Task 16: Subagent registry (validated, alias-resolved) + memory file / remember tool

**Files:**
- Modify: `console/subagents.py` (alias resolution), `console/tools_local.py` (`make_remember_tool`), `console/tools.py` (remember entry — the block deferred from Task 13), `console/spine.py` (memory section in system prompt; pass env+builder to loader)
- Test: `tests/test_subagents.py` (append), `tests/test_tools.py` (append remember test)

**Interfaces:**
- Produces:
  - `subagents.load_subagents(config_path, available_tools, env: Mapping[str,str] | None = None, model_builder=None)` — when a subagent's `model` value is an alias in `discover(env)` (and `env` given), replaces it with `model_builder(resolve(alias, env))` (default builder: lazy `console.runner.build_chat_model`); otherwise passes the string through unchanged.
  - `tools_local.make_remember_tool(projects_dir: Path)` → `@tool remember(fact: str) -> str`: appends `- <fact single-line, ≤500 chars>` to `<projects_dir>/.agent/memory.md` (mkdir parents), returns `"remembered"`.
  - `LocalToolsProvider.load` includes `remember` entry (policy `safe` default) iff `projects_dir is not None`.
  - Spine: `memory_text` = contents of `<projects>/.agent/memory.md` when present, appended to system prompt as `Project memory (from prior runs):\n…` (after RepoMap section, Task 15).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_subagents.py (append)
from console.models import resolve


def test_alias_model_resolved_via_builder(tmp_path):
    sentinel_model = object()
    seen = {}
    def builder(spec):
        seen["alias"] = spec.alias
        return sentinel_model
    p = _write(tmp_path, "r:\n  description: d\n  system_prompt: s\n  model: glm-flash\n")
    env = {"NEBIUS_MODEL": "m", "NEBIUS_BASE_URL": "https://x/v1",
           "NEBIUS_GLM_5_3_FLASH_MODEL": "zai-org/GLM-5.3-Flash",
           "NEBIUS_GLM_5_3_FLASH_BASE_URL": "https://api.tokenfactory.us-north1.nebius.com/v1"}
    subs = load_subagents(p, {}, env=env, model_builder=builder)
    assert subs[0]["model"] is sentinel_model and seen["alias"] == "glm-flash"
    assert resolve("glm-flash", env).model == "zai-org/GLM-5.3-Flash"


def test_non_alias_model_string_passthrough(tmp_path):
    p = _write(tmp_path, "r:\n  description: d\n  system_prompt: s\n  model: gpt-5\n")
    subs = load_subagents(p, {}, env={}, model_builder=lambda spec: object())
    assert subs[0]["model"] == "gpt-5"
```

```python
# tests/test_tools.py (append)
import pytest
from console.settings import Settings
from console.tools import LocalToolsProvider


@pytest.mark.asyncio
async def test_remember_tool_appends_sanitized(tmp_path):
    entries = await LocalToolsProvider(projects_dir=tmp_path).load(Settings())
    tool = next(e.tool for e in entries if e.name == "remember")
    out = tool.invoke({"fact": "  use  pytest\nsecond line  "})
    assert out == "remembered"
    mem = (tmp_path / ".agent" / "memory.md").read_text()
    assert "use pytest second line" in mem and "\nsecond" not in mem


@pytest.mark.asyncio
async def test_no_remember_without_projects_dir():
    entries = await LocalToolsProvider().load(Settings())
    assert all(e.name != "remember" for e in entries)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_subagents.py tests/test_tools.py -v`
Expected: FAIL (loader has no env/builder params; no `make_remember_tool`)

- [ ] **Step 3: Implement**

In `console/subagents.py`: extend `load_subagents` signature and model handling:

```python
def load_subagents(config_path, available_tools, env=None, model_builder=None):
    ...
    if "model" in spec:
        raw = spec["model"]
        if env is not None and model_builder is not None:
            from console.models import discover, resolve
            if raw in discover(env):
                subagent["model"] = model_builder(resolve(raw, env))
            else:
                subagent["model"] = raw
        else:
            subagent["model"] = raw
```

Default builder when `env` given but `model_builder` is None: `lambda spec: build_chat_model(spec, env)` with lazy `from console.runner import build_chat_model` inside the function (avoid import cycle at module load).

In `console/tools_local.py` add:

```python
from pathlib import Path


def make_remember_tool(projects_dir: Path):
    @tool
    def remember(fact: str) -> str:
        """Record a durable learning about this project for future runs."""
        clean = " ".join(str(fact).split())[:500]
        if not clean:
            return "empty fact ignored"
        mem = Path(projects_dir) / ".agent" / "memory.md"
        mem.parent.mkdir(parents=True, exist_ok=True)
        with mem.open("a", encoding="utf-8") as fh:
            fh.write(f"- {clean}\n")
        return "remembered"
    return remember
```

In `console/tools.py` `LocalToolsProvider.load`, add the remember branch exactly as sketched in Task 13 Step 3 (now backed by a real `make_remember_tool`). In `console/spine.py`: pass `env=settings.env()` and default builder to `load_subagents`; build memory section:

```python
mem_path = projects_dir / ".agent" / "memory.md"
if mem_path.exists():
    sections.append(f"Project memory (from prior runs):\n{mem_path.read_text(encoding='utf-8')}")
```

(appended after the RepoMap section from Task 15).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_subagents.py tests/test_tools.py tests/test_spine.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add console/subagents.py console/tools_local.py console/tools.py console/spine.py tests/test_subagents.py tests/test_tools.py
git commit -m "feat(tools): validated subagent registry with alias models; remember/memory file"
```

**Phase 3 gate:** `uv run pytest -q` green. MCP live-server behavior is unverifiable offline (fake-client tests only) — human smoke with a real MCP server before relying on it.

---

## P4 — Git, safety & review UX

### Task 17: Selective sync-back core (hashes, changed list, secret scan, apply)

**Files:**
- Modify: `console/sync.py` (append: `snapshot_hashes`, `snapshot_copy`, `list_changed`, `scan_secrets`, `apply_sync_back`, `restore_snapshot`)
- Test: `tests/test_sync_back.py`

**Interfaces:**
- Produces:
  - `snapshot_hashes(projects_dir: Path) -> dict[str, str]` — rel path → sha256 hex (skips `should_skip`, symlinks).
  - `snapshot_copy(projects_dir: Path, dest: Path) -> list[str]` — copy collected files to dest (same rel paths), returns rel list.
  - `@dataclass ChangedFiles: added: list[str]; modified: list[str]; deleted: list[str]; contents: dict[str, bytes]`.
  - `list_changed(backend, sandbox, projects_dir: Path, remote_root: str, baseline: dict[str, str]) -> ChangedFiles` — downloads remote (safe paths only), hashes contents, compares to baseline.
  - `scan_secrets(content: bytes) -> list[str]` — pattern names matched: `"private-key"`, `"aws-access-key"`, `"github-token"`, `"credential-assignment"`.
  - `@dataclass SyncBackResult: applied: list[str]; refused: list[tuple[str, str]]; deleted: list[str]`.
  - `apply_sync_back(backend, sandbox, projects_dir: Path, remote_root: str, baseline: dict[str, str], include: set[str]) -> SyncBackResult` — per changed file in `include`: traversal re-check via `safe_local_path`; host-hash must equal baseline (added: host must not exist) else refusal `"host-changed"`; secret scan hit → refusal `"secret:<pattern>"`; else write. Deleted files in `include`: host hash must equal baseline else `"host-changed"`, then unlink.
  - `restore_snapshot(snapshot_dir: Path, projects_dir: Path) -> list[str]` — copy snapshot files back (safe paths), delete host files (collected set) absent from snapshot; returns touched rel paths. (Used by Task 18.)

- [ ] **Step 1: Write the failing test**

```python
# tests/test_sync_back.py
import hashlib
from console.sync import (
    apply_sync_back, list_changed, restore_snapshot, scan_secrets,
    snapshot_copy, snapshot_hashes,
)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class FakeCmd:
    def __init__(self, listing): self.listing = listing
    def run(self, _c): return type("R", (), {"stdout": self.listing})()


class FakeDL:
    def __init__(self, path, content): self.path = path; self.content = content


class FakeBackend:
    def __init__(self, files): self.files = files
    def download_files(self, paths): return [FakeDL(p, self.files[p]) for p in paths]


class FakeSandbox:
    def __init__(self, files):
        self.commands = FakeCmd("".join(f"/home/user/projects/{p}\n" for p in files))


def _world(tmp_path):
    proj = tmp_path / "projects"; proj.mkdir()
    (proj / "keep.py").write_bytes(b"keep-v1")
    (proj / "edit.py").write_bytes(b"edit-v1")
    (proj / "gone.py").write_bytes(b"gone")
    baseline = snapshot_hashes(proj)
    remote = {
        "/home/user/projects/keep.py": b"keep-v1",
        "/home/user/projects/edit.py": b"edit-v2",
        "/home/user/projects/new.py": b"new",
        "/home/user/projects/leak.py": b"api_key = 'supersecretvalue'",
    }
    return proj, baseline, FakeBackend(remote), FakeSandbox(remote.keys())


def test_list_changed(tmp_path):
    proj, baseline, backend, sandbox = _world(tmp_path)
    changed = list_changed(backend, sandbox, proj, "/home/user/projects", baseline)
    assert changed.added == ["leak.py", "new.py"] or set(changed.added) == {"leak.py", "new.py"}
    assert changed.modified == ["edit.py"]
    assert changed.deleted == ["gone.py"]


def test_apply_respects_include_host_hash_and_secrets(tmp_path):
    proj, baseline, backend, sandbox = _world(tmp_path)
    (proj / "edit.py").write_bytes(b"host-local-edit")  # host changed since snapshot
    result = apply_sync_back(backend, sandbox, proj, "/home/user/projects", baseline,
                             include={"edit.py", "new.py", "leak.py", "gone.py"})
    assert result.applied == ["new.py"]
    assert result.deleted == ["gone.py"]
    reasons = dict(result.refused)
    assert reasons["edit.py"] == "host-changed"
    assert reasons["leak.py"].startswith("secret:")
    assert (proj / "new.py").read_bytes() == b"new"
    assert not (proj / "gone.py").exists()


def test_scan_secrets_patterns():
    assert scan_secrets(b"-----BEGIN RSA PRIVATE KEY-----") == ["private-key"]
    assert scan_secrets(b"AKIAIOSFODNN7EXAMPLE") == ["aws-access-key"]
    assert scan_secrets(b"ordinary code, no secrets") == []


def test_snapshot_copy_and_restore(tmp_path):
    proj, baseline, _b, _s = _world(tmp_path)
    snap = tmp_path / "snap"
    copied = snapshot_copy(proj, snap)
    assert set(copied) == {"keep.py", "edit.py", "gone.py"}
    (proj / "edit.py").write_bytes(b"changed")
    (proj / "extra.py").write_bytes(b"extra")
    (proj / "gone.py").unlink()
    touched = restore_snapshot(snap, proj)
    assert (proj / "edit.py").read_bytes() == b"edit-v1"
    assert (proj / "gone.py").read_bytes() == b"gone"
    assert not (proj / "extra.py").exists()
    assert "edit.py" in touched
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_sync_back.py -v`
Expected: FAIL (`ImportError: cannot import name 'snapshot_hashes'`)

- [ ] **Step 3: Implement in console/sync.py (append)**

```python
import hashlib
import re
import shutil

_SECRET_PATTERNS = [
    ("private-key", re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("aws-access-key", re.compile(rb"AKIA[0-9A-Z]{16}")),
    ("github-token", re.compile(rb"ghp_[A-Za-z0-9]{20,}")),
    ("credential-assignment", re.compile(rb"(?i)(api_key|apikey|secret|password|token)\s*[:=]\s*['\"]?[^\s'\"]{8,}")),
]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def snapshot_hashes(projects_dir: Path) -> dict[str, str]:
    out = {}
    for f in sorted(Path(projects_dir).rglob("*")):
        if not f.is_file() or f.is_symlink():
            continue
        rel = f.relative_to(projects_dir)
        if should_skip(rel):
            continue
        out[str(rel)] = _sha256(f.read_bytes())
    return out


def snapshot_copy(projects_dir: Path, dest: Path) -> list[str]:
    dest = Path(dest)
    copied = []
    for f in sorted(Path(projects_dir).rglob("*")):
        if not f.is_file() or f.is_symlink():
            continue
        rel = f.relative_to(projects_dir)
        if should_skip(rel):
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target)
        copied.append(str(rel))
    return copied


def restore_snapshot(snapshot_dir: Path, projects_dir: Path) -> list[str]:
    snapshot_dir = Path(snapshot_dir); projects_dir = Path(projects_dir)
    snap_hashes = snapshot_hashes(snapshot_dir)
    current = snapshot_hashes(projects_dir)
    touched = []
    for rel in sorted(set(snap_hashes) | set(current)):
        target = projects_dir / rel
        if rel in snap_hashes:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(snapshot_dir / rel, target)
            touched.append(rel)
        elif target.exists() and target.is_file():
            target.unlink()
            touched.append(rel)
    return touched


@dataclass
class ChangedFiles:
    added: list[str] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    contents: dict[str, bytes] = field(default_factory=dict)


def list_changed(backend, sandbox, projects_dir: Path, remote_root: str,
                 baseline: dict[str, str]) -> ChangedFiles:
    changed = ChangedFiles()
    seen: set[str] = set()
    root = Path(remote_root)
    for r in backend.download_files(list_remote_files(sandbox, remote_root)):
        if r.content is None:
            continue
        try:
            rel = str(Path(r.path).relative_to(root))
        except ValueError:
            continue
        if should_skip(Path(rel)):
            continue
        seen.add(rel)
        digest = _sha256(r.content)
        if rel not in baseline:
            changed.added.append(rel)
        elif baseline[rel] != digest:
            changed.modified.append(rel)
        else:
            continue
        changed.contents[rel] = r.content
    changed.deleted = sorted(set(baseline) - seen)
    changed.added.sort(); changed.modified.sort()
    return changed


def scan_secrets(content: bytes) -> list[str]:
    return [name for name, pat in _SECRET_PATTERNS if pat.search(content)]


@dataclass
class SyncBackResult:
    applied: list[str] = field(default_factory=list)
    refused: list[tuple[str, str]] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)


def apply_sync_back(backend, sandbox, projects_dir: Path, remote_root: str,
                    baseline: dict[str, str], include: set[str]) -> SyncBackResult:
    result = SyncBackResult()
    changed = list_changed(backend, sandbox, projects_dir, remote_root, baseline)
    host_now = snapshot_hashes(projects_dir)
    for rel in changed.added + changed.modified:
        if rel not in include:
            continue
        local = safe_local_path(projects_dir, f"{remote_root}/{rel}", remote_root)
        if local is None:
            result.refused.append((rel, "traversal"))
            continue
        if rel in changed.added:
            if rel in host_now:
                result.refused.append((rel, "host-changed"))
                continue
        elif host_now.get(rel) != baseline.get(rel):
            result.refused.append((rel, "host-changed"))
            continue
        hits = scan_secrets(changed.contents[rel])
        if hits:
            result.refused.append((rel, f"secret:{hits[0]}"))
            continue
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(changed.contents[rel])
        result.applied.append(rel)
    for rel in changed.deleted:
        if rel not in include:
            continue
        if host_now.get(rel) != baseline.get(rel):
            result.refused.append((rel, "host-changed"))
            continue
        target = projects_dir / rel
        if target.exists():
            target.unlink()
        result.deleted.append(rel)
    return result
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_sync_back.py tests/test_sync.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add console/sync.py tests/test_sync_back.py
git commit -m "feat(sync): selective sync-back with hash conflicts + secret scan; snapshots"
```

---

### Task 18: Rollback (snapshot at run start, `/rollback`, `--rollback`)

**Files:**
- Modify: `console/spine.py` (snapshot + baseline.json at factory time), `console/commands.py` (`rollback` kind), `console/app.py` (dispatch), `coding_agent.py` (`--rollback RUN_ID`)
- Test: `tests/test_rollback.py`

**Interfaces:**
- Produces: factory (non-resume) writes `runs/<run_id>/snapshot/` (via `sync.snapshot_copy`) and `runs/<run_id>/baseline.json` (via `sync.snapshot_hashes`) **before** `lease.get_or_create()`; resume requests never overwrite them.
- `sync_back`/`rollback` shared helper for skins: `console/spine.py::rollback_run(settings, run_id, projects_dir) -> list[str]` — loads record, calls `sync.restore_snapshot(record.snapshot_path, projects_dir)`, returns touched.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_rollback.py
import json
import pytest
from console.commands import parse
from console.events import AgentStatus
from console.spine import rollback_run
from console.settings import Settings


def test_rollback_command_parses():
    c = parse("/rollback run-42", AgentStatus.IDLE)
    assert c.kind == "rollback" and c.arg == "run-42"


def test_rollback_run_restores_snapshot(tmp_path):
    from console.runs import RunRecord, create_record, run_dir
    settings = Settings(runs_dir=tmp_path / "runs")
    proj = tmp_path / "projects"; proj.mkdir()
    (proj / "a.py").write_text("v1")
    from console.sync import snapshot_copy
    snap = run_dir(settings.expanded_runs_dir(), "run-9") / "snapshot"
    snapshot_copy(proj, snap)
    create_record(settings.expanded_runs_dir(), RunRecord(
        run_id="run-9", task="t", model_alias="deepseek-pro", sandbox_id=None,
        status="finished", journal_path=str(run_dir(settings.expanded_runs_dir(), "run-9") / "journal.jsonl"),
        checkpoint_path="", snapshot_path=str(snap),
        created_at="2026-01-01T00:00:00Z", updated_at="2026-01-01T00:00:00Z"))
    (proj / "a.py").write_text("v2")
    (proj / "b.py").write_text("new")
    touched = rollback_run(settings, "run-9", proj)
    assert (proj / "a.py").read_text() == "v1"
    assert not (proj / "b.py").exists()
    assert "a.py" in touched
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_rollback.py -v`
Expected: FAIL (no `rollback` kind; no `spine.rollback_run`)

- [ ] **Step 3: Implement**

`console/spine.py`: in factory, before lease acquisition for non-resume requests:

```python
if not request.resume_only:
    rdir = settings.expanded_runs_dir() / f"run-{request.run_id}"
    rdir.mkdir(parents=True, exist_ok=True)
    from console import sync as _sync
    projects = base / "projects"
    _sync.snapshot_copy(projects, rdir / "snapshot")
    (rdir / "baseline.json").write_text(json.dumps(_sync.snapshot_hashes(projects)))
```

Add helper:

```python
def rollback_run(settings: Settings, run_id: str, projects_dir: Path) -> list[str]:
    from console.runs import load_record
    record = load_record(settings.expanded_runs_dir(), run_id)
    return sync.restore_snapshot(Path(record.snapshot_path), Path(projects_dir)) if False else None
```

(Implementer: write it correctly with `from console import sync` at module top of spine — the factory above already imports locally; consolidate to a top-level `from console import sync` in spine and use it in both places. Return the touched list.)

`console/commands.py`: add `"rollback"` to arg-carrying kinds. `console/app.py` dispatch: `rollback` → parse confirmed? Direct: `touched = rollback_run(...)` needs settings+projects in app — app doesn't own them. Instead app posts a notify-only path: `self.notify(f"Rollback is a headless/CLI operation in v1: coding-agent --rollback {cmd.arg}")` and headless implements: `coding_agent.py` gains `--rollback RUN_ID`: load settings, `touched = rollback_run(settings, args.rollback, EXAMPLE_DIR/"projects")`, print count, exit 0 (no lease/runner created). TUI `/rollback` notify honesty is the v1 scope — note in report.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_rollback.py tests/test_commands.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add console/spine.py console/commands.py console/app.py coding_agent.py tests/test_rollback.py
git commit -m "feat(review): per-run snapshot + baseline; rollback via --rollback / /rollback"
```

---

### Task 19: Sync-back service + headless review prompt

**Files:**
- Create: `console/review.py`
- Modify: `console/headless.py` (`run_task(review_service=None)` post-run flow), `coding_agent.py` (wire service)
- Test: `tests/test_review.py`, append `tests/test_headless.py`

**Interfaces:**
- Produces:
  - `class SyncBackService:` `__init__(self, lease: SandboxLease, settings: Settings, projects_dir: Path, remote_root: str = "/home/user/projects")`
  - `changed_for(run_id: str) -> ChangedFiles` — loads `baseline.json` (missing → `{}`), `lease.ensure_alive()` pair, `sync.list_changed(...)`.
  - `apply(run_id: str, include: set[str]) -> SyncBackResult` — loads baseline, `sync.apply_sync_back(...)` on lease pair.
  - `headless.run_task(..., review_service: SyncBackService | None = None, run_id: str | None = None)` — after `AgentFinished` (code 0) and service present: list changed (added/modified/deleted with counts), prompt via `input_fn`: `"Apply sync-back? Enter numbers (comma-separated), 'all', or blank to skip: "`. Parse: blank/`none` → skip; `all` → all changed; numbers → 1-based selection over the displayed combined list (added+modified+deleted in that order). Print applied/refused lines. Then optional git hook (Task 22 adds `on_applied` callback param — add the param here: `on_applied: Callable[[SyncBackResult], None] | None = None`, invoked after apply with hits).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_review.py
import json
from console.review import SyncBackService
from console.sync import snapshot_hashes


class FakeCmd:
    def __init__(self, listing): self.listing = listing
    def run(self, _c): return type("R", (), {"stdout": self.listing})()


class FakeDL:
    def __init__(self, p, c): self.path, self.content = p, c


class FakeBackend:
    def __init__(self, files): self.files = files
    def download_files(self, paths): return [FakeDL(p, self.files[p]) for p in paths]


class FakeSandbox:
    sandbox_id = "sb-1"
    def __init__(self, files): self.commands = FakeCmd("".join(f"/home/user/projects/{p}\n" for p in files))


class FakeLease:
    def __init__(self, backend, sandbox): self._pair = (sandbox, backend)
    def ensure_alive(self, restore_snapshot=None): return self._pair
    def get_or_create(self): return self._pair


def test_service_changed_and_apply(tmp_path):
    proj = tmp_path / "projects"; proj.mkdir()
    (proj / "a.py").write_bytes(b"v1")
    runs = tmp_path / "runs"; rdir = runs / "run-7"; rdir.mkdir(parents=True)
    (rdir / "baseline.json").write_text(json.dumps(snapshot_hashes(proj)))
    backend = FakeBackend({"/home/user/projects/a.py": b"v2", "/home/user/projects/b.py": b"new"})
    sandbox = FakeSandbox(["a.py", "b.py"])
    from console.settings import Settings
    svc = SyncBackService(FakeLease(backend, sandbox), Settings(runs_dir=runs), proj)
    changed = svc.changed_for("run-7")
    assert changed.modified == ["a.py"] and changed.added == ["b.py"]
    result = svc.apply("run-7", {"b.py"})
    assert result.applied == ["b.py"]
    assert (proj / "a.py").read_bytes() == b"v1"
    assert (proj / "b.py").read_bytes() == b"new"
```

```python
# tests/test_headless.py (append)
import pytest
from console.events import AgentFinished
from console.headless import RichEventDisplay, run_task
from rich.console import Console
import io


class SpyService:
    def __init__(self): self.applied = None
    def changed_for(self, run_id):
        from console.sync import ChangedFiles
        return ChangedFiles(added=["b.py"], modified=[], deleted=[], contents={})
    def apply(self, run_id, include):
        self.applied = include
        from console.sync import SyncBackResult
        return SyncBackResult(applied=sorted(include))


class FinishRunner:
    async def stream(self):
        yield AgentFinished(text="ok")
    async def resume(self, decision):
        if False: yield
    async def cancel(self): pass


@pytest.mark.asyncio
async def test_headless_review_prompt_all():
    svc = SpyService()
    display = RichEventDisplay(Console(file=io.StringIO(), force_terminal=False))
    code = await run_task("t", runner_factory=lambda req: FinishRunner(), display=display,
                            approval_mode="deny", input_fn=lambda _p="": "all",
                            review_service=svc, run_id="run-7")
    assert code == 0 and svc.applied == {"b.py"}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_review.py tests/test_headless.py -v`
Expected: FAIL (`ModuleNotFoundError: console.review`; no review flow)

- [ ] **Step 3: Implement console/review.py + headless flow**

```python
# console/review.py
"""Selective sync-back service shared by headless and TUI skins."""
from __future__ import annotations

import json
from pathlib import Path

from console import sync
from console.lease import SandboxLease
from console.settings import Settings
from console.sync import ChangedFiles, SyncBackResult


class SyncBackService:
    def __init__(self, lease: SandboxLease, settings: Settings, projects_dir: Path,
                 remote_root: str = "/home/user/projects"):
        self._lease = lease
        self._settings = settings
        self._projects = Path(projects_dir)
        self._remote = remote_root

    def _baseline(self, run_id: str) -> dict[str, str]:
        path = self._settings.expanded_runs_dir() / f"run-{run_id}" / "baseline.json"
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    def changed_for(self, run_id: str) -> ChangedFiles:
        sandbox, backend = self._lease.ensure_alive()
        return sync.list_changed(backend, sandbox, self._projects, self._remote,
                                 self._baseline(run_id))

    def apply(self, run_id: str, include: set[str]) -> SyncBackResult:
        sandbox, backend = self._lease.ensure_alive()
        return sync.apply_sync_back(backend, sandbox, self._projects, self._remote,
                                    self._baseline(run_id), include)
```

In `console/headless.py` `run_task`: add params `review_service=None, run_id=None, on_applied=None`. After the consume loop finishes with code 0 and `review_service is not None`: 

```python
changed = review_service.changed_for(run_id)
ordered = changed.added + changed.modified + changed.deleted
if ordered:
    for i, rel in enumerate(ordered, 1):
        display.console.print(f"  {i}. {rel}")
    answer = input_fn("Apply sync-back? Enter numbers (comma-separated), 'all', or blank to skip: ").strip()
    if answer.lower() == "all":
        include = set(ordered)
    elif answer:
        include = {ordered[int(n)-1] for n in answer.replace(",", " ").split() if n.isdigit() and 0 < int(n) <= len(ordered)}
    else:
        include = set()
    if include:
        result = review_service.apply(run_id, include)
        for rel in result.applied: display.console.print(f"applied {rel}")
        for rel, why in result.refused: display.console.print(f"refused {rel} ({why})")
        if on_applied is not None: on_applied(result)
```

`coding_agent.py` shim: build `SyncBackService(lease, settings, EXAMPLE_DIR/"projects")` and pass `review_service=svc, run_id=run_id, on_applied=<Task 22 hook or None>`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_review.py tests/test_headless.py tests/test_sync_back.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add console/review.py console/headless.py coding_agent.py tests/test_review.py tests/test_headless.py
git commit -m "feat(review): sync-back service + headless post-run review prompt"
```

---

### Task 20: TUI review screen (selective apply in the console)

**Files:**
- Create: `console/widgets/review.py`
- Modify: `console/app.py` (`review_service` param; post-finish review pump), `console/console.tcss` (review styles), `console/__main__.py` (pass service)
- Test: `tests/test_review.py` (append TUI test)

**Interfaces:**
- Produces: `widgets.review.ReviewScreen(ModalScreen[set[str] | None])` — `__init__(self, changed: ChangedFiles)`; `DataTable` columns `("", "File", "Change")` with explicit keys (Task 7 lesson), rows added/modified/deleted with `✓`/`○` include markers (default: all included); `space` toggles focused row; `enter` dismisses included set; `escape` dismisses `None` (skip). `BINDINGS = [("escape", "skip", "Skip")]` with `action_skip`.
- `OperatorConsole(..., review_service=None)`: in `_pump_stream`, after posting an `AgentFinished` event and when a service is present: `changed = service.changed_for(run_id)` (run_id from `controller.run_id`); if any changes: `result = await self.push_screen_wait(ReviewScreen(changed))`; if result: `sync_result = service.apply(run_id, result)`; `self.notify(f"Applied {len(sync_result.applied)} file(s), refused {len(sync_result.refused)}")`; `on_applied` hook param mirrors headless (Task 22).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_review.py (append)
import pytest
from console.app import OperatorConsole
from console.events import AgentFinished, AgentStatus
from console.runner import ScriptedRunner
from console.sync import ChangedFiles, SyncBackResult
from console.widgets.review import ReviewScreen

ENV = {"NEBIUS_API_KEY": "k", "NEBIUS_MODEL": "m",
       "NEBIUS_BASE_URL": "https://api.tokenfactory.uk-south1.nebius.com/v1",
       "E2B_API_KEY": "e"}


class SpyService:
    def __init__(self): self.applied = None
    def changed_for(self, run_id):
        return ChangedFiles(added=["b.py"], modified=["a.py"], deleted=[], contents={})
    def apply(self, run_id, include):
        self.applied = include
        return SyncBackResult(applied=sorted(include))


@pytest.mark.asyncio
async def test_tui_review_applies_selection():
    svc = SpyService()
    app = OperatorConsole(
        lambda req: ScriptedRunner([AgentFinished("done")]),
        env=ENV, review_service=svc)
    async with app.run_test() as pilot:
        app.query_one("#input").value = "task"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert isinstance(app.screen, ReviewScreen)
        await pilot.press("enter")
        await pilot.pause()
        assert svc.applied == {"b.py", "a.py"}
        assert app.controller.status == AgentStatus.FINISHED
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_review.py -v`
Expected: FAIL (`ModuleNotFoundError: console.widgets.review`)

- [ ] **Step 3: Implement widgets/review.py**

```python
# console/widgets/review.py
"""Selective sync-back review screen. UI layer: no langchain/deepagents/e2b."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

from console.sync import ChangedFiles


class ReviewScreen(ModalScreen[set[str] | None]):
    BINDINGS = [("escape", "skip", "Skip sync-back")]

    def __init__(self, changed: ChangedFiles):
        super().__init__()
        self._changed = changed
        self._rows: list[tuple[str, str]] = (
            [(p, "added") for p in changed.added]
            + [(p, "modified") for p in changed.modified]
            + [(p, "deleted") for p in changed.deleted]
        )
        self._included: set[str] = {p for p, _ in self._rows}

    def compose(self) -> ComposeResult:
        with Vertical(id="review"):
            yield Static("Sync back to host — space toggles, Enter applies, Esc skips", classes="title")
            table = DataTable(id="review-table")
            yield table

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        table.add_columns(("", ""), ("File", "File"), ("Change", "Change"))
        for path, change in self._rows:
            table.add_row("✓", path, change, key=path)
        table.focus()

    def on_key(self, event) -> None:
        if event.key == "space":
            table = self.query_one(DataTable)
            row = table.get_row_at(table.cursor_row)
            path = row[1]
            if path in self._included:
                self._included.discard(path)
                table.update_cell(table.cursor_row, "File", path)  # marker lives in col 0; refresh below
            else:
                self._included.add(path)
            marker = "✓" if path in self._included else "○"
            table.update_cell(table.cursor_row, 0, marker)
            event.prevent_default()
            event.stop()

    def on_data_table_row_selected(self, _event) -> None:
        self.dismiss(set(self._included))

    def action_skip(self) -> None:
        self.dismiss(None)
```

(Implementer note: DataTable `update_cell(row, column, value)` accepts int column indexes in 8.2.8 — verify against installed Textual; if int columns misbehave, store row keys and update by `(row_key, column_key)` with column keys `("mark","File","Change")` and row key = path. Enter on a DataTable fires `RowSelected` — keep that as the apply gesture; also bind `enter` action fallback if RowSelected doesn't fire under pilot.)

- [ ] **Step 4: Wire app + CSS**

`console/app.py`: `__init__` gains `review_service=None, on_applied=None`; `_pump_stream`: after `self._post(event)`, before approval handling:

```python
if isinstance(event, AgentFinished) and self.review_service is not None:
    run_id = self.controller.run_id
    if run_id:
        changed = self.review_service.changed_for(run_id)
        if changed.added or changed.modified or changed.deleted:
            picked = await self.push_screen_wait(ReviewScreen(changed))
            if picked:
                result = self.review_service.apply(run_id, picked)
                self.notify(f"Applied {len(result.applied)} file(s); refused {len(result.refused)}")
                if self._on_applied is not None:
                    self._on_applied(result)
```

Append to `console/console.tcss`: `#review { padding: 1 2; background: $surface; border: thick $accent; width: 80; height: auto; } #review .title { text-style: bold; }`. `console/__main__.py`: construct `SyncBackService(lease, settings, base/"projects")` and pass `review_service=svc` (demo mode: pass `None`).

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_review.py tests/test_app_smoke.py -v`
Expected: PASS (demo path unaffected: service is None in demo/tests that don't pass one)

- [ ] **Step 6: Commit**

```bash
git add console/widgets/review.py console/app.py console/console.tcss console/__main__.py tests/test_review.py
git commit -m "feat(review): TUI selective sync-back screen after finished runs"
```

---

### Task 21: Approval `edit` decisions (modal + runner)

**Files:**
- Modify: `console/runner.py` (`ApprovalDecision.edited_args`, `_resume_command` edit shape, `_pending_action_name`), `console/controller.py` (`approve(..., edited_args=None)`), `console/widgets/approval.py` (args editor + `ApprovalResult.edited_args`), `console/app.py` (pass edits through)
- Test: `tests/test_runner_real_interrupt.py` (append), `tests/test_app_smoke.py` (append modal edit test)

**Interfaces:**
- Produces: `ApprovalDecision(approve: bool, reason: str = "", edited_args: dict | None = None)`; `ApprovalResult(approve: bool, reason: str = "", edited_args: dict | None = None)`; `_resume_command(approve, reason, count=1, edited=None, action_name=None) -> Command`; `RealRunner._pending_action_name: str | None` set alongside `_pending_count` whenever an `ApprovalRequested` is yielded.

- [ ] **Step 1: Verify the installed HITL edit-decision shape (do not guess)**

Run: `grep -rn "edited_action\|\"edit\"" .venv/lib/python*/site-packages/langchain/agents/middleware/human_in_the_loop.py | head -20`
Expected: shows the edit decision dict shape (name/args keys) for the installed langchain version. Record the exact shape in the report; the implementation below assumes `{"type": "edit", "edited_action": {"name": <str>, "args": <dict>}}` — adjust key names to what the grep proves, nothing else.

- [ ] **Step 2: Write the failing tests**

```python
# tests/test_runner_real_interrupt.py (append)
from langgraph.types import Command
from console.runner import _resume_command


def test_resume_command_edit_shape():
    cmd = _resume_command(True, "", count=1, edited={"command": "ls -la"}, action_name="execute")
    assert isinstance(cmd, Command)
    decision = cmd.resume["decisions"][0]
    assert decision["type"] == "edit"
    assert decision["edited_action"]["args"] == {"command": "ls -la"}
    assert decision["edited_action"]["name"] == "execute"


def test_resume_command_edit_ignored_for_multi_action():
    cmd = _resume_command(True, "", count=2, edited={"command": "x"}, action_name="execute")
    assert [d["type"] for d in cmd.resume["decisions"]] == ["approve", "approve"]
```

```python
# tests/test_app_smoke.py (append)
import pytest
from textual.app import App
from textual.widgets import TextArea
from console.events import ApprovalRequested
from console.widgets.approval import ApprovalScreen


@pytest.mark.asyncio
async def test_approval_edit_button_returns_edited_args():
    req = ApprovalRequested("i1", [{"name": "execute", "args": {"command": "ls"}}], [])
    class A(App):
        def on_mount(self): self.push_screen(ApprovalScreen(req), self._got)
        def _got(self, r): self.result = r
    app = A()
    async with app.run_test() as pilot:
        area = app.screen.query_one("#edit-args", TextArea)
        area.text = '{"command": "ls -la"}'
        await pilot.click("#approve-edited")
        await pilot.pause()
        assert app.result.approve is True
        assert app.result.edited_args == {"command": "ls -la"}
```

- [ ] **Step 3: Implement runner + controller changes**

`console/runner.py`: `ApprovalDecision` gains `edited_args: dict | None = None`. `_resume_command`:

```python
def _resume_command(approve: bool, reason: str, count: int = 1,
                    edited: dict | None = None, action_name: str | None = None) -> Command:
    if edited is not None and count == 1:
        return Command(resume={"decisions": [{
            "type": "edit",
            "edited_action": {"name": action_name, "args": edited},
        }]})
    if approve:
        return Command(resume={"decisions": [{"type": "approve"}] * max(1, count)})
    return Command(resume={"decisions": [{
        "type": "reject",
        "message": reason or "User rejected this action. Do not retry it unless asked.",
    }] * max(1, count)})
```

In `stream()`/`resume()` loops where `_pending_count` is set, also set `self._pending_action_name = (e.actions[0].get("name") if e.actions else None)`. In `resume()`, pass `edited=decision.edited_args, action_name=getattr(self, "_pending_action_name", None)`.

`console/controller.py` `approve(self, approved: bool, reason: str = "", edited_args: dict | None = None)` → `ApprovalDecision(approve=approved, reason=reason, edited_args=edited_args)`.

- [ ] **Step 4: Implement modal edit UI**

`console/widgets/approval.py`: `ApprovalResult` gains `edited_args: dict | None = None`. In `compose`, when `len(self.request.actions) == 1`:

```python
import json as _json  # top of file
...
first = self.request.actions[0]
yield TextArea(_json.dumps(first.get("args", {}), indent=2), id="edit-args")
yield Button("Approve edited (e)", id="approve-edited", variant="primary")
```

Add `on_button_pressed` handling for `approve-edited` (extend existing handler): parse `TextArea.text` with `json.loads`; on `json.JSONDecodeError` → `self.notify("Edited args are not valid JSON", severity="error")` and return without dismissing; else `self.dismiss(ApprovalResult(approve=True, edited_args=parsed))`. Add binding `("e", "approve_edited", "Approve edited")` + `action_approve_edited` doing the same parse. (Key caveat from Task 8: with the TextArea focused, `e` types into it — the button click is the reliable path, hence the pilot clicks the button.)

`console/app.py` `_pump_stream`: `controller.approve(result.approve, result.reason, edited_args=getattr(result, "edited_args", None))`.

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_runner_real_interrupt.py tests/test_app_smoke.py -k "edit or approv" -v`
Expected: PASS (edit shape + modal edit; existing approval tests unaffected)

- [ ] **Step 6: Commit**

```bash
git add console/runner.py console/controller.py console/widgets/approval.py console/app.py tests/test_runner_real_interrupt.py tests/test_app_smoke.py
git commit -m "feat(approval): HITL edit decisions — modal args editor, edited_action resume"
```

---

### Task 22: Host-side git after sync-back

**Files:**
- Create: `console/hostgit.py`
- Modify: `coding_agent.py` (`on_applied` hook prints commit sha), `console/__main__.py` + `console/app.py` (`on_applied` param via `OperatorConsole(git_commit_fn=…)` — app notifies returned sha), `console/headless.py` (already accepts `on_applied` from Task 19; no change unless signature differs)
- Test: `tests/test_hostgit.py`

**Interfaces:**
- Produces:
  - `hostgit.ensure_identity(repo: Path) -> None` — sets local `user.name`/`user.email` (`coding-agent` / `coding-agent@localhost`) only when unset.
  - `hostgit.create_branch(repo: Path, branch: str) -> bool` — `git checkout -B <branch>`; False on git failure.
  - `hostgit.commit_applied(repo: Path, branch: str, message: str, files: list[str]) -> str | None` — ensure identity, create branch, `git add -- <files>` (existing paths) + `git add -A -- <deleted paths>` handled by caller passing deleted too (files list may include deletions; `git add -A -- paths` stages deletions), commit if anything staged, return `rev-parse HEAD` sha or `None`.
  - `hostgit.commit_if_enabled(settings: Settings, repo: Path, run_id: str, task: str, result: SyncBackResult) -> str | None` — `None` unless `settings.git_after_apply` and (applied or deleted non-empty); branch `coding-agent/<run_id>`, message `coding-agent run <run_id>: <task[:72]>`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_hostgit.py
import shutil
import subprocess

import pytest

from console.hostgit import commit_if_enabled, ensure_identity
from console.settings import Settings
from console.sync import SyncBackResult

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not available")


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.py").write_text("x=1\n")
    return tmp_path


def test_commit_if_enabled_creates_branch_and_commit(repo):
    settings = Settings(git_after_apply=True)
    sha = commit_if_enabled(settings, repo, "run-9", "do a thing",
                            SyncBackResult(applied=["a.py"]))
    assert sha and len(sha) >= 7
    branch = _git(repo, "branch", "--show-current").stdout.strip()
    assert branch == "coding-agent/run-9"
    log = _git(repo, "log", "--oneline").stdout
    assert "coding-agent run run-9" in log
    assert _git(repo, "config", "user.email").stdout.strip()


def test_commit_if_disabled_returns_none(repo):
    settings = Settings(git_after_apply=False)
    assert commit_if_enabled(settings, repo, "run-9", "t", SyncBackResult(applied=["a.py"])) is None


def test_ensure_identity_sets_defaults(repo):
    ensure_identity(repo)
    assert _git(repo, "config", "user.name").stdout.strip() == "coding-agent"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_hostgit.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'console.hostgit'`

- [ ] **Step 3: Implement console/hostgit.py**

```python
# console/hostgit.py
"""Host-side git after sync-back. Agent layer: subprocess git only, no textual."""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from console.settings import Settings
from console.sync import SyncBackResult


def _run(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True)


def ensure_identity(repo: Path) -> None:
    if not _run(repo, "config", "user.name").stdout.strip():
        _run(repo, "config", "user.name", "coding-agent")
    if not _run(repo, "config", "user.email").stdout.strip():
        _run(repo, "config", "user.email", "coding-agent@localhost")


def create_branch(repo: Path, branch: str) -> bool:
    return _run(repo, "checkout", "-B", branch).returncode == 0


def commit_applied(repo: Path, branch: str, message: str, files: list[str]) -> str | None:
    if not files:
        return None
    ensure_identity(repo)
    if not create_branch(repo, branch):
        logging.warning("hostgit: could not create branch %s", branch)
        return None
    _run(repo, "add", "-A", "--", *files)
    staged = _run(repo, "diff", "--cached", "--name-only").stdout.strip()
    if not staged:
        return None
    committed = _run(repo, "commit", "-q", "-m", message)
    if committed.returncode != 0:
        logging.warning("hostgit commit failed: %s", committed.stderr.strip())
        return None
    return _run(repo, "rev-parse", "HEAD").stdout.strip() or None


def commit_if_enabled(settings: Settings, repo: Path, run_id: str, task: str,
                      result: SyncBackResult) -> str | None:
    if not settings.git_after_apply:
        return None
    files = list(result.applied) + list(result.deleted)
    if not files:
        return None
    return commit_applied(repo, f"coding-agent/{run_id}",
                          f"coding-agent run {run_id}: {task[:72]}", files)
```

- [ ] **Step 4: Wire on_applied hooks**

`coding_agent.py`: build `def _after(result): sha = commit_if_enabled(settings, EXAMPLE_DIR, run_id, task, result); display.console.print(f"[green]Committed {sha}[/green]") if sha else None` and pass `on_applied=_after` to `run_task`. `console/__main__.py`: pass `on_applied` partial to `OperatorConsole` via new kwarg `git_commit_fn` (callable `(result) -> str | None`): define in `main()`:

```python
def _git_hook(result, _settings=settings, _run_id_holder=...):
    return commit_if_enabled(_settings, base, _current_run_id[0], task, result)
```

(run_id known only at runtime in TUI: read `app.controller.run_id` at call time — implement hook inside app instead: `OperatorConsole(git_after_apply: bool = False, git_repo: Path | None = None)`; app `_pump_stream` after apply: `if self._git_after_apply: sha = commit_if_enabled(Settings-like...)` — app must not import settings? app is UI layer; importing `console.hostgit` (agent layer, no textual) from app is same direction as existing `console.runner` import — acceptable. Pass a ready callable `on_applied(result, run_id) -> str|None` from `__main__` to keep app thin: `OperatorConsole(..., on_applied=lambda res, rid: commit_if_enabled(settings, base, rid, task, res))`; app calls `sha = self._on_applied(result, self.controller.run_id)` and notifies `Committed <sha7>`.)

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_hostgit.py tests/test_headless.py tests/test_review.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add console/hostgit.py console/headless.py console/app.py console/__main__.py coding_agent.py tests/test_hostgit.py
git commit -m "feat(git): host-side branch+commit after sync-back (opt-in via agent.yaml)"
```

---

## P5 — Packaging

### Task 23: Installable CLI (`coding-agent`), `--headless`, docs

**Files:**
- Modify: `pyproject.toml` (`[project.scripts]`, real `description`), `console/__main__.py` (`main_entry`, `--headless`, `--resume` already from Task 10 — keep), `README.md` (architecture + migration sections)
- Test: `tests/test_packaging.py`

**Interfaces:**
- Produces: console script `coding-agent = console.__main__:main_entry`; `main_entry() -> None` — if `--headless` in argv: strip it, `raise SystemExit(asyncio.run(coding_agent.main(rest)))`; else `main()`. Existing `python -m console [--demo] [task] [--resume ID]` unchanged.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_packaging.py
import subprocess
import tomllib
from pathlib import Path


def test_project_scripts_entry():
    data = tomllib.loads(Path("pyproject.toml").read_text())
    assert data["project"]["scripts"]["coding-agent"] == "console.__main__:main_entry"
    assert data["project"]["description"] != "Add your description here"


def test_installed_entry_help():
    out = subprocess.run(["uv", "run", "coding-agent", "--help"],
                         capture_output=True, text=True, timeout=180)
    assert out.returncode == 0
    assert "--headless" in out.stdout and "--demo" in out.stdout
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_packaging.py -v`
Expected: FAIL (no `[project.scripts]`; entry not found)

- [ ] **Step 3: Implement packaging + entry**

`pyproject.toml`: set `description = "Interactive E2B coding agent with Textual operator console"` and add:

```toml
[project.scripts]
coding-agent = "console.__main__:main_entry"
```

`console/__main__.py`: add `--headless` argument handling at the top of `main()` (before sentinel/factory setup):

```python
def main_entry() -> None:
    import sys
    if "--headless" in sys.argv[1:]:
        argv = [a for a in sys.argv[1:] if a != "--headless"]
        import asyncio
        import coding_agent
        raise SystemExit(asyncio.run(coding_agent.main(argv)))
    main()
```

Add `parser.add_argument("--headless", action="store_true", help="run headless (Rich) instead of the TUI")` to the existing parser too (so `--help` documents it in TUI mode and `main_entry`'s strip stays consistent — when `--headless` reaches `main()` via `python -m console`, treat it like `main_entry`: delegate). Simplest correct structure: at top of `main()`, `if "--headless" in sys.argv: main_entry(); return` guard against recursion by removing the flag before delegating (as shown).

`README.md`: append two sections (append-only, after the Operator Console section from Task 12 of the console plan):

```markdown
## Architecture (one spine, two skins)

Settings (console/settings.py: .env secrets + agent.yaml) -> SandboxLease (E2B, create-once/reconnect) ->
RealRunner (console/spine.py factory, policy-driven approvals) -> AgentEvent stream ->
journal (<runs>/<run-id>/journal.jsonl) -> Textual console | Rich headless display.
coding_agent.py is a thin shim over the same spine; sync lives in console/sync.py
(traversal-guarded, selective sync-back with host-hash conflict refusal).

## Entry points

    uvx coding-agent "Write tests for main.py"        # TUI
    uvx coding-agent --headless "Write tests for main.py"
    uv run python -m console --demo                   # zero-cost scripted demo
    uv run python coding_agent.py "task"              # legacy headless shim (same runtime)
    uv run python -m console --resume <run-id>        # resume a journalled run
    uv run python coding_agent.py --rollback <run-id> # restore pre-run snapshot

Models: /models lists Nebius aliases, /model <alias> switches for the next run.
Config: secrets in .env (see .env.example), non-secrets in agent.yaml (see agent.yaml.example).
Migration: coding_agent.py no longer constructs models at import time or owns sandbox
globals; create_coding_agent() was removed — use console.spine.make_real_runner_factory.
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_packaging.py -v && uv run coding-agent --help | head -20`
Expected: PASS; help exits 0 and lists `--demo`, `--resume`, `--headless`

- [ ] **Step 5: Full-suite gate + commit**

Run: `uv run pytest -q`
Expected: PASS (all suites green)

```bash
git add pyproject.toml console/__main__.py README.md tests/test_packaging.py
git commit -m "feat(packaging): coding-agent console script, --headless entry, architecture docs"
```

---

## Self-Review

**Spec coverage** (spec: `docs/superpowers/specs/2026-12-10-complete-coding-agent-design.md`)

- Hard constraints (E2B only, current providers, headless CLI preserved) → Global Constraints + Tasks 6/8/23.
- Principle 1 one spine/two skins → Tasks 5–8 (lease, spine factory, journal, shim) + dedupe in Tasks 1/5/8.
- Principle 2 journal-first → Task 7 (journal), Task 10 (controller journaling + registry).
- Principle 3 selective sync-back → Tasks 17–20; host-hash snapshot dependency from Task 10/18 (factory baseline) as spec §8 requires.
- Principle 4 policy-driven tools → Tasks 13–14; headless approvals (deny/prompt) in Tasks 8/13.
- G1 shim → Task 8. G2 selective copy-back → Tasks 17/19/20. G3 MCP opt-in gated-by-default → Task 14. G4 embeddings deferred → RepoMap Task 15 is AST/grep only.
- P0: sync guard T1 · settings T2 · subagent raise T3 · skill path T3 · dep hygiene T4.
- P1: shared runtime T5/T6 · headless shim T8 · dedupe T1/T5/T8 (`console/sandbox.py` deleted T5, `coding_agent._upload_*` deleted T8).
- P2: checkpointer+registry T10 · journal T7/T10 · retry T9 · lease hardening T11 · error taxonomy T9 · graceful cancel T12.
- P3: ToolProvider T13 · MCP T14 · RepoMap T15 · subagent registry T16 · memory T16.
- P4: selective sync-back T17/T19/T20 · rollback T18 · approval edit T21 · host git T22.
- P5: console script T23 · docs/examples T2/T23.
- Deferred (spec §7) honored: no evals/cost dashboards (journal hooks only), no embeddings, no local exec, no new providers, no multi-session UI.

**Placeholder scan:** No TBD/TODO/later-step placeholders. Three deliberate verification steps replace guessing where installed-library APIs must be confirmed at execution time: Task 10 Step 2 (`AsyncSqliteSaver` import), Task 14 Step 1 (MCP client API), Task 21 Step 1 (HITL edit shape) — each names the exact command and what to record. Live-path items that cannot be verified offline (checkpoint continuation across processes, live MCP server, real E2B lease reconnect) are called out as human smoke gates in their phase gates, matching the console plan's precedent.

**Type consistency:** `RunRequest(task, run_id, model_alias=None, resume_only=False)` — defined Task 6, consumed Tasks 10/11/19. `Settings` fields/env names fixed in Task 2 (`default_model_alias` ← yaml `default_model`). `ToolEntry(name, tool, policy)`, `gated_interrupt_on(entries)`, provider `async load(settings)` — Tasks 13/14/16. `SandboxLease.get_or_create/ensure_alive(snapshot_now)/close/remember/sandbox_id` — Tasks 5/11. `JournalWriter.write/close`, `read_events`, `replay` — Task 7, consumed Tasks 8/10/19. `SyncBackService.changed_for(run_id)/apply(run_id, include)` — Task 19, consumed Task 20. `AgentError(message, kind, guidance)` — Task 9, displayed Tasks 8/9. `ApprovalDecision(approve, reason, edited_args)` / `_resume_command(approve, reason, count, edited, action_name)` — Task 21.

**Known follow-ups (not in this plan):** live-E2B smoke before Task 8 and before merge; live MCP server smoke after Task 14; approval-preview markup escaping (console final-review Minor); eval/cost dashboards on journal hooks (deferred by spec); embeddings revisit on RepoMap evidence (G4).







