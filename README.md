# Coding Agent

An autonomous AI software engineer that solves coding tasks **on your host,
guarded by permission rules**, powered by **LangChain Deep Agents** and
live-discovered provider models, driven from an interactive Textual
**operator console**. Agent behavior is
configured through files on disk — `AGENTS.md`, `skills/`, `subagents.yaml` —
no hardcoded prompts, no monolithic configuration.

```bash
uv sync
cp .env.example .env   # fill in provider API keys (or use /provider in-TUI)

uv run python -m console                       # interactive console (home screen)
uv run python -m console --demo                # zero-cost scripted demo (no model)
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
  working root, plan progress, elapsed time, tool-error count, and cumulative
  session tokens — directly above Textual's key-hints footer.

**Permissions & approvals.** Every tool call is resolved against ordered
permission rules (`allow` / `ask` / `deny` — see
[Local execution & permissions](#local-execution--permissions)). `deny` blocks
the call with a rule error the agent can adapt to; `ask` pauses in a modal
approval card: syntax-highlighted content previews (scrollable
with `↓`/`↑`/`PgUp`/`PgDn`, expandable with `e`), risk flags, an optional
deny reason sent back to the agent, and `a` approve / `A` allow-always (saves
the rule) / `d` or `Esc` deny. `allow` runs without prompting.
Every rejected tool call and failure renders persistently in the transcript;
finishing lines state the stop reason, duration, tool-error count, and token
usage.

**Slash commands:** `/help`, `/models [ref]`, `/project [name]`,
`/sessions`, `/new`, `/cancel`, `/provider`, `/diff`, `/demo`, `/quit`.
Unknown `/xyz` falls back to help. `/models` with no argument opens the model
picker; model changes apply to the next run (the session continues on the
same thread).

**Keyboard:** `Enter` run · `Ctrl+Enter` run (alias, bypasses completion) ·
`Ctrl+C` cancel · `F1` help · `Ctrl+Q` quit ·
`Ctrl+PgUp/PgDn` cycle session tabs · `Ctrl+W` close tab.

### Sessions and persistence

Sessions are durable. Conversation state lives in a SQLite checkpointer
(`langgraph-checkpoint-sqlite`) and session metadata (title, model, project,
timestamps, token totals) in the same database at
`~/.config/coding-agent/sessions.db` (override with `CODING_AGENT_HOME`).
Files are written directly on the host — there is no sandbox to pause,
upload to, or sync back from — so you can resume exactly where you left off:

- `/sessions` — palette picker over past sessions (searchable)
- `/new` / `+` tab — fresh thread, lands back on the home screen
- `--continue` — resume the most recent session at launch
- Switching sessions replays checkpoint history into the chat and restores
  todos and tokens

The working root is the directory you launch from (or `projects/<name>` with
`--project <name>` / `/project`); the agent reads and writes there directly.

### Connecting providers (`/provider`)

Run `/provider` in the console to connect an LLM provider in-TUI: pick
**Nebius Token Factory**, **OpenRouter**, or **OpenAI**, paste the API key,
and Submit — the key is validated against the provider's `/models` endpoint
and its models are discovered live (Nebius fans out across its regions, so
every region's models land in one group). Keys are stored host-side in the
same `sessions.db` (mode `0600`, never logged); a saved connection takes precedence over the matching env var, and
`.env`-only setups keep working untouched. Custom OpenAI-compatible
endpoints can be added from the same screen (name + base URL + key). In the
`/models` picker, `ctrl+a` jumps straight to `/provider` and `ctrl+f`
favorites a model; picks are remembered under Recent. Model refs are
`provider/model` (e.g. `nebius/deepseek-ai/DeepSeek-V4-Pro-0813`,
`openrouter/anthropic/…`).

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
                              │  LocalShellBackend (host)         │
                              │  execute · read/write/edit_file   │
                              │  ls · glob · grep · write_todos   │
                              └───────────────────────────────────┘
   Model: live-discovered per connected provider (Nebius fans out by region)
   Host-only secrets: provider API keys in sessions.db / env (never logged)
```

### Components

| Layer | Technology | Role |
| --- | --- | --- |
| **Agent framework** | [Deep Agents](https://github.com/langchain-ai/deepagents) | `create_deep_agent()` wires memory, skills, subagents, backend, and tooling into a stateful agent graph |
| **Execution** | [Deep Agents](https://github.com/langchain-ai/deepagents) `LocalShellBackend` | Host filesystem + shell execution rooted at the working directory (or `projects/<name>`); no sandbox |
| **Permissions** | `console/permissions.py` + `PermissionMiddleware` | Ordered allow/ask/deny rules (defaults → global file → repo file → saved approvals); deny short-circuits, ask pauses for approval (Allow always persists the rule); `DiffTrackingBackend` proxy captures unified diffs for inline rendering |
| **LLM** | Nebius / OpenRouter / OpenAI / custom (OpenAI-compatible) | Models discovered live per connected provider via `/provider` (Nebius fans out across its regions); switchable in-session with `/models` |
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

Deep Agents loads these from the repo at runtime; skills are disclosed
progressively (`SkillsMiddleware`) and subagent specs can attach specific
skills by path (e.g. planner → `planning`, reviewer → `code-review`).

---

## Local execution & permissions

The agent executes **on your host** with your user's authority — there is no
sandbox. The security model is OpenCode-style permission rules plus human
approval, not isolation: review the rules below before pointing the console
at a repo you don't trust, because a permissive rule set means the agent can
read any file your user can (including credentials) and run any command.

Rules are ordered `{action, resource, effect}` entries (`allow` / `ask` /
`deny`, `*`/`?` wildcards, **last match wins**), loaded from, in increasing
precedence:

1. Built-in defaults — allow everything, except reads of `*.env` ask
   (`.env.example` allows).
2. `~/.config/coding-agent/permissions.jsonc` (global).
3. `./permissions.jsonc` at the working root (repo-local).
4. Saved approvals from the approval card's **Allow always** (durable,
   project-scoped, stored in `sessions.db`). A configured `deny` is terminal:
   saved approvals never override it.

Actions include `shell`, `read`, `edit`, `glob`, `grep`, `webfetch`,
`subagent`, and `external_directory` (any path outside the working root,
checked before the path rules). Shell commands are split into subcommands
(`&&`, `||`, `;`) and each is matched; any `deny` refuses the whole call with
a rule error the agent can adapt to, `ask` pauses for approval, `allow` runs
without prompting. Evaluation errors fail closed to `ask`.

Example `permissions.jsonc`:

```jsonc
[
  { "action": "shell", "resource": "*", "effect": "ask" },
  { "action": "shell", "resource": "git status *", "effect": "allow" },
  { "action": "shell", "resource": "git push *", "effect": "deny" },
  { "action": "read", "resource": "*.env", "effect": "ask" }
]
```

Files the agent writes land directly in the working root (cwd, or
`projects/<name>` with `--project`); there is no upload or sync-back step.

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
   token usage; files land directly in the working root.

### Display

Everything streams to the Textual chat in real time: token deltas, plans,
structured tool results (`✓ File saved`, `✓ Command finished (exit: 0)`, or
red `✗ <tool> failed: …`), full inline diffs at each edit, and persistent
error lines. The status bar (footer) tracks state, model, root, plan,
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
| `NEBIUS_API_KEY` | Console or `/provider` | Nebius key (host only, never logged); also seeds the `/provider` form's blank-key shortcut |
| `NEBIUS_BASE_URL` | Optional | Tried first for Nebius live discovery (region/proxy override) |
| `CODING_AGENT_HOME` | Optional | State directory override (default `~/.config/coding-agent`) |
| `OPENROUTER_API_KEY` / `OPENAI_API_KEY` | Optional | Env credentials for those providers (or connect via `/provider`) |

Models appear in `/models` only after a provider is connected via
`/provider`: the key is validated against the provider's live `/models`
list, which is cached in `sessions.db` (Nebius fans out across its three
regions, each model keeping the base URL that serves it).

---

## Usage

```bash
# Interactive console (home screen -> describe a task)
uv run python -m console

# One-shot task via CLI argument (skips home)
uv run python -m console "Write tests for main.py"

# Work in a single host project (roots the agent at projects/<name>)
uv run python -m console --project calc "Add a modulo() function with tests"

# Resume your most recent session (conversation only)
uv run python -m console --continue

# Zero-cost scripted demo (no model, no API keys)
uv run python -m console --demo
```

In-session: `/models` to switch models (picker or `/models <ref>`),
`/project` to select the uploaded project, `/sessions` to resume a past
session, `/new` or the `+` tab for a fresh session, `Ctrl+C` to cancel a
run, and follow-up messages continue the same session (thread state
carry over).

---

## Customization

### Change the model

In the console: `/models` (picker) or `/models <provider/model>` — applies to
the next run, conversation preserved. The catalog (`console/models.py`) is
live-only: models fetched when a provider was connected via `/provider`
(cached in `sessions.db`, each with its serving base URL).

### Modify agent behavior

Edit `AGENTS.md` — workflow phases, coding standards, and the subagent
delegation loop live there and are loaded by the console as memory.

### Add skills

Create `skills/<name>/SKILL.md` with `name`/`description` frontmatter
("Use when…" trigger descriptions work best). It loads from the repo's
`skills/` tree for the main agent; attach it to a subagent by adding its
path (e.g. `skills/<name>`) to that subagent's YAML spec.

### Add subagents

Edit `subagents.yaml`:

```yaml
linting-agent:
  description: "Runs linting and formatting checks on Python code"
  system_prompt: "You are a linting specialist..."
  tools: []
  skills: ["skills/code-review"]
```

The agent delegates via `task(subagent_type="linting-agent")`. Notes:
filesystem tools are granted by middleware to every subagent regardless of
the `tools:` list, so express boundaries with `interrupt_on` gating and
prompt contracts (`permissions:` rules are not supported upstream on
execution backends); `tools:` entries must resolve in
`coding_agent.load_subagents`' tool map (currently `web_search`).

### Extend tools

Filesystem/shell tools come from the local backend automatically. Custom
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
│   ├── permissions.py       # Permission rules engine (allow/ask/deny)
│   ├── middleware.py        # PermissionMiddleware (deny layer)
│   ├── connections.py       # /provider validation + live model discovery
│   ├── diff_backend.py      # Diff-capturing backend proxy
│   ├── models.py            # Provider registry + live-only catalog merge
│   ├── commands.py          # Slash-command registry + parsing + suggestions
│   ├── widgets/             # Chat, plan, tabs, pickers, approval, home
│   └── __main__.py          # Entry point: local backend, --project/--continue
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

- **Local execution, permission-guarded** — all code execution happens on the
  host via `LocalShellBackend`; there is no sandbox. Trust is enforced by
  ordered permission rules (deny short-circuits, ask pauses for approval,
  saved approvals persist) and an external-directory boundary.
- **Approval-gated risky tools** — `ask`-resolved calls (shell, writes, reads
  per your rules) pause for human approval in every agent/subagent; failures
  and rejections are surfaced, never hidden.
- **Config over code** — behavior lives in `AGENTS.md`, `skills/`, and
  `subagents.yaml`; changing how the agent works means editing markdown.
- **Durable sessions** — LangGraph checkpoints + session metadata in SQLite
  (`~/.config/coding-agent/`); without a database the console degrades to
  the previous ephemeral behavior instead of failing.
- **Deep Agents as the backbone** — `create_deep_agent()` provides memory,
  skills, subagent delegation, streaming, and checkpointed state.
- **Tokens, not invented costs** — usage is reported from model
  `usage_metadata` as counts; no currency conversion is attempted.
- **One working root per launch** — sessions in one console run share the
  working directory (like OpenCode sessions share a project directory);
  switching sessions swaps conversation thread, not workspace.

---

## Development

```bash
uv sync
uv run pytest            # console suite (scoped to tests/ via testpaths)
```

Sample projects under `projects/` carry their own test suites — run them
from inside each project directory. Controller/agent changes are covered by
pilot tests (Textual `run_test`) plus fake-graph unit tests; live model
paths require real provider API keys (env or `/provider`).

## Headless CLI (legacy)

`uv run python coding_agent.py "Build a data pipeline"` still works as a
one-shot Rich-rendered run using the model configured at the top of that
file. It creates an E2B sandbox, downloads project files at the end, and
terminates the sandbox. The operator console is the actively developed
interface; new features (sessions, approvals UI, autosuggest) land there.
