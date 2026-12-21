# Provider Connections (`/provider`) — Design

- **Date:** 2026-12-21
- **Status:** Approved by user 2026-12-21 (“Looks good”) after spec review; implementation plan follows. **Revised same day (user-confirmed):** built-in connect forms are API-key-only (like OpenCode); endpoints live in the provider registry, Nebius discovery fans out across its regions, and the discovered-model cache stores a per-model base URL.
- **Scope:** Add OpenCode-style “connect an integration” to the Textual operator console: in-TUI provider connection (API-key entry), persisted credentials, live model discovery, and picker upgrades — for OpenAI-compatible providers only.

## 1. Context

### 1.1 How OpenCode does it (V2 docs, verified 2026-12-21)

OpenCode separates three layers:

1. **Catalog** — built-in providers from [models.dev](https://models.dev) plus user-defined `providers{}` in `opencode.json(c)`. A provider definition carries an id, display name, ordered credential `env[]` names, a runtime `package` (e.g. `@opencode/ai/providers/openai-compatible`), `settings.baseURL`, optional model overrides, and optional gateway `discovery`.
2. **Connection** — a saved account for one provider, created via `/connect`: pick an integration from the server/project-available list (grouped Popular/Services, ✓ + `Default` on the active one), pick an auth method, then follow the form. Methods: **API key** (prompt + save), **OAuth** (browser URL / device code, tokens refreshed), **auth command** (save stdout), **environment** (read from the server process env, *not* saved — unset to disconnect; a saved account wins over env for the same provider), plus ambient chains (AWS, `gcloud` ADC, Azure CLI, Claude Code login) for specific providers. Each login creates a saved account; the newest is active; accounts can be switched/renamed/deleted. Credentials live in the server’s SQLite DB (V2; migrated from `auth.json`). CLI twin: `opencode auth login|list|switch|logout`.
3. **Model picker** — `/models` shows only enabled models whose provider is available in the current project, grouped by provider, Recent first. Footer: `ctrl+a` connect integration (jump to `/connect` from inside the picker), `ctrl+f` favorite. Selection applies to the current session and does not rewrite config. Gateway-style providers (Ollama, LM Studio, vLLM, LiteLLM, Kong, OpenRouter-compatible endpoints) populate their list by live discovery (`/v1/models` and friends), enriched from the catalog, non-chat models filtered out; the last good inventory survives outages.

### 1.2 Our current state

- `console/models.py` — dependency-free catalog. `discover(env)` builds the five Nebius aliases (`deepseek-pro` default + four per-alias flash models) only when each `NEBIUS_*_MODEL`/`_BASE_URL` env pair is set; region is derived from the base URL host. `ModelSpec(alias, model, base_url, api_key_env)`.
- `console/runner.py:build_chat_model(spec, env)` — the **only** LangChain construction point; already provider-agnostic for any OpenAI-compatible endpoint (`ChatOpenAI(model, base_url, api_key, streaming=True)`), key read from env by name.
- `console/widgets/model_select.py` — palette picker (search, Current + region groups, `■` marker). No favorites/recent/connect actions.
- `console/commands.py` — slash registry; `/model` takes an alias argument with completion; **`/connect` already means “show sandbox connection status”** (`console/app.py`).
- Credentials exist only in `.env` (host-side; never uploaded to E2B). Sessions/checkpoints persist in SQLite at `~/.config/coding-agent/sessions.db` (`CODING_AGENT_HOME` override; `console/session_store.py`).

## 2. Decisions (grilling record, 2026-12-21)

| # | Question | Decision |
|---|----------|----------|
| 1 | v1 scope | **Multi-provider, OpenAI-compatible only.** Nebius + OpenRouter + OpenAI built-ins, plus generic Custom endpoints. `ChatOpenAI` remains the sole runtime. |
| 2 | `/connect` collision | New command is **`/provider`**; `/connect` keeps its sandbox-status meaning. |
| 3 | Key storage | **SQLite in the existing `sessions.db`** under `CODING_AGENT_HOME` (new tables, below). Plaintext at rest, same posture as today’s `.env`; file-mode hardened. |
| 4 | Model source | **Live discovery + curated fallback.** `GET {base_url}/models` on connect, cached in DB; Nebius’s five curated aliases remain as fallback/enrichment; last-good list survives discovery failure. |
| 5 | Picker extras | **All three in v1:** `ctrl+a` connect-from-picker, `ctrl+f` favorite toggle, Recent group. |
| 6 | Custom providers | **Built-in code registry + `/provider` Custom form** (name, base URL, API key) stored in SQLite. No new config-file format. |
| 7 | Built-in form fields (revision) | **API key only** for built-in providers — endpoints are registry metadata, exactly as OpenCode’s catalog carries them. The Base URL field appears **only** in the Custom form (no known endpoint exists there). |

Rejected: Nebius-only key capture (adds no providers/models); full OpenCode parity — models.dev catalog, OAuth/device flows, native Anthropic/Google packages, multi-account (disproportionate for a personal tool); writing keys back to `.env` (git-adjacent leak risk); OS keychain (extra dependency/failure modes); curated-only model lists (OpenRouter-scale catalogs rot).

**Assumptions (approved with the design):** (a) a failed validation on connect saves nothing and shows the error in the form; (b) picking a model never rewrites config/env — selection is in-memory/session-scoped as today; (c) one connection per provider in v1 — reconnecting replaces the key (no multi-account switching like OpenCode).

## 3. Design

### 3.1 Provider registry and the model spine (`console/models.py`)

Add a frozen `ProviderSpec` registry (data only, still dependency-free):

| id | Display name | Endpoints (tried in order) | Credential env (ordered) |
|----|--------------|-----------------------------|--------------------------|
| `nebius` | Nebius Token Factory | `uk-south1`, `us-north1`, `eu-south1` Token Factory `/v1` bases (full URLs in code; `NEBIUS_BASE_URL` env, when set, is tried first) | `NEBIUS_API_KEY` |
| `openrouter` | OpenRouter | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` |
| `openai` | OpenAI | `https://api.openai.com/v1` | `OPENAI_API_KEY` |

`ProviderSpec` carries `endpoints: tuple[str, ...]` (primary first). Helper `provider_endpoints(provider_id, env)` returns the registry endpoints with the `NEBIUS_BASE_URL` env override prepended for Nebius (deduped) — region/proxy flexibility stays available via env, without a form field.

Custom providers are registry entries materialized from stored connections (`kind="custom"`, slug id derived from the name, user-supplied base URL).

`ModelSpec` gains `provider_id` and an optional resolved `api_key` value. Model references become **`provider/model`** (`nebius/deepseek-pro`, `openrouter/anthropic/claude-sonnet-5.5` — split on the *first* `/`, since upstream model ids contain slashes). Backward compatibility: a bare legacy alias (`deepseek-pro`) resolves as `nebius/<alias>`, so existing sessions and `--continue` keep working.

`discover()` merge order (pure function over its inputs, unit-testable):

1. **Curated/env specs** — today’s exact Nebius env-pair behavior (model/base pairs → region-bound aliases); only the catalog keys become refs (bare aliases still resolve).
2. **Custom providers** from stored connections.
3. **Discovered models** from the DB cache for every provider with a saved connection, keyed `provider/<upstream model id>`, each spec carrying the **per-model base URL stored in the cache** (the endpoint that served it) and the connection’s resolved key.
4. Deduplication: a curated spec wins over a discovered one with the same ref (preserves Nebius region bases).

Credential precedence per provider (mirrors OpenCode): **saved connection > env var**. `build_chat_model()` resolves `spec.api_key or env[spec.api_key_env]` and its error now points at `/provider` (“run /provider to connect … or set … in .env”). It remains the only construction point; no new LangChain classes or dependencies.

If, after a refresh, the current selection is absent from the catalog, fall back to the first spec in preference order (curated Nebius aliases first, then registry order); if the catalog is empty, the existing preflight/no-model behavior applies unchanged.

### 3.2 Storage (`console/session_store.py` — tables and API live with the existing session store)

New tables in the existing `sessions.db`:

- `connections(provider_id PK, display_name, kind /*builtin|custom*/, base_url /*primary endpoint*/, api_key, created_at, updated_at)`
- `discovered_models(provider_id, model_id, base_url, fetched_at, PK(provider_id, model_id))` — `base_url` is the endpoint that served that model (matters for multi-region Nebius)
- `favorites(model_ref PK, created_at)`
- `recent_picks(model_ref PK, picked_at)` — upsert on pick, pruned to the newest 20

Store API: `save_connection`, `get_connection(s)`, `delete_connection`, `replace_discovered(provider_id, models: Mapping[model_id, base_url])`, `discovered_models() -> dict[provider_id, dict[model_id, base_url]]`, `toggle_favorite(model_ref)`, `favorites()`, `record_pick(model_ref)`, `recent(limit)`. On DB creation/chmod, set the file to `0600`. Storage failures degrade like the checkpointer does today (in-memory lossy store + warning) — persistence must never block a run. One connection per provider (PK) implements assumption (c); disconnect = row delete (+ its discovered models).

### 3.3 Discovery & validation (`console/connections.py`)

`fetch_models(base_url, api_key) -> list[str]` using **stdlib `urllib.request`** in a worker thread (`asyncio.to_thread` from the TUI; no new dependency): `GET {base_url}/models` with `Authorization: Bearer <key>`, 10s timeout, parse the OpenAI shape `{"data": [{"id": …}]}`. Failures raise `ProviderDiscoveryError` carrying HTTP status; the API key is never included in messages/logs.

`fetch_models_multi(endpoints, api_key) -> dict[str, str]` (model_id → serving base_url) tries each endpoint in order and unions the results (first endpoint wins for duplicate ids). Per-endpoint failures are tolerated when at least one endpoint succeeds; it raises only when **every** endpoint fails (surfacing the first endpoint’s error). This is the Nebius path: one key-only submit fans out across uk-south1/us-north1/eu-south1, so models served from any region land in one picker group, each routed back to its own region base. The curated `.env` aliases remain as fallback, so discovery failure never empties the picker.

### 3.4 `/provider` screens (new `console/widgets/provider_select.py`)

Palette style consistent with `model_select.py` (search header + `esc`, grouped rows, slate highlight, footer hints):

- **List screen** — groups: *Popular* (built-ins in registry order) then *Custom* (user providers), connected ones marked `✓`. Search filters by name/id. Enter on an unconnected provider → connect form; enter on a connected one → account actions (**Replace key**, **Disconnect**).
- **Connect form screen** — title `Connect <name>`. **Built-in providers: API key only** (password-masked `Input` + Submit — endpoints come from the registry via `provider_endpoints()`; this matches OpenCode’s Nebius form exactly). **Custom providers only:** Name + API key + Base URL fields (no known endpoint exists). Submit runs validation+discovery off-loop with a “Connecting…” state: success → save connection (primary endpoint recorded) + per-model discovered cache, dismiss with the provider id; failure → inline error text, nothing saved, form stays open.
- Custom form additionally asks `Name` first (list screen → “+ Custom provider…” row).

Caller (`console/app.py` + `widgets/home.py`, mirroring the existing `/model` interception): after a successful connect, `_refresh_models()` re-runs `discover()` with stored connections/cache, notifies `Connected <name> — N models available`, and opens the model picker with refreshed specs (from either entry point — direct `/provider` or picker `ctrl+a`).

### 3.5 Picker upgrades (`console/widgets/model_select.py`)

- Groups, in order: **Recent** (MRU refs still in catalog), **Favorites**, then per-provider groups titled by display name. `■` still marks the current selection; each row shows `provider/model` ref + dim upstream model id/region as today.
- **`ctrl+f`** toggles favorite on the highlighted model (persisted immediately via callback; row regroups without closing).
- **`ctrl+a`** dismisses with a connect sentinel; the app opens `/provider`, then reopens the picker if a connection succeeded.
- Footer hints: `select enter · favorite ctrl+f · connect ctrl+a · close esc`.
- Every successful pick records a recent pick (best-effort; failure never blocks selection).

### 3.6 Commands & wiring

- `console/commands.py`: add `provider` (“Connect a model provider (API key)”); `/model` description becomes provider-agnostic. `/model <ref>` completion already iterates live specs — refs flow through unchanged. `/connect` (sandbox) untouched.
- `console/app.py`, `console/widgets/home.py`: handle `provider` kind from both prompt surfaces (home intercept pattern identical to `/model`); `_refresh_models()` helper replaces the one-time `discover(self.env)` at startup.
- `console/__main__.py` / `console/preflight.py`: pass stored connections into discovery so `--continue`, chat-mode preflight, and demo mode (demo ignores providers entirely) behave as before.
- Model-change semantics unchanged: applies to the next run, session thread preserved, runner invalidated exactly as today.
- `.env.example` gains `OPENROUTER_API_KEY` / `OPENAI_API_KEY` optional lines and a note that `/provider` is the in-TUI alternative. README gets a short “Connecting providers” section.

### 3.7 Security / trust boundary

Keys are touched only host-side: the runner already constructs the chat client on the host and the E2B sandbox receives only tool calls — **no credential is uploaded, logged, or shown** (list shows only “connected”; errors redact the key). The DB file is `0600`. This preserves the console’s existing boundary (`.env` keys never enter the sandbox).

## 4. Error handling

- Connect validation failure → inline form error, nothing persisted (assumption a).
- Discovery failure at picker-refresh time → keep last cached models; curated fallback intact; surface as a one-line notice, never a blocked picker.
- Missing/invalid stored connection at run time → existing `AgentError` path with a message naming `/provider`.
- Store unavailable → degraded in-memory behavior + warning (same posture as session checkpointer).

## 5. Out of scope (v1)

OAuth/device-code and auth-command methods; native Anthropic/Google/Bedrock packages; multi-account per provider; models.dev catalog enrichment (limits/costs/capabilities beyond upstream `/models` ids); endpoint override via config file; headless `coding_agent.py` changes (spine unification is a separate, already-designed effort); favorites/recent sync across machines.

## 6. Testing / acceptance

- `discover()` merge: env-only (existing tests unchanged), saved-connection precedence over env, custom providers, discovered-model refs, curated-wins dedup, legacy bare-alias resolution.
- Store CRUD: connection save/replace/delete, discovered replace-per-provider, favorite toggle, recent MRU prune; `0600` file mode.
- `fetch_models` parser against a fake transport (success shape, HTTP error, malformed JSON, key never in error text); `fetch_models_multi` union across endpoints, per-endpoint failure tolerated, all-fail raises.
- Pilot flows: `/provider` connect-form success/failure path (fake fetcher injected), `ctrl+f` favorite persists and regroups, `ctrl+a` round-trip picker→provider→picker, `/model <provider/ref>` completion.
- Full suite green; live smoke: connect Nebius in-TUI with the env unset → models appear → run completes; `.env`-only Nebius still works untouched.

## 7. Files touched (expected)

`console/models.py` (registry, merge, refs) · `console/connections.py` (new: fetch/validate) · `console/session_store.py` (tables + API) · `console/widgets/provider_select.py` (new screens) · `console/widgets/model_select.py` (groups, ctrl+a/ctrl+f) · `console/commands.py` · `console/app.py` · `console/widgets/home.py` · `console/runner.py` (key resolution + error hint) · `console/preflight.py` · `console/__main__.py` (wiring only) · `.env.example` · `README.md` · tests.
