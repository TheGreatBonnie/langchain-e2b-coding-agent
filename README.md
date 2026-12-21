# Coding Agent

An autonomous AI software engineer that solves coding tasks inside an isolated
**E2B sandbox**, powered by **LangChain Deep Agents** and **Nebius** models,
driven from an interactive Textual **operator console**. Agent behavior is
configured through files on disk — `AGENTS.md`, `skills/`, `subagents.yaml` —
no hardcoded prompts, no monolithic configuration.

```bash
uv sync
cp .env.example .env   # fill in NEBIUS_* and E2B_API_KEY

uv run python -m console                       # interactive console (home screen)
uv run python -m console --demo                # zero-cost scripted demo (no sandbox)
uv run python -m console --project calc "Add a modulo() function with tests"
uv run python -m console --continue            # resume your most recent session
```

---

## Operator Console

The console (`python -m console`, package `console/`) is the primary
interface. It opens on a home screen (pixel wordmark, prompt, selected
model/project) and switches to the main screen on submit.

**Main screen layout** (OpenCode-style bookends):

- **Top:** `Header` with the app title; below it the **session tab strip** —
  one tab per open session (title from its first message), `+` for a new
  session. Click tabs to switch, `Ctrl+PgUp`/`Ctrl+PgDn` to cycle,
  `Ctrl+W` to close the active tab view (the session itself persists).
- **Middle:** chat transcript (left) and Plan sidebar (right). The chat
  streams tokens live, renders todos inline as they change, shows structured
  tool results, and — for every successful file write/edit — the **full diff
  inline at the edit point** (path header with `+N -M`, hunk line numbers,
  tinted added/removed rows).
- **Prompt box:** at the bottom of the chat column, with the selected model
  shown inside it. Typing `/` opens **slash-command autosuggest** (filter as
  you type; `↑`/`↓` navigate, `Enter` executes the highlighted command,
  `Tab` completes without submitting, `Esc` dismisses; `/models` and
  `/project` complete their arguments too).
- **Footer:** the **status bar** — run state (`idle/running/…`), model,
  sandbox ID, plan progress, elapsed time, tool-error count, and cumulative
  session tokens — directly above Textual's key-hints footer.

**Approvals.** Risky tools (`execute`, `write_file`, `edit_file`) pause for
approval in a modal card: syntax-highlighted content previews (scrollable
with `↓`/`↑`/`PgUp`/`PgDn`, expandable with `e`), risk flags, an optional
deny reason sent back to the agent, and `a` approve-all / `d` or `Esc` deny.
Every rejected tool call and failure renders persistently in the transcript;
finishing lines state the stop reason, duration, tool-error count, and token
usage.

**Slash commands:** `/help`, `/models [ref]`, `/project [name]`,
`/sessions`, `/new`, `/cancel`, `/connect`, `/provider`, `/diff`, `/demo`, `/quit`.
Unknown `/xyz` falls back to help. `/models` with no argument opens the model
picker; model changes apply to the next run (the session continues on the
same thread).

**Keyboard:** `Enter` run · `Ctrl+Enter` run (alias, bypasses completion) ·
`Ctrl+C` cancel · `Ctrl+G` connect status · `F1` help · `Ctrl+Q` quit ·
`Ctrl+PgUp/PgDn` cycle session tabs · `Ctrl+W` close tab.

### Sessions, persistence, and sync-back

Sessions are durable. Conversation state lives in a SQLite checkpointer
(`langgraph-checkpoint-sqlite`) and session metadata (title, model, project,
sandbox ID, timestamps, token totals) in the same database at
`~/.config/coding-agent/sessions.db` (override with `CODING_AGENT_HOME`).
On exit the console **pauses** the E2B sandbox instead of killing it, and the
session ID is remembered, so you can resume exactly where you left off:

- `/sessions` — palette picker over past sessions (searchable)
- `/new` / `+` tab — fresh thread, lands back on the home screen
- `--continue` — resume the most recent session at launch
- Switching sessions replays checkpoint history into the chat and restores
  todos, tokens, and sandbox ID; the sandbox is reconnected by ID (if it no
  longer exists, a fresh one is seeded from the host project instead)

After each run (and on error/exit), project files are **synced back** to the
host `projects/` directory — new and modified files only, byte-compared;
host files deleted inside the sandbox are never deleted on the host, and
caches (`.venv`, `__pycache__`, …) are skipped. With `--project <name>` (or
`/project`) only that subtree is uploaded and synced; with no selection the
sandbox starts with an empty `projects/` (scratch mode).

### Connecting providers (`/provider`)

Run `/provider` in the console to connect an LLM provider in-TUI: pick
**Nebius Token Factory**, **OpenRouter**, or **OpenAI**, paste the API key,
and Submit — the key is validated against the provider's `/models` endpoint
and its models are discovered live (Nebius fans out across its regions, so
every region's models land in one group). Keys are stored host-side in the
same `sessions.db` (mode `0600`, never uploaded to the E2B sandbox, never
logged); a saved connection takes precedence over the matching env var, and
`.env`-only setups keep working untouched. Custom OpenAI-compatible
endpoints can be added from the same screen (name + base URL + key). In the
`/models` picker, `ctrl+a` jumps straight to `/provider` and `ctrl+f`
favorites a model; picks are remembered under Recent. Model refs are
`provider/model` (e.g. `nebius/deepseek-pro`, `openrouter/anthropic/…`);
bare legacy aliases still work.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│  Operator Console (Textual TUI, host)                           │
│  Home ──► ConsoleScreen: Header · SessionTabs · Chat · Plan     │
│           Prompt+Autosuggest · StatusBar(footer) · Footer       │
│        │                                                        │
│        ▼                                                        │
│  AgentController (state machine: start/steer/resume/cancel)     │
│        │                                                        │
│        ▼                                                        │
│  RealRunner ── create_deep_agent ── DiffTrackingBackend ─┐     │
│  (console/runner.py)   checkpointer=SqliteSaver          │     │
└──────────────────────────────────────────────────────────┼─────┘
                                                           │ tools
                              ┌────────────────────────────▼──────┐
                              │  E2B Sandbox (remote)             │
                              │  execute · read/write/edit_file   │
                              │  ls · glob · grep · write_todos   │
                              └───────────────────────────────────┘
   Model: Nebius (OpenAI-compatible, region-bound base URLs)
   Host-only secrets: NEBIUS_API_KEY, E2B_API_KEY (never in sandbox)
```

### Components

| Layer | Technology | Role |
| --- | --- | --- |
| **Agent framework** | [Deep Agents](https://github.com/langchain-ai/deepagents) | `create_deep_agent()` wires memory, skills, subagents, backend, and tooling into a stateful agent graph |
| **Sandbox** | [E2B](https://e2b.dev) | Isolated cloud sandbox where all code execution happens; **paused** (not destroyed) on console exit so sessions can resume |
| **Sandbox backend** | [LangChain E2B](https://python.langchain.com/docs/integrations/tools/e2b/) + `DiffTrackingBackend` proxy | Bridges E2B into Deep Agents, auto-provides `execute`, `read_file`, `write_file`, `edit_file`, `glob`, `grep`, `ls`; the proxy captures unified diffs for inline rendering and is registered against `SandboxBackendProtocol` so the `execute` tool stays visible to the model |
| **LLM** | [Nebius](https://nebius.com) (OpenAI-compatible) | Region-bound endpoints per alias (`deepseek-pro` default, `deepseek-flash`, `deepseek-flash-fast`, `glm-flash`, `minimax-flash`); switchable in-session with `/models` |
| **Console UI** | [Textual](https://textual.textualize.io) | Home screen, streaming chat, approval modals, palette pickers (`/models`, `/project`, `/sessions`), autosuggest, session tabs, footer status bar |
| **Persistence** | SQLite (`langgraph-checkpoint-sqlite` + `console/session_store.py`) | Durable LangGraph checkpoints + session metadata under `~/.config/coding-agent/`; degrades to ephemeral in-memory state if unavailable |
| **Web search** | DuckDuckGo (via langchain-community, host-side) | Research capability for the `researcher` subagent; loaded through a guarded import (see Usage notes) |

### Config-driven design

All agent behavior is configured through files on disk:

```
AGENTS.md                        → System prompt & workflow (Plan → Implement → Review → Deliver, subagent loop)
skills/planning/                 → Skill: structured implementation planning
skills/code-review/              → Skill: structured code review (+ lint helper)
skills/systematic-debugging/     → Skill: root-cause debugging with evidence (attached to debugger subagent)
skills/test-driven-development/  → Skill: failing-test-first implementation loop
skills/verification-before-completion/ → Skill: evidence-before-claims gate (attached to tester subagent)
subagents.yaml                   → planner, tester, reviewer, debugger, researcher (web_search)
```

Deep Agents loads these inside the sandbox at runtime; skills are disclosed
progressively (`SkillsMiddleware`) and subagent specs can attach specific
skills by path (e.g. planner → `planning`, reviewer → `code-review`).

---

## Why sandboxes?

Sandboxes are the security model: the agent executes arbitrary code, touches
files, and uses the network **inside the E2B VM, never on your machine**.
Your credentials, local files, and host system are unreachable from inside;
API keys are used only by the host process and never uploaded. The agent can
freely `git clone`, `pip install`, run `pytest`, or `rm -rf` — blast radius
is the sandbox, which the console **pauses** on exit (for resumability) and
which expires under E2B's own retention. Paused snapshots persist until
deleted or expired — there is no cleanup UI yet, so treat long-lived paused
sessions as stored state.

This project uses the **Sandbox as Tool** pattern: the agent graph runs on
your machine, but all file and shell operations are forwarded to the remote
sandbox via the Deep Agents backend protocol. Risky tools are additionally
gated by human approval (`interrupt_on` for `execute`/`write_file`/
`edit_file`), including inside subagents, which inherit the gating (upstream
filesystem *permission rules* are not supported on execution backends, so
subagent boundaries are system-prompt contracts plus approval gating).

### Sandbox lifecycle (console)

```
Create/Connect ──► Seed (fresh sandboxes only) ──► Execute ──► Sync-back ──► Pause
agent works        AGENTS.md + skills/ + project    approvals    new/modified   keep_memory
                                                              files to host  snapshot
Resume: Sandbox.connect(id) ──► backend wrap ──► continue_with(same thread/checkpoint)
```

1. **Create/Connect** — fresh: `E2BSandbox.create(timeout=3600)`. Resumed:
   `Sandbox.connect(sandbox_id, timeout=3600)`; if the paused sandbox is
   gone, fall back to a fresh create (conversation state still restores from
   the SQLite checkpoint).
2. **Seed** (fresh only) — tarball upload of `AGENTS.md` + `skills/` to
   `/home/user/`, and the selected project (or none, scratch mode) to
   `/home/user/projects/`. Cache dirs and dot-directories under the project
   are skipped.
3. **Execute** — the agent reads/writes/edits/runs inside the sandbox under
   your approvals.
4. **Sync-back** — after finish/error and on exit, new/modified sandbox
   project files are copied to host `projects/` (never deletes).
5. **Pause** — `sandbox.pause(keep_memory=True)`; the sandbox ID is stored
   on the session row for `connect` on resume.

---

## How it works

### Workflow (enforced by `AGENTS.md` + subagents + skills)

1. **Plan** — the `planner` subagent decomposes the task into ordered steps
   with acceptance checks; the main agent tracks them with `write_todos`
   (visible in the Plan sidebar and inline in chat).
2. **Implement** — test-first per the `test-driven-development` skill:
   failing test, watch it fail via `execute`, minimal code, watch it pass.
3. **Verify** — the `tester` subagent runs the acceptance commands and
   reports exit codes/output (per `verification-before-completion`); the
   `reviewer` subagent checks the result against the plan.
4. **Fix loop** — on failure, the `debugger` subagent reproduces and
   root-causes (per `systematic-debugging`); the main agent applies the fix
   and re-verifies. Subagent delegation is prompt-mandated, not hard-gated.
5. **Deliver** — summary with duration, stop reason, tool-error count, and
   token usage; files sync back to the host.

### Display

Everything streams to the Textual chat in real time: token deltas, plans,
structured tool results (`✓ File saved`, `✓ Command finished (exit: 0)`, or
red `✗ <tool> failed: …`), full inline diffs at each edit, and persistent
error lines. The status bar (footer) tracks state, model, sandbox, plan,
elapsed time, errors, and tokens.

---

## Setup

### Prerequisites

- Python 3.11+
- [uv](https://docs.astral.sh/uv/) or pip

### Installation

```bash
git clone <repo>
cd coding-agent
uv sync
cp .env.example .env
```

### Configuration

| Variable | Required | Description |
| --- | --- | --- |
| `NEBIUS_API_KEY` | Console | Nebius API key (host only, never uploaded) |
| `NEBIUS_MODEL` / `NEBIUS_BASE_URL` | Console | Default model (`deepseek-pro` alias) + its region-bound base URL |
| `NEBIUS_DEEPSEEK_FLASH_MODEL` / `_BASE_URL` | Optional | Enables the `deepseek-flash` alias |
| `NEBIUS_DEEPSEEK_FLASH_FAST_MODEL` / `_BASE_URL` | Optional | Enables `deepseek-flash-fast` |
| `NEBIUS_GLM_5_3_FLASH_MODEL` / `_BASE_URL` | Optional | Enables `glm-flash` |
| `NEBIUS_MINIMAX_M3_1_FLASH_MODEL` / `_BASE_URL` | Optional | Enables `minimax-flash` |
| `E2B_API_KEY` | Yes | Cloud sandbox for code execution |
| `CODING_AGENT_HOME` | Optional | State directory override (default `~/.config/coding-agent`) |
| `OPENROUTER_API_KEY` | Headless only | Only for the legacy `coding_agent.py` entry point's model |

An alias appears in `/models` only when both its model and base-URL variables
are set **and** a Nebius key is configured (`NEBIUS_API_KEY` in env, or a
saved `/provider` connection). All aliases share `NEBIUS_API_KEY`.

---

## Usage

```bash
# Interactive console (home screen -> describe a task)
uv run python -m console

# One-shot task via CLI argument (skips home)
uv run python -m console "Write tests for main.py"

# Work on a single host project (only that subtree is uploaded)
uv run python -m console --project calc "Add a modulo() function with tests"

# Resume your most recent session (conversation + paused sandbox)
uv run python -m console --continue

# Zero-cost scripted demo (no sandbox, no API keys)
uv run python -m console --demo
```

In-session: `/models` to switch models (picker or `/models <ref>`),
`/project` to select the uploaded project, `/sessions` to resume a past
session, `/new` or the `+` tab for a fresh session, `Ctrl+C` to cancel a
run, and follow-up messages continue the same session (thread + sandbox
state carry over).

---

## Customization

### Change the model

In the console: `/models` (picker) or `/models <provider/model>` — applies to
the next run, conversation preserved. The catalog merges three sources in
`console/models.py`: curated Nebius aliases from `NEBIUS_*` env vars,
saved `/provider` connections, and their discovered models (cached in
`sessions.db`).

### Modify agent behavior

Edit `AGENTS.md` — workflow phases, coding standards, and the subagent
delegation loop live there and are uploaded to the sandbox as memory.

### Add skills

Create `skills/<name>/SKILL.md` with `name`/`description` frontmatter
("Use when…" trigger descriptions work best). It uploads with the config
tarball and is available to the main agent; attach it to a subagent by
adding `skills: ["/home/user/skills/<name>"]` to that subagent's YAML spec.

### Add subagents

Edit `subagents.yaml`:

```yaml
linting-agent:
  description: "Runs linting and formatting checks on Python code"
  system_prompt: "You are a linting specialist..."
  tools: []
  skills: ["/home/user/skills/code-review"]
```

The agent delegates via `task(subagent_type="linting-agent")`. Notes:
filesystem tools are granted by middleware to every subagent regardless of
the `tools:` list, so express boundaries with `interrupt_on` gating and
prompt contracts (`permissions:` rules are not supported upstream on
execution backends); `tools:` entries must resolve in
`coding_agent.load_subagents`' tool map (currently `web_search`).

### Extend tools

Filesystem/shell tools come from the E2B backend automatically. Custom
host-side tools (like `web_search`) are defined in `coding_agent.py` and
loaded by the console through a guarded import — if that import fails
(e.g. a missing API key for the headless entry point's client), the console
degrades gracefully: the reliability subagents still load via the fallback
YAML parser, but `web_search` and the `researcher` subagent are unavailable
for that launch.

---

## Project structure

```
.
├── console/                 # Textual operator console (primary UI)
│   ├── app.py               # OperatorConsole app, screens, event routing
│   ├── controller.py        # Run state machine (start/steer/approve/cancel)
│   ├── runner.py            # Deep Agents bridge, token accounting, events
│   ├── session_store.py     # SQLite sessions + checkpointer factory
│   ├── sandbox.py           # Tarball uploads + selective sync-back
│   ├── diff_backend.py      # Diff-capturing backend proxy
│   ├── models.py            # Nebius alias catalog (env-discovered)
│   ├── commands.py          # Slash-command registry + parsing + suggestions
│   ├── widgets/             # Chat, plan, tabs, pickers, approval, home
│   └── __main__.py          # Entry point: lease lifecycle, --project/--continue
├── coding_agent.py          # Legacy headless entry point (see below)
├── agent_display.py         # Rich renderer for the headless entry point
├── AGENTS.md                # Agent system prompt and workflow definition
├── subagents.yaml           # planner / tester / reviewer / debugger / researcher
├── skills/                  # planning, code-review, systematic-debugging,
│                            #   test-driven-development, verification-before-completion
├── projects/                # Sample target projects (each has its own test suite)
├── tests/                   # Console test suite (pytest,Textual pilots)
├── docs/superpowers/        # Design specs and implementation plans
├── pyproject.toml           # Python dependencies
└── .env.example             # API key template
```

---

## Key design decisions

- **Isolation-first, resumable by design** — all code execution happens in
  E2B sandboxes; the host filesystem is exposed only through selective
  upload (selected project) and byte-compared sync-back (never deletes).
  Console sandboxes are paused on exit for resume, not destroyed.
- **Approval-gated risky tools** — `execute`, `write_file`, and `edit_file`
  pause for human approval in every agent/subagent; failures and rejections
  are surfaced, never hidden.
- **Config over code** — behavior lives in `AGENTS.md`, `skills/`, and
  `subagents.yaml`; changing how the agent works means editing markdown.
- **Durable sessions** — LangGraph checkpoints + session metadata in SQLite
  (`~/.config/coding-agent/`); without a database the console degrades to
  the previous ephemeral behavior instead of failing.
- **Deep Agents as the backbone** — `create_deep_agent()` provides memory,
  skills, subagent delegation, streaming, and checkpointed state.
- **Tokens, not invented costs** — usage is reported from model
  `usage_metadata` as counts; no currency conversion is attempted.
- **Single console sandbox per launch** — sessions in one console run share
  the sandbox workspace (like OpenCode sessions share a project directory);
  switching sessions swaps conversation thread, not workspace.

---

## Development

```bash
uv sync
uv run pytest            # console suite (scoped to tests/ via testpaths)
```

Sample projects under `projects/` carry their own test suites — run them
from inside each project directory. Controller/agent changes are covered by
pilot tests (Textual `run_test`) plus fake-graph unit tests; live E2B/Nebius
paths require real API keys in `.env`.

## Headless CLI (legacy)

`uv run python coding_agent.py "Build a data pipeline"` still works as a
one-shot Rich-rendered run using the model configured at the top of that
file. It creates a sandbox, downloads project files at the end, and
terminates the sandbox. The operator console is the actively developed
interface; new features (sessions, approvals UI, autosuggest) land there.
