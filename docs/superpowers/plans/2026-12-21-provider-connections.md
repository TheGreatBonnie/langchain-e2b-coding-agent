# Provider Connections (`/provider`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** OpenCode-style “connect an integration” for the operator console: `/provider` captures an API key in-TUI, persists it in SQLite, discovers the provider’s models live, and feeds the existing `/model` picker (now grouped by provider, with Recent/Favorites and `ctrl+a`/`ctrl+f`).

**Architecture:** A dependency-free provider registry + merge logic in `console/models.py` (`discover()` gains stored connections and a discovered-model cache as inputs; `runner.build_chat_model` stays the only LangChain construction point). `console/session_store.py` gains `connections`/`discovered_models`/`favorites`/`recent_picks` tables in the existing `sessions.db`. New `console/connections.py` validates+discovers via stdlib `urllib` off-loop. New palette screens in `console/widgets/provider_select.py` mirror `model_select.py`; the app’s `_refresh_models()` re-runs discovery after connect/disconnect.

**Tech Stack:** Python 3.11, Textual 8.2.8, existing LangChain/`ChatOpenAI` spine, SQLite (stdlib), pytest + pytest-asyncio (auto mode). **No new dependencies.**

**Spec:** `docs/superpowers/specs/2026-12-21-provider-connections-design.md`

## Global Constraints

- Storage lives at `$CODING_AGENT_HOME/sessions.db`, default `~/.config/coding-agent/sessions.db`; DB file mode `0600`. Storage failure must never block a run (degrade + warn, exactly like the existing store).
- Credential precedence (OpenCode semantics): **saved connection > env var**. Existing `.env`-only Nebius behavior is preserved byte-for-byte at the env-pair level.
- Keys are host-side only: never uploaded to E2B, never logged, never rendered back (lists show “connected” only); error text must never contain a key.
- `/connect` keeps meaning “sandbox connection status”. The new command is `/provider` (registry entry in `console/commands.py`).
- Built-in connect forms are **API-key-only** (OpenCode parity): endpoints live in the `PROVIDERS` registry; a Base URL field exists **only** in the Custom form. Nebius discovery fans out across its region endpoints and the cache stores a per-model base URL.
- Model refs are `provider/model` (split on first `/`). Bare legacy aliases (`deepseek-pro`) still resolve as `nebius/<alias>` so saved sessions/`--continue` keep working. Intentional test-expectation changes (refs): `tests/test_models.py` key-set assertion, `tests/test_model_select.py` current/picked values, `tests/test_app_smoke.py` model-switch assertions (`/model deepseek-flash` still works as input; `sel.alias` becomes `"nebius/deepseek-flash"`). `DEFAULT_ALIAS` becomes `"nebius/deepseek-pro"` so constant-based assertions still pass.
- One connection per provider in v1 (reconnect replaces the key). No OAuth, no native Anthropic/Google packages, no multi-account, no models.dev.
- Stage only named files per commit; never `git add .`. `coding_agent.py` and `opencode.json` working-tree changes are the user’s — do not stage them. `docs/` is gitignored: `git add -f` for spec/plan files.
- Demo mode (`--demo`) ignores providers entirely and must keep working with no keys/connections.

---

### Task 1: Connection store tables + API

**Files:**
- Modify: `console/session_store.py` (schema in `SessionStore.__init__`; new methods after `latest()`)
- Modify: `console/models.py` (add `ConnectionRecord` dataclass only — no behavior change)
- Test: `tests/test_connections_store.py` (create)

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `ConnectionRecord(provider_id: str, display_name: str, kind: str, base_url: str, api_key: str)` — frozen dataclass in `console/models.py`; `kind` is `"builtin"` or `"custom"`.
  - `SessionStore.save_connection(record: ConnectionRecord) -> None` — upsert by `provider_id`.
  - `SessionStore.connections() -> list[ConnectionRecord]` — all rows, `ORDER BY display_name`.
  - `SessionStore.delete_connection(provider_id: str) -> None` — deletes the connection **and** its `discovered_models` rows.
  - `SessionStore.replace_discovered(provider_id: str, models: Mapping[str, str]) -> None` — replaces that provider’s cache atomically; mapping is model_id → serving base_url.
  - `SessionStore.discovered_models() -> dict[str, dict[str, str]]` — provider_id → {model_id: base_url}.
  - `SessionStore.toggle_favorite(model_ref: str) -> bool` — returns new state (True = now favorite).
  - `SessionStore.favorites() -> list[str]` — refs, oldest first.
  - `SessionStore.record_pick(model_ref: str) -> None` — upsert + prune to newest 20.
  - `SessionStore.recent_picks(limit: int = 20) -> list[str]` — MRU first.
  - All methods no-op/`[]`/`False` when `self._conn is None` (ephemeral store), matching the existing pattern.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_connections_store.py
import os, stat
from console.models import ConnectionRecord
from console.session_store import SessionStore


def _store(tmp_path):
    return SessionStore(tmp_path / "s.db")


def test_connection_crud_and_replace(tmp_path):
    s = _store(tmp_path)
    s.save_connection(ConnectionRecord("openrouter", "OpenRouter", "builtin",
                                       "https://openrouter.ai/api/v1", "sk-or-1"))
    s.save_connection(ConnectionRecord("openai", "OpenAI", "builtin",
                                       "https://api.openai.com/v1", "sk-1"))
    assert [c.provider_id for c in s.connections()] == ["openai", "openrouter"]
    s.save_connection(ConnectionRecord("openai", "OpenAI", "builtin",
                                       "https://api.openai.com/v1", "sk-2"))
    conns = {c.provider_id: c for c in s.connections()}
    assert conns["openai"].api_key == "sk-2"  # reconnect replaces
    s.close()


def test_discovered_replace_and_delete_cascades(tmp_path):
    s = _store(tmp_path)
    s.replace_discovered("openrouter", {"a/b": "https://x/v1", "c/d": "https://x/v1"})
    s.replace_discovered("openrouter", {"e/f": "https://y/v1"})
    assert s.discovered_models() == {"openrouter": {"e/f": "https://y/v1"}}
    s.save_connection(ConnectionRecord("openrouter", "OpenRouter", "builtin", "https://x/v1", "k"))
    s.delete_connection("openrouter")
    assert s.connections() == [] and s.discovered_models() == {}
    s.close()


def test_favorites_toggle_and_recent_mru_prune(tmp_path):
    s = _store(tmp_path)
    assert s.toggle_favorite("openrouter/a") is True
    assert s.toggle_favorite("openrouter/a") is False
    assert s.toggle_favorite("openrouter/b") is True
    assert s.favorites() == ["openrouter/b"]
    for i in range(25):
        s.record_pick(f"openrouter/m{i}")
    s.record_pick("openrouter/m0")  # MRU bump
    recent = s.recent_picks()
    assert recent[0] == "openrouter/m0" and len(recent) == 20
    s.close()


def test_db_file_mode_0600(tmp_path):
    db = tmp_path / "s.db"
    _store(tmp_path).close()
    assert stat.S_IMODE(os.stat(db).st_mode) == 0o600
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_connections_store.py -v`
Expected: FAIL (`ConnectionRecord` import / missing methods).

- [ ] **Step 3: Implement**

In `console/models.py` add after `ModelSpec`:

```python
@dataclass(frozen=True)
class ConnectionRecord:
    provider_id: str
    display_name: str
    kind: str            # "builtin" | "custom"
    base_url: str
    api_key: str
```

In `SessionStore.__init__`, after the `sessions` CREATE TABLE (same try block), `chmod 0o600` the file, and create:

```sql
CREATE TABLE IF NOT EXISTS connections (
    provider_id TEXT PRIMARY KEY, display_name TEXT, kind TEXT,
    base_url TEXT, api_key TEXT, created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS discovered_models (
    provider_id TEXT, model_id TEXT, base_url TEXT, fetched_at REAL,
    PRIMARY KEY(provider_id, model_id));
CREATE TABLE IF NOT EXISTS favorites (
    model_ref TEXT PRIMARY KEY, created_at REAL);
CREATE TABLE IF NOT EXISTS recent_picks (
    model_ref TEXT PRIMARY KEY, picked_at REAL);
```

```python
import os as _os  # top of module with other imports
# in __init__ after mkdir/connect:
try:
    _os.chmod(self.db_path, 0o600)
except OSError:
    pass
```

Add the nine methods following the existing `create_or_update` guard/clock pattern (`time.time()`), e.g.:

```python
def save_connection(self, record) -> None:
    if self._conn is None:
        return
    now = time.time()
    self._conn.execute(
        "INSERT INTO connections VALUES (?,?,?,?,?,?,?) "
        "ON CONFLICT(provider_id) DO UPDATE SET display_name=excluded.display_name,"
        " kind=excluded.kind, base_url=excluded.base_url, api_key=excluded.api_key,"
        " updated_at=excluded.updated_at",
        (record.provider_id, record.display_name, record.kind,
         record.base_url.rstrip("/"), record.api_key, now, now))
    self._conn.commit()
```

`record_pick`: upsert `picked_at`, then `DELETE FROM recent_picks WHERE model_ref NOT IN (SELECT model_ref FROM recent_picks ORDER BY picked_at DESC LIMIT 20)`, commit.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_connections_store.py tests/test_session_store.py -v`
Expected: PASS (old store tests unchanged).

- [ ] **Step 5: Commit**

```bash
git add console/models.py console/session_store.py tests/test_connections_store.py
git commit -m "feat(console): connection store tables (connections/discovered/favorites/recent) in sessions.db"
```

---

### Task 2: Provider registry, discover() merge, refs, key resolution

**Files:**
- Modify: `console/models.py` (registry; `ModelSpec` fields; `discover`/`resolve` signatures; `DEFAULT_ALIAS`; one-line key change)
- Modify: `console/runner.py:507-515` (`build_chat_model` key resolution + error hint)
- Test: `tests/test_models.py` (update the one key-set assertion; add merge tests)

**Interfaces:**
- Consumes: `ConnectionRecord` (Task 1).
- Produces:
  - `ProviderSpec(id: str, name: str, endpoints: tuple[str, ...], env_keys: tuple[str, ...])` frozen dataclass.
  - `PROVIDERS: dict[str, ProviderSpec]` with exactly `nebius` (endpoints = the three Token Factory region bases uk-south1/us-north1/eu-south1, `("NEBIUS_API_KEY",)`), `openrouter` (`("https://openrouter.ai/api/v1",)`, `("OPENROUTER_API_KEY",)`), `openai` (`("https://api.openai.com/v1",)`, `("OPENAI_API_KEY",)`).
  - `provider_endpoints(provider_id: str, env) -> tuple[str, ...]` — registry endpoints; for `nebius`, a set `NEBIUS_BASE_URL` env value is prepended (deduped, trailing slash stripped).
  - `ModelSpec` gains `provider_id: str = "nebius"` and `api_key: str | None = None` (defaults keep every existing construction valid).
  - `DEFAULT_ALIAS = "nebius/deepseek-pro"`.
  - `discover(env, connections=(), discovered=None) -> dict[str, ModelSpec]` — keys are refs; `discovered` is `Mapping[provider_id, Mapping[model_id, base_url]]`. Curated Nebius entries as today (refs `nebius/<alias>`, region bases preserved); then, for each `ConnectionRecord`, discovered models become specs (`alias=ref`, `model=upstream id`, `base_url=` the cached per-model base, `api_key=record.api_key`, `api_key_env=` first env key of the builtin or `""` for customs). Curated wins on ref collision. Pure: no I/O, no network.
  - `resolve(ref, env, connections=(), discovered=None) -> ModelSpec` — accepts refs and bare legacy aliases (`deepseek-pro` → `nebius/deepseek-pro`); `UnknownModelError` lists valid refs.
  - `build_chat_model(spec, env)`: `key = spec.api_key or env.get(spec.api_key_env)`; missing-key error keeps the env var name in the message and adds `run /provider to connect {spec.provider_id}`.

- [ ] **Step 1: Update + add failing tests**

In `tests/test_models.py`, change the key-set assertion to refs, then append:

```python
def test_discover_keys_are_refs():
    specs = discover(ENV)
    assert set(specs) == {"nebius/deepseek-pro", "nebius/deepseek-flash"}
    assert specs["nebius/deepseek-flash"].provider_id == "nebius"


def test_discover_merges_connections_and_discovered():
    from console.models import ConnectionRecord
    conn = ConnectionRecord("openrouter", "OpenRouter", "builtin",
                            "https://openrouter.ai/api/v1", "sk-or")
    specs = discover(ENV, connections=[conn],
                     discovered={"openrouter": {"anthropic/claude-x": "https://openrouter.ai/api/v1",
                                                "deepseek/deepseek-chat": "https://openrouter.ai/api/v1"}})
    assert specs["openrouter/anthropic/claude-x"].model == "anthropic/claude-x"
    assert specs["openrouter/anthropic/claude-x"].api_key == "sk-or"
    assert specs["openrouter/deepseek/deepseek-chat"].base_url == "https://openrouter.ai/api/v1"


def test_discovered_nebius_models_keep_their_region_base():
    from console.models import ConnectionRecord
    conn = ConnectionRecord("nebius", "Nebius Token Factory", "builtin",
                            "https://api.tokenfactory.uk-south1.nebius.com/v1", "k")
    specs = discover({}, connections=[conn], discovered={"nebius": {
        "deepseek-ai/DeepSeek-V4.1-Flash-1017": "https://api.tokenfactory.us-north1.nebius.com/v1",
        "zai-org/GLM-5.3-Flash": "https://api.tokenfactory.eu-south1.nebius.com/v1"}})
    assert specs["nebius/deepseek-ai/DeepSeek-V4.1-Flash-1017"].base_url.endswith("us-north1.nebius.com/v1")
    assert specs["nebius/zai-org/GLM-5.3-Flash"].base_url.endswith("eu-south1.nebius.com/v1")


def test_provider_endpoints_put_env_override_first():
    from console.models import PROVIDERS, provider_endpoints
    assert provider_endpoints("nebius", {}) == PROVIDERS["nebius"].endpoints
    eps = provider_endpoints("nebius", {"NEBIUS_BASE_URL": "https://custom.example/v1/"})
    assert eps[0] == "https://custom.example/v1" and len(eps) == 4


def test_resolve_accepts_ref_and_bare_legacy_alias():
    assert resolve("nebius/deepseek-pro", ENV).model == ENV["NEBIUS_MODEL"]
    assert resolve("deepseek-pro", ENV).model == ENV["NEBIUS_MODEL"]


def test_build_chat_model_prefers_spec_key_over_env():
    from console.runner import build_chat_model
    spec = ModelSpec(alias="openrouter/x", model="x", base_url="https://h/v1",
                     api_key_env="OPENROUTER_API_KEY", provider_id="openrouter", api_key="sk-spec")
    model = build_chat_model(spec, {"OPENROUTER_API_KEY": "sk-env"})
    assert model.openai_api_key.get_secret_value() == "sk-spec"
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_models.py -v`
Expected: FAIL (refs/merge/provider_id missing; `test_build_chat_model_*` still pass).

- [ ] **Step 3: Implement**

`console/models.py` changes, keeping the curated block’s env logic identical except keys/specs become refs:

```python
DEFAULT_ALIAS = "nebius/deepseek-pro"

@dataclass(frozen=True)
class ProviderSpec:
    id: str
    name: str
    endpoints: tuple[str, ...]   # primary first; discovery tries in order
    env_keys: tuple[str, ...]

_NEVER = "https://api.tokenfactory.{region}.nebius.com/v1"
PROVIDERS: dict[str, ProviderSpec] = {
    "nebius": ProviderSpec("nebius", "Nebius Token Factory", (
        _NEVER.format(region="uk-south1"),
        _NEVER.format(region="us-north1"),
        _NEVER.format(region="eu-south1"),
    ), ("NEBIUS_API_KEY",)),
    "openrouter": ProviderSpec("openrouter", "OpenRouter",
                               ("https://openrouter.ai/api/v1",),
                               ("OPENROUTER_API_KEY",)),
    "openai": ProviderSpec("openai", "OpenAI",
                           ("https://api.openai.com/v1",),
                           ("OPENAI_API_KEY",)),
}


def provider_endpoints(provider_id: str, env) -> tuple[str, ...]:
    eps = PROVIDERS[provider_id].endpoints
    if provider_id == "nebius":
        override = (env.get("NEBIUS_BASE_URL") or "").strip().rstrip("/")
        if override and override not in eps:
            return (override, *eps)
    return eps
```

`ModelSpec` gains the two defaulted fields. `discover()`:

```python
def discover(env, connections=(), discovered=None):
    specs = {}
    model, base = env.get("NEBIUS_MODEL"), env.get("NEBIUS_BASE_URL")
    if model and base:
        specs[DEFAULT_ALIAS] = ModelSpec(DEFAULT_ALIAS, model, base.rstrip("/"))
    for alias, prefix in _ALIAS_ENV_PREFIX.items():
        model, base = env.get(f"{prefix}_MODEL"), env.get(f"{prefix}_BASE_URL")
        if model and base:
            ref = f"nebius/{alias}"
            specs[ref] = ModelSpec(ref, model, base.rstrip("/"))
    discovered = discovered or {}
    for conn in connections:
        builtin = PROVIDERS.get(conn.provider_id)
        env_key = builtin.env_keys[0] if builtin else ""
        for model_id, base in discovered.get(conn.provider_id, {}).items():
            ref = f"{conn.provider_id}/{model_id}"
            if ref in specs:  # curated wins (Nebius region bases)
                continue
            specs[ref] = ModelSpec(ref, model_id, base.rstrip("/"),
                                   api_key_env=env_key, provider_id=conn.provider_id,
                                   api_key=conn.api_key)
    return specs
```

`resolve()` normalizes a bare name to `nebius/<name>` when it contains no `/`, then looks up in the same merged `discover(...)`.

`runner.build_chat_model`:

```python
def build_chat_model(spec: ModelSpec, env):
    from langchain_openai import ChatOpenAI
    key = spec.api_key or env.get(spec.api_key_env)
    if not key:
        raise ValueError(
            f"no API key for model '{spec.alias}': run /provider to connect "
            f"{spec.provider_id}, or set {spec.api_key_env} in .env")
    return ChatOpenAI(model=spec.model, base_url=spec.base_url, api_key=key,
                      temperature=0, streaming=True)
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_models.py -v`
Expected: PASS (including the two pre-existing `build_chat_model` tests — the missing-key message still contains `NEBIUS_API_KEY`).

- [ ] **Step 5: Commit**

```bash
git add console/models.py console/runner.py tests/test_models.py
git commit -m "feat(console): provider registry + discover() merge of saved connections/discovered models (provider/model refs)"
```

---

### Task 3: Discovery client (`fetch_models`)

**Files:**
- Create: `console/connections.py`
- Test: `tests/test_connections.py` (create)

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `class ProviderDiscoveryError(Exception)` with `.status: int | None` and message free of the API key.
  - `fetch_models(base_url: str, api_key: str, *, timeout: float = 10.0, opener=None) -> list[str]` — `GET {base_url.rstrip('/')}/models`, header `Authorization: Bearer <key>`; parses `{"data": [{"id": …}, …]}`; returns sorted unique ids. `opener(url, headers, timeout) -> bytes` is injectable for tests (default: `urllib.request.urlopen` with a built `Request`). Raises `ProviderDiscoveryError` on HTTP error, timeout/URL error, malformed JSON, or an empty id list.
  - `fetch_models_multi(endpoints: Iterable[str], api_key: str, *, timeout: float = 10.0, opener=None) -> dict[str, str]` — tries `fetch_models` on each endpoint in order, unions into model_id → serving base (first endpoint wins duplicates); per-endpoint failures tolerated if ≥1 succeeds; raises the first endpoint’s `ProviderDiscoveryError` only when every endpoint fails. This is the Nebius multi-region path.

- [ ] **Step 1: Write failing tests**

```python
# tests/test_connections.py
import json
import urllib.error
import pytest
from console.connections import ProviderDiscoveryError, fetch_models


def _opener(payload, seen=None):
    def open_(url, headers, timeout):
        if seen is not None:
            seen.update(url=url, headers=headers, timeout=timeout)
        return json.dumps(payload).encode()
    return open_


def test_fetch_models_parses_openai_shape_and_sends_bearer():
    seen = {}
    ids = fetch_models("https://openrouter.ai/api/v1/", "sk-secret",
                       opener=_opener({"data": [{"id": "b"}, {"id": "a"}, {"id": "a"}]}, seen))
    assert ids == ["a", "b"]
    assert seen["url"] == "https://openrouter.ai/api/v1/models"
    assert seen["headers"]["Authorization"] == "Bearer sk-secret"


def test_fetch_models_http_error_hides_key():
    def boom(url, headers, timeout):
        raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)
    with pytest.raises(ProviderDiscoveryError) as exc:
        fetch_models("https://h/v1", "sk-secret", opener=boom)
    assert exc.value.status == 401 and "sk-secret" not in str(exc.value)


def test_fetch_models_rejects_empty_and_malformed():
    with pytest.raises(ProviderDiscoveryError):
        fetch_models("https://h/v1", "k", opener=_opener({"data": []}))
    with pytest.raises(ProviderDiscoveryError):
        fetch_models("https://h/v1", "k", opener=lambda u, h, t: b"not json")


def test_fetch_models_multi_unions_regions_and_tolerates_partial_failure():
    from console.connections import fetch_models_multi

    def by_region(url, headers, timeout):
        if "eu-south1" in url:
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)
        region = "uk-south1" if "uk-south1" in url else "us-north1"
        payload = {"uk-south1": ["shared", "uk-only"],
                   "us-north1": ["shared", "us-only"]}[region]
        return json.dumps({"data": [{"id": m} for m in payload]}).encode()

    found = fetch_models_multi(
        ["https://api.tokenfactory.uk-south1.nebius.com/v1",
         "https://api.tokenfactory.us-north1.nebius.com/v1",
         "https://api.tokenfactory.eu-south1.nebius.com/v1"],
        "k", opener=by_region)
    assert found == {
        "shared": "https://api.tokenfactory.uk-south1.nebius.com/v1",  # first wins
        "uk-only": "https://api.tokenfactory.uk-south1.nebius.com/v1",
        "us-only": "https://api.tokenfactory.us-north1.nebius.com/v1",
    }


def test_fetch_models_multi_all_fail_raises_first_error():
    from console.connections import fetch_models_multi

    def boom(url, headers, timeout):
        raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)

    with pytest.raises(ProviderDiscoveryError) as exc:
        fetch_models_multi(["https://a/v1", "https://b/v1"], "k", opener=boom)
    assert exc.value.status == 401 and "https://a/v1" in str(exc.value)
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_connections.py -v`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement**

```python
"""Validate a provider connection + discover its models (OpenAI-compatible GET /models)."""
from __future__ import annotations
import json
import urllib.error
import urllib.request


class ProviderDiscoveryError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _default_opener(url, headers, timeout):
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - user-configured provider URL
        return resp.read()


def fetch_models(base_url, api_key, *, timeout=10.0, opener=None):
    url = base_url.rstrip("/") + "/models"
    headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
    open_ = opener or _default_opener
    try:
        raw = open_(url, headers, timeout)
    except urllib.error.HTTPError as exc:
        raise ProviderDiscoveryError(
            f"provider rejected the key (HTTP {exc.code}) at {url}", status=exc.code) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderDiscoveryError(f"could not reach {url}: {exc}") from exc
    try:
        payload = json.loads(raw.decode("utf-8", "replace"))
        ids = sorted({str(d["id"]) for d in payload["data"]})
    except Exception as exc:  # noqa: BLE001 - malformed upstream payload
        raise ProviderDiscoveryError(f"unexpected /models response from {url}") from exc
    if not ids:
        raise ProviderDiscoveryError(f"provider at {url} returned no models")
    return ids


def fetch_models_multi(endpoints, api_key, *, timeout=10.0, opener=None):
    """Try each endpoint; union model_id -> serving base (first wins).

    Raises the first endpoint's error only when every endpoint fails."""
    found: dict[str, str] = {}
    first_error: ProviderDiscoveryError | None = None
    for base in endpoints:
        try:
            ids = fetch_models(base, api_key, timeout=timeout, opener=opener)
        except ProviderDiscoveryError as exc:
            if first_error is None:
                first_error = exc
            continue
        for model_id in ids:
            found.setdefault(model_id, base.rstrip("/"))
    if not found:
        raise first_error or ProviderDiscoveryError("no endpoints configured")
    return found
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_connections.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add console/connections.py tests/test_connections.py
git commit -m "feat(console): GET /models discovery client (stdlib urllib, injectable transport)"
```

---

### Task 4: `/provider` screens + command

**Files:**
- Create: `console/widgets/provider_select.py`
- Modify: `console/commands.py` (registry entry)
- Test: `tests/test_provider_select.py` (create, pilot-based)

**Interfaces:**
- Consumes: `PROVIDERS`, `ConnectionRecord`, `provider_endpoints` (Tasks 1–2); `fetch_models_multi`, `ProviderDiscoveryError` (Task 3); store methods `save_connection`, `replace_discovered`, `delete_connection` (Task 1).
- Produces:
  - `ProviderRow(provider_id, name, base_url, kind, connected)` frozen dataclass in the widget module.
  - `ProviderSelectScreen(rows: list[ProviderRow], *, store, env, fetch_models_fn=fetch_models_multi)` — palette modal modeled on `ModelSelectScreen`. Groups: *Popular* (builtin rows, registry order), *Custom* (custom rows), plus a trailing `+ Custom provider…` row (id `__custom__`). Connected rows prefixed `✓ `. Enter on unconnected → pushes `ProviderConnectScreen`; Enter on connected → pushes `ProviderAccountScreen`. Dismisses with the provider id string on successful connect, `"__custom__"` never escapes (handled internally), `None` on cancel.
  - `ProviderConnectScreen(provider_id, name, *, kind, store, env, fetch_models_fn)` — title `Connect <name>`. **Builtins: API key only** (password `Input`, id `provider-key`, no Base URL field — endpoints from `provider_endpoints(provider_id, env)`). **Custom only:** Name (`provider-name`) + API key + Base URL (`provider-base`) fields. Empty key + env credential present → uses the env key (placeholder hints “env key present — leave blank to use it”). Submit: `await asyncio.to_thread(fetch_models_fn, endpoints, key)` where endpoints is the registry tuple (builtin) or `(base,)` (custom); success → `store.save_connection(ConnectionRecord(provider_id, name, kind, endpoints[0], key))` + `store.replace_discovered(provider_id, models_dict)`, dismiss(provider_id); `ProviderDiscoveryError` → inline `Static` error (id `provider-error`), nothing saved. Busy state: disable submit, label `Connecting…`.
  - `ProviderAccountScreen(provider_id, name)` — dismisses `"replace"` or `"disconnect"`; the select screen acts: replace → `ProviderConnectScreen` (same provider, current base prefilled); disconnect → `store.delete_connection`, dismiss(provider_id) is **not** used — instead it pops back to the list with refreshed rows. (List refresh: rebuild options after popping.)
  - Command registry gains `CommandInfo("provider", "Connect a model provider (API key)")` placed after `models`. Parsing needs no change (`_BY_NAME`).
  - Slug for custom ids: lowercase, `[^a-z0-9]+` → `-`, strip `-`; empty → `"custom"`; collision with an existing row id → append `-2`, `-3`, …

- [ ] **Step 1: Write failing pilot tests**

```python
# tests/test_provider_select.py  (harness mirrors tests/test_model_select.py)
import pytest
from textual.app import App
from console.connections import ProviderDiscoveryError
from console.models import PROVIDERS
from console.session_store import SessionStore
from console.widgets.provider_select import ProviderSelectScreen, provider_rows


@pytest.mark.asyncio
async def test_connect_form_saves_key_and_discovered_models(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    rows = provider_rows(PROVIDERS, [], set())

    class A(App):
        def on_mount(self):
            self.push_screen(
                ProviderSelectScreen(rows, store=store, env={},
                                     fetch_models_fn=lambda eps, k: {m: eps[0] for m in ("m1", "m2")}),
                lambda r: setattr(self, "result", r))

    app = A()
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("down")       # Popular rows: nebius(0th enabled) -> openrouter
        await pilot.press("enter")      # opens the OpenRouter connect form
        await pilot.pause()
        await pilot.press(*"sk-or-test")  # key Input is focused on mount
        await pilot.click("#provider-submit")
        await pilot.pause()
        assert app.result == "openrouter"
    conns = {c.provider_id: c for c in store.connections()}
    assert conns["openrouter"].api_key == "sk-or-test"
    assert conns["openrouter"].base_url == "https://openrouter.ai/api/v1"
    assert store.discovered_models() == {
        "openrouter": {"m1": "https://openrouter.ai/api/v1",
                       "m2": "https://openrouter.ai/api/v1"}}
    store.close()


@pytest.mark.asyncio
async def test_connect_form_failure_saves_nothing(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    rows = provider_rows(PROVIDERS, [], set())

    def reject(endpoints, key):
        raise ProviderDiscoveryError(
            "provider rejected the key (HTTP 401) at https://openrouter.ai/api/v1/models",
            status=401)

    class A(App):
        def on_mount(self):
            self.push_screen(
                ProviderSelectScreen(rows, store=store, env={}, fetch_models_fn=reject))

    app = A()
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter")      # Nebius row (first, Popular order)
        await pilot.pause()
        await pilot.press(*"bad-key")
        await pilot.click("#provider-submit")
        await pilot.pause()
        from textual.widgets import Static
        assert "401" in app.screen.query_one("#provider-error", Static).renderable
    assert store.connections() == []
    store.close()
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_provider_select.py -v`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement `console/widgets/provider_select.py`**

Follow `model_select.py` structure exactly (palette-modal classes, search Input + `esc` Static, OptionList with disabled section headers, `_hints_text` footer). Helper:

```python
def provider_rows(providers, custom_records, connected_ids) -> list[ProviderRow]:
    rows = [ProviderRow(p.id, p.name, p.endpoints[0], "builtin", p.id in connected_ids)
            for p in providers.values()]
    rows += [ProviderRow(c.provider_id, c.display_name, c.base_url, "custom", True)
             for c in custom_records]
    return rows
```

`ProviderSelectScreen` rebuilds rows after account actions (disconnect/replace) via the same `_build_options` path as the model picker’s search. `ProviderConnectScreen` compose:

```python
with Vertical(id="provider-connect"):
    yield Static(f"Connect {self.name}", classes="modal-title")
    if self.kind == "custom":
        yield Input(placeholder="Name", id="provider-name", classes="modal-search")
    yield Input(placeholder=key_hint, id="provider-key", password=True, classes="modal-search")
    if self.kind == "custom":
        yield Input(placeholder="Base URL", id="provider-base", classes="modal-search")
    yield Static("", id="provider-error")
    yield Button("Submit", id="provider-submit")
```

Submit handler (async worker via `asyncio.to_thread`):

```python
async def _submit(self):
    key = self.query_one("#provider-key", Input).value.strip()
    if not key:
        key = next((self.env.get(k, "") for k in env_keys_for(self.provider_id)
                    if self.env.get(k)), "")
    if self.kind == "custom":
        base = self.query_one("#provider-base", Input).value.strip()
        endpoints = (base,) if base else ()
    else:
        endpoints = provider_endpoints(self.provider_id, self.env)
    if not key or not endpoints:
        self._show_error("API key is required" if not key
                         else "Base URL is required"); return
    try:
        models = await asyncio.to_thread(self.fetch_models_fn, endpoints, key)
    except ProviderDiscoveryError as exc:
        self._show_error(str(exc)); return
    self.store.save_connection(ConnectionRecord(
        self.provider_id, self.name, self.kind, endpoints[0], key))
    self.store.replace_discovered(self.provider_id, models)
    self.dismiss(self.provider_id)
```

(`env_keys_for` reads `PROVIDERS` for builtins, `()` for customs.) `ProviderAccountScreen` is two Buttons (`Replace key`, `Disconnect`) + esc.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_provider_select.py tests/test_commands.py tests/test_command_suggest.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add console/widgets/provider_select.py console/commands.py tests/test_provider_select.py
git commit -m "feat(console): /provider palette screens (list, connect form with validation, account actions)"
```

---

### Task 5: Picker upgrades — provider groups, Recent/Favorites, `ctrl+a`/`ctrl+f`

**Files:**
- Modify: `console/widgets/model_select.py`
- Test: `tests/test_model_select.py` (extend)

**Interfaces:**
- Consumes: `ModelSpec.provider_id` (Task 2); `PROVIDERS` names for group titles (custom → raw provider_id).
- Produces:
  - `ModelSelectScreen(specs, current, *, favorites=(), recent=(), on_toggle_favorite=None)` — new optional kwargs keep every existing construction working.
  - Groups in order: `Recent` (recent refs present in specs, MRU order), `Favorites` (favorite refs present in specs), then one group per provider (title = `PROVIDERS[pid].name` or pid). A ref appears in exactly one group (first wins). `■` current marker unchanged.
  - Bindings: `ctrl+a` → dismiss `"__connect__"`; `ctrl+f` → toggle favorite for the highlighted enabled option via `on_toggle_favorite(ref)`, then rebuild options preserving the highlight index. Both bindings declared with `priority=True` so they fire whether the search `Input` or the `OptionList` has focus (Task 5 Step 3 verifies both foci in the pilot test; if `priority=True` still loses to the Input for `ctrl+f`, fall back to binding on the OptionList subclass — decide from the pilot result, keep the test as the gate).
  - Footer hints become: `select enter · favorite ctrl+f · connect ctrl+a · close esc`.

- [ ] **Step 1: Write failing tests**

Append to `tests/test_model_select.py`, following its existing pilot harness:

```python
# tests/test_model_select.py additions (existing inline-App harness):
# - update the three existing constructions: current "deepseek-pro" -> "nebius/deepseek-pro"
#   and picked assertions likewise (refs since Task 2).

@pytest.mark.asyncio
async def test_picker_recent_first_and_ctrl_f_toggles_highlighted():
    from console.models import ConnectionRecord
    conn = ConnectionRecord("openrouter", "OpenRouter", "builtin",
                            "https://openrouter.ai/api/v1", "k")
    specs = discover(ENV, connections=[conn],
                     discovered={"openrouter": {"x": "https://openrouter.ai/api/v1"}})
    toggled = []

    class A(App):
        def on_mount(self):
            self.push_screen(ModelSelectScreen(
                specs, "nebius/deepseek-pro", favorites=["openrouter/x"],
                recent=["openrouter/x"], on_toggle_favorite=toggled.append))

    app = A()
    async with app.run_test() as pilot:
        await pilot.pause()
        enabled = [o.id for o in app.screen._built if not o.disabled]
        assert enabled[0] == "openrouter/x"          # Recent group first
        assert enabled.count("openrouter/x") == 1     # deduped across groups
        await pilot.press("ctrl+f")                   # highlight starts on current model
        assert toggled == ["nebius/deepseek-pro"]


@pytest.mark.asyncio
async def test_picker_ctrl_a_from_search_focus_dismisses_connect():
    specs = discover(ENV)

    class A(App):
        def on_mount(self):
            self.push_screen(ModelSelectScreen(specs, "nebius/deepseek-pro"), self._got)

        def _got(self, result):
            self.picked = result

    app = A()
    async with app.run_test() as pilot:
        await pilot.pause()
        app.screen.query_one("#model-search").focus()
        await pilot.press("ctrl+a")
        await pilot.pause()
        assert app.picked == "__connect__"
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_model_select.py -v`
Expected: FAIL (no ctrl bindings/groups).

- [ ] **Step 3: Implement**

Rewrite `_build_options` grouping: build ordered candidate lists (recent → favorites → per-provider sorted refs), track `shown: set[str]`, skip spent refs and non-matching search text (search haystack unchanged: alias + model + region). Row prompt: ref bold/`■` as today plus dim `spec.model`. Add:

```python
BINDINGS = [("escape", "cancel", "Cancel"),
            ("down", "cursor_down", "Next"),
            ("up", "cursor_up", "Previous"),
            ("ctrl+f", "toggle_favorite", "Favorite"),
            ("ctrl+a", "connect", "Connect integration")]
...
def action_toggle_favorite(self):
    ref = self._selected_alias()
    if ref and self.on_toggle_favorite:
        self.on_toggle_favorite(ref)
        self.favorites = toggle locally (add/remove) then rebuild options, restore highlight to ref
def action_connect(self):
    self.dismiss("__connect__")
```

Making `ctrl+f`/`ctrl+a` `priority=True`: add `priority=True` to those two `Binding` tuples (Textual `Binding(action, description, priority=True)` form) — adjust the existing plain-tuple bindings to `Binding(...)` accordingly.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_model_select.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add console/widgets/model_select.py tests/test_model_select.py
git commit -m "feat(console): model picker — provider groups, Recent/Favorites, ctrl+a connect, ctrl+f favorite"
```

---

### Task 6: App wiring — `_refresh_models`, `/provider` from home+main, preflight

**Files:**
- Modify: `console/app.py` (`__init__` discovery, `_list_models`, `_change_model`, `_on_model_picked`, new `_refresh_models` + `_open_provider`, new `provider` branch in `action_submit_task`)
- Modify: `console/widgets/home.py` (`_submit_text` provider branch; `_show_catalog` empty message)
- Modify: `console/preflight.py` (`check_models(env, connections=(), discovered=None)`)
- Modify: `console/__main__.py` (pass store data where a store exists; demo untouched)
- Test: `tests/test_app_smoke.py` or new `tests/test_provider_wiring.py` (pilot)

**Interfaces:**
- Consumes: Tasks 1–5 (`discover(env, connections, discovered)`, `resolve(...)` same extras, `provider_rows`, `ProviderSelectScreen`, store API).
- Produces:
  - `OperatorConsole._refresh_models()` — reloads `self._connections`/`self._discovered` from `self.session_store` (guarded try/except → `[]`/`{}`), sets `self.models = discover(self.env, self._connections, self._discovered)`, and if `self.selection.alias` is not in models, sets it to the preference order: `DEFAULT_ALIAS`, then sorted `nebius/…` refs, then refs in `PROVIDERS` order, then sorted remaining refs. Called in `__init__` (replacing the bare `discover(self.env)` line) and after every provider-screen dismissal that reports a change.
  - `OperatorConsole._open_provider(from_picker: bool = False)` — builds rows via `provider_rows(PROVIDERS, custom_connections, connected_ids)` where customs = `[c for c in self._connections if c.kind == "custom"]`, connected = `{c.provider_id …}`; pushes `ProviderSelectScreen(rows, store=…, env=…, fetch_models_fn=fetch_models_multi)` with result callback `_on_provider_done()`: refresh models, notify `Connected <id> — N models available`, and open the model picker with refreshed specs — on successful connect from **either** entry point (direct `/provider` or picker `ctrl+a`, so the new provider group is visible immediately, OpenCode-style). Env-only degradation: if `self.session_store is None`, notify `Provider connections unavailable (no session store)` and return.
  - `/model` with no arg pushes `ModelSelectScreen(self.models, self.current_alias, favorites=store.favorites(), recent=store.recent_picks(), on_toggle_favorite=lambda ref: store.toggle_favorite(ref))` (all guarded).
  - `_on_model_picked(ref)`: `"__connect__"` → `_open_provider(from_picker=True)`; a real ref → `_apply_model(ref)` + guarded `store.record_pick(ref)`.
  - `_change_model(alias)` resolves via `resolve(alias, self.env, self._connections, self._discovered)` and applies `spec.alias`; empty-catalog messages read `No models available — run /provider to connect a provider or set NEBIUS_* in .env` (also in `_list_models` and home `_show_catalog`).
  - Home `_submit_text`: `if cmd.kind == "provider": self.app._open_provider(); return` (stay-on-home pattern, beside the `model` branch).
  - `check_models(env, connections=(), discovered=None)` merges via the new `discover` signature; app `__init__` calls it with store data loaded before preflight (load connections first, fall back to env-only on any exception).

- [ ] **Step 1: Write failing pilot tests**

```python
# tests/test_provider_wiring.py
import pytest
from console.app import OperatorConsole
from console.models import ConnectionRecord, ModelSelection
from console.preflight import check_models
from console.runner import ScriptedRunner
from console.session_store import SessionStore
from console.widgets.provider_select import ProviderSelectScreen

ENV_NEBIUS = {
    "NEBIUS_API_KEY": "k",
    "NEBIUS_MODEL": "deepseek-ai/DeepSeek-V4-Pro-0813",
    "NEBIUS_BASE_URL": "https://api.tokenfactory.uk-south1.nebius.com/v1",
}


def test_check_models_accepts_stored_connections_without_env():
    conn = ConnectionRecord("openrouter", "OpenRouter", "builtin",
                            "https://openrouter.ai/api/v1", "k")
    checks = check_models({}, connections=[conn],
                          discovered={"openrouter": {"x/y": "https://openrouter.ai/api/v1"}})
    catalog = next(c for c in checks if c.label == "model catalog")
    assert catalog.ok and "openrouter/x/y" in catalog.detail


@pytest.mark.asyncio
async def test_provider_command_opens_screen_and_ref_model_switches(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    store.save_connection(ConnectionRecord("openrouter", "OpenRouter", "builtin",
                                           "https://openrouter.ai/api/v1", "k"))
    store.replace_discovered("openrouter", {"x/y": "https://openrouter.ai/api/v1"})
    sel = ModelSelection("nebius/deepseek-pro")
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_NEBIUS,
                          model_selection=sel, session_store=store)
    async with app.run_test() as pilot:
        app.query_one("#input").value = "/provider"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert isinstance(app.screen, ProviderSelectScreen)
        await pilot.press("escape")
        await pilot.pause()
        app.query_one("#input").value = "/model openrouter/x/y"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert sel.alias == "openrouter/x/y"
        # legacy bare alias still accepted as input, lands on the ref
        app.query_one("#input").value = "/model deepseek-pro"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert sel.alias == "nebius/deepseek-pro"
    store.close()
```

Also update the ref assertions in `tests/test_app_smoke.py` (`test_model_command_switches_alias`, `test_unknown_model_is_rejected`, `test_models_command_lists_without_error`): bare-alias *inputs* stay, `sel.alias`/`current_alias` expectations become `nebius/…` refs.

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_provider_wiring.py -v`
Expected: FAIL (`/provider` falls through to help; refs unknown).

- [ ] **Step 3: Implement** per Interfaces above, in this order: `preflight` → `app.__init__`/`_refresh_models` → `_change_model`/`_list_models`/`_on_model_picked`/`_open_provider` + submit branch → `home` branches → `__main__` (verify how `session_store` is constructed there and pass its connections into the initial `check_models`/discovery only through the app path — do not construct a second store).

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_provider_wiring.py tests/test_app_smoke.py tests/test_home_switch.py tests/test_preflight.py tests/test_session_tabs.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add console/app.py console/widgets/home.py console/preflight.py console/__main__.py tests/test_provider_wiring.py tests/test_app_smoke.py
git commit -m "feat(console): wire /provider into app+home (/refresh, picker ctrl+a round-trip, preflight merge)"
```

---

### Task 7: Docs + full verification

**Files:**
- Modify: `.env.example` (optional `OPENROUTER_API_KEY`/`OPENAI_API_KEY` lines + `/provider` note)
- Modify: `README.md` (“Connecting providers” short section; keep `tests/test_readme.py` green)

**Interfaces:**
- Consumes: everything above. Produces: documentation only.

- [ ] **Step 1: Docs**

`.env.example`: after the Nebius block add

```dotenv
# Optional providers — or just run /provider inside the console and paste the key there
# OPENROUTER_API_KEY="sk-or-..."
# OPENAI_API_KEY="sk-..."
```

README: short section — `/provider` connects Nebius/OpenRouter/OpenAI (API key, validated against `/models`, models discovered live), keys stored in `~/.config/coding-agent/sessions.db` (0600, host-only), env vars still work and saved connections win; `/model` refs are `provider/model`.

- [ ] **Step 2: Full verification**

Run: `uv run pytest -q`
Expected: PASS (entire suite).

Run: `uv run ruff check .` — only if ruff is configured in the repo; otherwise note “ruff not configured” and skip.
Read back every modified file end-to-end (`git diff --stat HEAD~6..HEAD` review) and confirm: no key logging, `/connect` untouched, demo mode unaffected.

- [ ] **Step 3: Operator live smoke (manual, reported not automated)**

1. `uv run python -m console --demo` — launches, `/provider` screen opens, no network.
2. With `NEBIUS_*` unset in `.env`: launch console → `/provider` → Nebius Token Factory → paste key → models appear in `/model`; run a trivial task to completion.
3. Quit and relaunch: connection + discovered models persist; `/model` still lists them offline-cached.

- [ ] **Step 4: Commit**

```bash
git add .env.example README.md
git commit -m "docs: document /provider connections (env still supported, saved > env)"
```

---

## Self-review notes (coverage)

- Spec §3.1 registry/refs/precedence → Tasks 1–2; §3.2 schema → Task 1; §3.3 discovery/validation + Nebius-region caveat → Task 3 (+ curated fallback in Task 2); §3.4 screens → Task 4; §3.5 picker → Task 5; §3.6 wiring/preflight/demo → Task 6; §3.7 security → Tasks 1/3/4 constraints + Task 7 review; §6 acceptance → per-task tests + Task 7 live smoke. §5 out-of-scope items appear in Global Constraints.
- No placeholders: every test/code step contains concrete code or explicit pilot wiring instructions tied to named widget ids.
- Type consistency: `ConnectionRecord`, `ProviderSpec`/`PROVIDERS`/`provider_endpoints`, `discover(env, connections, discovered)` with `discovered: Mapping[provider_id, Mapping[model_id, base_url]]`, `resolve(...)`, `fetch_models`/`fetch_models_multi`/`ProviderDiscoveryError`, store method names, and screen constructor signatures are identical across tasks. Built-in connect forms are API-key-only; Base URL field exists only for Custom (spec revision, user-confirmed 2026-12-21).
