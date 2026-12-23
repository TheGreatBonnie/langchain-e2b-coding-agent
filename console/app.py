from __future__ import annotations
import asyncio
import logging
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Callable

from textual import on, work
from textual.binding import Binding
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.message import Message as TMessage
from textual.widgets import Footer, Header, Input, Static
from textual.screen import Screen

from console import commands
from console.controller import AgentController
from console.events import (
    AgentError, AgentEvent, AgentFinished, AgentStarted, AgentStatus, ApprovalRequested,
    DiffProduced, Message, MessageDelta, PlanUpdated, ToolCallResult, ToolCallStarted,
    UserMessage, ProgressMessage,
)
from console.models import (
    DEFAULT_ALIAS, PROVIDERS, ModelSelection, ProjectSelection, UnknownModelError, discover,
    region_of, resolve,
)
from console.permissions import load_rules, proposed_pattern, tool_call_action
from console.preflight import Check, check_env, check_models, missing
from console.runner import SessionRunner
from console.widgets.approval import ApprovalScreen
from console.widgets.command_suggest import CommandSuggest
from console.widgets.chat_pane import ChatPane
from console.widgets.home import HomeScreen
from console.widgets.input_pane import InputPane
from console.widgets.model_select import ModelSelectScreen
from console.widgets.provider_select import ProviderSelectScreen, provider_rows
from console.widgets.plan import PlanPane
from console.widgets.project_select import ProjectSelectScreen
from console.widgets.session_select import SessionSelectScreen
from console.widgets.session_tabs import SessionTabs
from console.widgets.status_bar import StatusBar
from console.widgets.welcome import FirstRunScreen

EXAMPLES = ["Write tests for main.py", "Fix the off-by-one in pagination",
            "Use task(researcher) to study async SQLAlchemy"]

logger = logging.getLogger(__name__)


def _main_layout():
    """Main console layout, shared by the default screen and ConsoleScreen."""
    yield Header()
    yield SessionTabs(id="session-tabs")
    with Horizontal(id="main"):
        with Vertical(id="left"):
            yield ChatPane()
            with Vertical(id="prompt-box"):
                yield CommandSuggest(id="command-suggest")
                yield InputPane()
                yield Static("", id="prompt-model", classes="muted")
        with Vertical(id="right"):
            yield PlanPane()
    yield StatusBar()
    yield Footer()


class ConsoleScreen(Screen):
    """The main operator console as a switchable screen (home → main flow)."""

    # Priority bindings pre-empt the focused input so slash suggestions can
    # claim ↑/↓/Tab/Enter/Esc while visible; actions fall back to the
    # input's normal behavior when no suggestion dropdown is open.
    BINDINGS = [Binding("down", "suggest_down", priority=True),
                Binding("up", "suggest_up", priority=True),
                Binding("tab", "suggest_tab", priority=True),
                Binding("enter", "suggest_enter", priority=True),
                Binding("escape", "suggest_escape", priority=True),
                ("ctrl+pagedown", "tab_next", "Next session tab"),
                ("ctrl+pageup", "tab_prev", "Previous session tab"),
                Binding("ctrl+w", "close_tab", "Close session tab", priority=True)]

    def action_suggest_down(self) -> None:
        self.app._suggest_move(1)

    def action_suggest_up(self) -> None:
        self.app._suggest_move(-1)

    def action_suggest_tab(self) -> None:
        if not self.app._complete_main_suggestion():
            try:
                self.focus_next()
            except Exception:  # noqa: BLE001
                pass

    def action_suggest_enter(self) -> None:
        if not self.app._complete_main_suggestion(submit_on_enter=True):
            self.app.action_submit_task()

    def action_suggest_escape(self) -> None:
        self.app._dismiss_main_suggestions()

    def action_tab_next(self) -> None:
        self.app._cycle_tab(1)

    def action_tab_prev(self) -> None:
        self.app._cycle_tab(-1)

    def action_close_tab(self) -> None:
        self.app._close_active_tab()

    def __init__(self) -> None:
        super().__init__()
        # Seed a dummy result callback: switch_screen unconditionally pops
        # one from the outgoing screen, and the default screen never gets
        # one pushed by Textual (8.2.8). Without this, main -> home fails.
        from textual.screen import ResultCallback
        self._result_callbacks.append(ResultCallback(self, None, None))

    def compose(self) -> ComposeResult:
        yield from _main_layout()

    def on_mount(self) -> None:
        self.app._setup_main_screen(self)
        pending = getattr(self.app, "_pending_home_task", None)
        if pending is not None:
            self.app._pending_home_task = None
            pane = self.query_one(InputPane)
            if pending:
                pane.value = pending
                self.app.action_submit_task(pane)
            else:
                pane.focus()
        pending_replay = getattr(self.app, "_pending_replay", None)
        if pending_replay:
            self.app._pending_replay = None
            try:
                chat = self.query_one(ChatPane)
                chat.clear_history()
                self.app._replay_into(chat, pending_replay)
            except Exception:  # noqa: BLE001
                pass
        pending_progress = getattr(self.app, "_pending_progress", None)
        if pending_progress:
            self.app._pending_progress = None
            try:
                self.query_one(ChatPane).add_progress(pending_progress)
            except Exception:  # noqa: BLE001
                pass
        try:
            self.app._refresh_tabs()
            self.app._refresh_status()
        except Exception:  # noqa: BLE001
            pass
        self.app._debug_log("main screen mounted")
        try:
            self.app._refresh_tabs()
        except Exception:  # noqa: BLE001
            pass


class AgentEventMessage(TMessage):
    def __init__(self, event: AgentEvent):
        super().__init__()
        self.event = event


class OperatorConsole(App):
    AUTO_FOCUS = "#input"
    CSS_PATH = ["console.tcss", "theme.tcss"]
    BINDINGS = [("ctrl+enter", "submit_task", "Run"), ("ctrl+c", "cancel_run", "Cancel"),
                ("ctrl+g", "connect", "Connect"), ("f1", "toggle_help", "Help"),
                ("ctrl+q", "quit", "Quit")]

    def __init__(self, runner_factory: Callable[[str], SessionRunner], *,
                 demo: bool = False, first_run: bool = False,
                 env: Mapping[str, str] | None = None,
                 model_selection: ModelSelection | None = None,
                 initial_task: str = "", start_home: bool = False,
                 initial_task_explicit: bool | None = None,
                 project_selection: ProjectSelection | None = None,
                 project_names: list[str] | None = None,
                 sync_back: Callable[[], list[str]] | None = None,
                 session_store=None, session_holder: dict | None = None,
                 work_root=None,
                 initial_session_title: str | None = None):
        super().__init__()
        import os
        self.runner_factory = runner_factory
        self.demo = demo
        self.first_run = first_run
        self.initial_task = initial_task
        # Whether the user actually supplied initial_task (vs the CLI default
        # task prefill): an explicit task skips home; the default must not.
        self._initial_explicit = bool(initial_task) if initial_task_explicit is None else initial_task_explicit
        self.preflight_checks: list[Check] = []
        self.missing_checks: list[Check] = []
        self.missing_labels: list[str] = []
        self.missing: list[str] = []
        self.env = dict(os.environ) if env is None else dict(env)
        self.session_store = session_store
        self.work_root = Path(work_root) if work_root is not None else Path.cwd()
        self._connections: list = []
        self._discovered: dict = {}
        self._load_provider_data()
        self._recompute_preflight()
        self.models = discover(self.env, self._connections, self._discovered)
        default = (DEFAULT_ALIAS if DEFAULT_ALIAS in self.models
                   else self._preferred_ref())
        self.selection = model_selection or ModelSelection(default)
        if self.models and self.selection.alias not in self.models:
            self.selection.set(self._preferred_ref())
        self.controller = AgentController(runner_factory)
        self.sandbox_id: str | None = (session_holder or {}).get("sandbox_id")
        self.connected = False
        self.project_selection = project_selection or ProjectSelection()
        if project_names is None:
            project_names = self._discover_project_names()
        self.project_names = list(project_names)
        self.sync_back = sync_back
        self.session_store = session_store
        self.session_holder = session_holder if session_holder is not None else {
            "thread_id": "session", "sandbox_id": None}
        self._open_threads: list[str] = []
        self.initial_session_title = initial_session_title
        self._session_tokens = 0
        self._suggest_suppress: str | None = None
        self._pending_progress: str | None = None
        self._pending_replay: str | None = None
        self.start_home = start_home
        self._via_home = False
        self._pending_home_task: str | None = None
        self._main_setup_done = False
        self._last_plan_key: str | None = None
        self._diff_shown: set[str] = set()
        self._run_started_at: float | None = None
        self._status_timer = None
        self._main_screen = ConsoleScreen()
        self._home_screen = HomeScreen(self.preflight_checks, self.current_alias, EXAMPLES,
                                       project_name=self.project_selection.name)

    @staticmethod
    def _discover_project_names() -> list[str]:
        root = Path(__file__).resolve().parent.parent / "projects"
        return sorted(p.name for p in root.iterdir() if p.is_dir()) if root.exists() else []

    @property
    def current_alias(self) -> str:
        return self.selection.alias

    @property
    def _session_thread_id(self) -> str:
        if self.session_holder:
            return str(self.session_holder.get("thread_id") or "session")
        return "session"

    def _store_to_thread(self, action: str, *args, **kwargs) -> None:
        """Run a SessionStore mutation; storage failures never break the app."""
        if self.session_store is None:
            return
        try:
            getattr(self.session_store, action)(self._session_thread_id, *args, **kwargs)
        except Exception:  # noqa: BLE001 - persistence is best-effort
            pass

    def get_default_screen(self) -> Screen:
        """Home-as-root: home is the first screen (main with an initial task).
        Non-home mode also uses ConsoleScreen as the default screen so its
        bindings (suggestion keys) govern the main prompt in every mode."""
        if self.start_home and not self.demo:
            return self._main_screen if self._initial_explicit else self._home_screen
        if not self.demo:
            return self._main_screen
        return super().get_default_screen()

    def _get_dom_base(self):
        """App queries must find main-screen widgets (also under modals).
        Textual's default queries the default screen — with home as default
        that would miss main entirely, so target the main screen explicitly
        on the start_home path."""
        main = getattr(self, "_main_screen", None)
        if main is not None and self.start_home and not self.demo:
            return main
        return super()._get_dom_base()

    def compose(self) -> ComposeResult:
        # Non-demo modes use ConsoleScreen as the default screen (it composes
        # the main layout itself); yielding layout widgets here would leak
        # duplicates into it. Demo mode uses the framework default screen.
        if not self.demo:
            return
            yield  # pragma: no cover - makes this a generator
        yield from _main_layout()

    def on_mount(self) -> None:
        if not self.demo:
            return  # ConsoleScreen is the default screen; its on_mount setups
        self._setup_main_screen()

    def _setup_main_screen(self, screen=None) -> None:
        """One-time main-screen setup (welcome, preflight notify, prefill).

        `screen` scopes queries to the mounting ConsoleScreen (the app-level
        active screen may still be HomeScreen during its on_mount)."""
        if self._main_setup_done:
            return
        self._main_setup_done = True
        _tid = self._session_thread_id
        if _tid not in self._open_threads:
            self._open_threads.append(_tid)
        q = (screen or self).query_one
        q(StatusBar).update_status(AgentStatus.IDLE, self.current_alias, self.sandbox_id, 0, 0,
                                   session_tokens=self._session_tokens)
        try:
            q("#prompt-model", Static).update(f"console · {self.current_alias}")
        except Exception:  # noqa: BLE001 - prompt box always exists on main layout
            pass
        checks = self.preflight_checks
        self.missing_checks = [c for c in checks if not c.ok]
        self.missing_labels = missing(checks)
        self.missing = self.missing_labels
        q(ChatPane).show_welcome({"checks": checks, "examples": EXAMPLES})
        if self.initial_session_title:
            q(ChatPane).add_progress(
                f"Resumed session: {self.initial_session_title}")
            try:
                self._replay_into(q(ChatPane), self._session_thread_id)
            except Exception:  # noqa: BLE001 - history is best-effort
                pass
        self._refresh_tabs()
        if self.missing_labels:
            self.notify(f"Missing: {', '.join(self.missing_labels)}", severity="warning")
        if self.initial_task:
            q(InputPane).value = self.initial_task
        if self.first_run and not self.demo and not self._via_home:
            self.push_screen(FirstRunScreen())

    def _enter_console(self, task: str) -> None:
        """Home submit/skip: switch root to a FRESH main screen (no await —
        awaiting switch_screen inside the home screen's message handler
        deadlocks: switch completion removes the home screen, whose pump is
        blocked in the handler). ConsoleScreen.on_mount performs the pending
        submit. A fresh instance per switch avoids remounting a removed
        screen, which wedges the live driver; history for the current
        thread is replayed onto the new screen via _pending_replay."""
        self._debug_log("enter_console: minting fresh main screen")
        self._via_home = True
        self._pending_home_task = task
        self._main_screen = ConsoleScreen()
        self._pending_replay = self._session_thread_id
        self.switch_screen(self._main_screen)
        self._debug_log("enter_console: switch_screen returned")

    def _post(self, event: AgentEvent) -> None:
        self.post_message(AgentEventMessage(event))

    @on(AgentEventMessage)
    def _apply(self, msg: AgentEventMessage) -> None:
        event = msg.event
        if isinstance(event, AgentError):
            if event.message == "busy":
                self.notify("Already running", severity="warning")
                return
            self.controller._apply(event)
            display = event.message
            if event.kind == "setup" and event.stage:
                display = f"Sandbox setup failed ({event.stage}): {event.message}"
            elif event.kind == "sandbox":
                display = f"Sandbox error ({event.stage}): {event.message}" if event.stage \
                    else f"Sandbox error: {event.message}"
            elif event.kind == "model":
                display = f"Model error: {event.message}"
            try:
                chat_pane = self.query_one(ChatPane)
                chat_pane.add_error_line(display)
                chat_pane.set_activity(None)
            except Exception:  # noqa: BLE001 - main screen may be unmounted
                pass
            self.notify(display, severity="error")
            self._store_to_thread("touch", last_error=event.message)
            self._refresh_status()
            self._stop_status_timer()
            self._run_started_at = None
            self._maybe_sync_back()
            return
        self.controller._apply(event)
        chat = self.query_one(ChatPane)
        if isinstance(event, UserMessage):
            self._diff_shown.clear()
            self._store_to_thread("create_or_update", title=event.text[:60])
            self._refresh_tabs()
            chat.add_user_message(event.text)
            chat.set_activity("Thinking…")
            self._run_started_at = time.monotonic()
            self._start_status_timer()
        elif isinstance(event, ProgressMessage):
            chat.add_progress(event.text)
        elif isinstance(event, Message):
            chat.add_event(event)
        elif isinstance(event, MessageDelta):
            chat.add_delta(event)
        elif isinstance(event, AgentStarted):
            chat.clear_welcome()
            chat.set_activity("Thinking…")
            if event.sandbox_id:
                self.sandbox_id = event.sandbox_id
                if self.session_holder is not None:
                    self.session_holder["sandbox_id"] = event.sandbox_id
            self._store_to_thread(
                "create_or_update", model_alias=self.current_alias,
                project_name=self.project_selection.name,
                sandbox_id=event.sandbox_id or self.sandbox_id)
        elif isinstance(event, PlanUpdated):
            self.query_one(PlanPane).render_todos(event.todos)
            key = repr(event.todos)
            if key != self._last_plan_key:
                self._last_plan_key = key
                if event.todos:
                    chat.add_plan_block(event.todos)
                active = next(
                    (str(t.get("content", "")) for t in event.todos
                     if str(t.get("status")) == "in_progress"),
                    None,
                )
                chat.set_activity(f"Planning: {active[:40]}…" if active else "Thinking…")
        elif isinstance(event, ToolCallStarted):
            chat.add_tool_started(event)
            chat.set_activity(f"Running {event.name}…")
        elif isinstance(event, ToolCallResult):
            if event.path and event.path in self._diff_shown:
                # Full diff already rendered inline for this edit: skip the
                # bare "✓ File saved" line that would duplicate it.
                self._diff_shown.discard(event.path)
            else:
                chat.add_tool_result(event)
            chat.set_activity("Thinking…")
        elif isinstance(event, AgentFinished):
            _done = sum(1 for t in self.controller.todos if t.get("status") == "completed")
            _dur = (time.monotonic() - self._run_started_at) if self._run_started_at else None
            chat.add_finished_summary(
                _done, len(self.controller.todos), _dur,
                tool_error_count=event.tool_error_count or self.controller.tool_error_count,
                last_error=event.last_error or self.controller.last_tool_error,
                reason=event.reason,
                run_tokens=event.input_tokens + event.output_tokens)
            chat.set_activity(None)
            self._store_to_thread("add_tokens", event.input_tokens, event.output_tokens)
            if self.session_store is not None:
                try:
                    row = self.session_store.get(self._session_thread_id) or {}
                    self._session_tokens = (int(row.get("input_tokens") or 0)
                                            + int(row.get("output_tokens") or 0))
                except Exception:  # noqa: BLE001
                    pass
            self._maybe_sync_back()
        elif isinstance(event, DiffProduced):
            chat.add_diff_block(event)
            self._diff_shown.add(event.path)
        done = sum(1 for t in self.controller.todos if t.get("status") == "completed")
        self.query_one(StatusBar).update_status(
            self.controller.status, self.current_alias, self.sandbox_id, done, len(self.controller.todos),
            elapsed_s=(time.monotonic() - self._run_started_at) if self._run_started_at else None,
            error_count=self.controller.tool_error_count,
            session_tokens=self._session_tokens)
        if isinstance(event, AgentFinished):
            self._stop_status_timer()
            self._run_started_at = None

    def _save_always(self, request) -> None:
        """Persist Allow-always patterns for the approved actions and reload
        the live rules into the current runner."""
        store = getattr(self, "session_store", None)
        if store is None:
            return
        try:
            root = str(self.work_root)
            for raw in getattr(request, "actions", []) or []:
                if isinstance(raw, dict):
                    name, args = str(raw.get("name", "") or ""), raw.get("args", {}) or {}
                else:
                    name, args = str(getattr(raw, "name", "") or ""), getattr(raw, "args", {}) or {}
                action, resource = tool_call_action(name, args, self.work_root)
                store.save_approval(root, action, proposed_pattern(action, resource))
            from console.session_store import state_dir
            rules = load_rules(self.work_root, state_dir(), store.saved_approvals(root))
            self.controller.set_permissions(rules)
            self.notify("Saved approval rule")
        except Exception:  # noqa: BLE001 - approvals must never break the run
            logger.warning("saving approval rule failed", exc_info=True)

    async def _pump_stream(self, stream) -> None:
        async for event in stream:
            self._post(event)
            if isinstance(event, ApprovalRequested):
                result = await self.push_screen_wait(ApprovalScreen(event))
                if getattr(result, "always", False) and result.approve:
                    self._save_always(event)
                await self._pump_stream(self.controller.approve(
                    result.approve, result.reason, getattr(result, "always", False)))

    @work(exclusive=True)
    async def _pump(self, coro_factory) -> None:
        await self._pump_stream(coro_factory())

    def _main_suggest_widget(self) -> CommandSuggest | None:
        try:
            return self.query_one("#command-suggest", CommandSuggest)
        except Exception:  # noqa: BLE001 - main screen may be unmounted
            return None

    def _suggestion_args(self):
        descs = {a: f"{s.model} [{region_of(s.base_url)}]"
                 for a, s in getattr(self, "models", {}).items()}
        return sorted(getattr(self, "models", {})), descs, list(self.project_names)

    def _refresh_main_suggestions(self, value: str) -> None:
        if self._suggest_suppress is not None and value == self._suggest_suppress:
            self._suggest_suppress = None
            return
        widget = self._main_suggest_widget()
        if widget is None:
            return
        aliases, descs, projects = self._suggestion_args()
        widget.show(commands.command_suggestions(
            value, aliases, model_descriptions=descs, project_names=projects))

    def _complete_main_suggestion(self, submit_on_enter: bool = False) -> bool:
        widget = self._main_suggest_widget()
        if widget is None or not widget.is_visible:
            return False
        insert = widget.complete_highlighted()
        if not insert:
            return False
        pane = self.query_one(InputPane)
        if insert == pane.value:
            # Already fully typed: let Enter submit instead of completing.
            widget.hide()
            return False
        pane.value = insert
        try:
            pane.cursor_position = len(insert)
        except Exception:  # noqa: BLE001
            pass
        self._suggest_suppress = insert
        widget.hide()
        if submit_on_enter:
            # Enter executes the highlighted suggestion (OpenCode-style):
            # arg-taking commands submit bare ("/models") so their picker
            # opens; arg completions submit the full line and apply directly.
            self.action_submit_task()
        return True

    def _suggest_move(self, delta: int) -> None:
        widget = self._main_suggest_widget()
        if widget is None or not widget.is_visible:
            return
        if delta > 0:
            widget.action_cursor_down()
        else:
            widget.action_cursor_up()

    def _dismiss_main_suggestions(self) -> None:
        widget = self._main_suggest_widget()
        if widget is not None and widget.is_visible:
            try:
                self._suggest_suppress = self.query_one(InputPane).value
            except Exception:  # noqa: BLE001
                pass
            widget.hide()

    def on_input_changed(self, event: Input.Changed) -> None:
        if getattr(event.input, "id", None) == "input":
            self._refresh_main_suggestions(event.value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Plain Enter in the task input submits. (Priority bindings on
        ConsoleScreen intercept Enter while suggestions are visible; this
        handler is the fallback path.)"""
        if getattr(event.input, "id", None) == "input":
            if self._main_suggest_widget() is not None and self._main_suggest_widget().is_visible:
                self._complete_main_suggestion(submit_on_enter=True)
                return
            self.action_submit_task()

    def action_submit_task(self, pane: InputPane | None = None) -> None:
        pane = pane or self.query_one(InputPane)
        cmd = commands.parse(pane.value, self.controller.status)
        pane.value = ""
        if cmd.kind in ("task", "steer"):
            if not self.demo and self.missing_checks:
                details = "; ".join(c.detail for c in self.missing_checks)
                labels = ", ".join(c.label for c in self.missing_checks)
                self.notify(f"Missing: {labels} — {details}", severity="error")
                return
            if cmd.kind == "task":
                self._pump(lambda: self.controller.start(cmd.arg))
            else:
                self._pump(lambda: self.controller.steer(cmd.arg))
        elif cmd.kind == "cancel":
            self.action_cancel_run()
        elif cmd.kind == "connect":
            self.action_connect()
        elif cmd.kind == "provider":
            self._open_provider()
        elif cmd.kind == "models":
            self._change_models(cmd.arg)
        elif cmd.kind == "project":
            self._change_project(cmd.arg)
        elif cmd.kind == "quit":
            self.exit()
        elif cmd.kind == "help":
            self.action_toggle_help()
        elif cmd.kind == "demo":
            if self.demo:
                self.notify("Already in demo mode")
            else:
                self.notify("Demo runner is only available via --demo launch")
        elif cmd.kind == "diff":
            self.query_one(ChatPane).add_progress("Diffs are shown inline in the chat")
        elif cmd.kind == "sessions":
            self._open_sessions()
        elif cmd.kind == "new":
            self._new_session()

    def _open_sessions(self) -> None:
        if self.session_store is None:
            self.notify("Sessions unavailable", severity="warning")
            return
        try:
            rows = self.session_store.list_recent(30)
        except Exception:  # noqa: BLE001
            self.notify("Sessions unavailable", severity="warning")
            return
        if not rows:
            try:
                self.query_one(ChatPane).add_progress("No saved sessions yet")
            except Exception:  # noqa: BLE001 - main screen may be unmounted
                self.notify("No saved sessions yet")
            return
        self.push_screen(SessionSelectScreen(rows), self._on_session_picked)

    def _replay_into(self, chat, thread_id: str) -> None:
        """Render checkpoint history (messages + todos) into the chat."""
        if self.session_store is None:
            return
        from console.events import PlanUpdated as _PlanUpdated
        from console.runner import _content_text, _messages_to_events

        messages, todos = self.session_store.load_history(thread_id)
        seen: set[str] = set()
        names: dict[str, str] = {}
        paths: dict[str, str] = {}
        for msg in messages:
            get = (lambda k: msg.get(k)) if isinstance(msg, dict) else (
                lambda k: getattr(msg, k, None))
            mid = get("id")
            if mid and mid in seen:
                continue
            role = get("type") or "ai"
            if role in ("human", "user"):
                if mid:
                    seen.add(mid)
                text = _content_text(get("content"))
                if text.strip():
                    chat.add_user_message(text)
                continue
            for event in _messages_to_events([msg], seen, names, paths):
                self.controller._apply(event)
                if isinstance(event, Message):
                    chat.add_event(event)
                elif isinstance(event, ToolCallStarted):
                    chat.add_tool_started(event)
                elif isinstance(event, ToolCallResult):
                    chat.add_tool_result(event)
        if todos:
            self.controller._apply(_PlanUpdated(todos=list(todos)))
            self._last_plan_key = repr(todos)
            try:
                self.query_one(PlanPane).render_todos(list(todos))
            except Exception:  # noqa: BLE001
                pass

    def _refresh_tabs(self) -> None:
        try:
            widget = self.query_one("#session-tabs", SessionTabs)
        except Exception:  # noqa: BLE001 - main screen may be unmounted
            return
        tabs = []
        for tid in self._open_threads:
            label = "New session"
            if self.session_store is not None:
                try:
                    row = self.session_store.get(tid)
                except Exception:  # noqa: BLE001
                    row = None
                if row is not None and row.get("title"):
                    label = str(row["title"])
            tabs.append((tid, label))
        widget.refresh_tabs(tabs, self._session_thread_id)

    def _switch_blocked(self) -> bool:
        if self.controller.status in (
                AgentStatus.RUNNING, AgentStatus.AWAITING_APPROVAL, AgentStatus.CANCELLING):
            self.notify("Run in progress — cancel it (ctrl+c) before switching tabs",
                        severity="warning")
            return True
        return False

    def _switch_session(self, thread_id: str | None) -> None:
        if not thread_id or thread_id == self._session_thread_id:
            return
        if self._switch_blocked():
            return
        row = None
        if self.session_store is not None:
            try:
                row = self.session_store.get(thread_id)
            except Exception:  # noqa: BLE001
                row = None
            if row is None:
                self.notify("Session no longer exists", severity="warning")
                return
        if self.session_holder is not None:
            self.session_holder["thread_id"] = thread_id
            self.session_holder["sandbox_id"] = row.get("sandbox_id") if row else self.session_holder.get("sandbox_id")
        self.controller.invalidate_runner()
        if row is not None:
            self.sandbox_id = row.get("sandbox_id")
        self._diff_shown.clear()
        self._last_plan_key = None
        if thread_id not in self._open_threads:
            self._open_threads.append(thread_id)
        try:
            self.query_one(PlanPane).render_todos([])
        except Exception:  # noqa: BLE001 - main screen may be unmounted
            pass
        if row is not None:
            self._session_tokens = (int(row.get("input_tokens") or 0)
                                    + int(row.get("output_tokens") or 0))
        from console.widgets.home import HomeScreen as _HomeScreen

        # Replay checkpoint history: clear + render now when the main
        # screen is mounted, otherwise queue for ConsoleScreen.on_mount.
        try:
            chat = self.query_one(ChatPane)
            chat.clear_history()
            self._replay_into(chat, thread_id)
        except Exception:  # noqa: BLE001 - main screen still mounting
            self._pending_replay = thread_id
        if isinstance(self.screen, _HomeScreen):
            self._enter_console("")
        title = (row or {}).get("title") or thread_id
        try:
            self.query_one(ChatPane).add_progress(f"Resumed session: {title}")
        except Exception:  # noqa: BLE001 - main screen still mounting: queue it
            self._pending_progress = f"Resumed session: {title}"
        self._refresh_tabs()
        self._refresh_status()

    def _on_session_picked(self, thread_id: str | None) -> None:
        if thread_id:
            self._switch_session(thread_id)

    def _cycle_tab(self, delta: int) -> None:
        if len(self._open_threads) < 2 or self._switch_blocked():
            return
        current = self._session_thread_id
        idx = self._open_threads.index(current) if current in self._open_threads else 0
        target = self._open_threads[(idx + delta) % len(self._open_threads)]
        self._switch_session(target)

    def _close_active_tab(self) -> None:
        current = self._session_thread_id
        if current in self._open_threads and len(self._open_threads) <= 1:
            self.notify("Last tab — use /new for a fresh session", severity="warning")
            return
        if self._switch_blocked():
            return
        if current in self._open_threads:
            idx = self._open_threads.index(current)
            del self._open_threads[idx]
            target = self._open_threads[min(idx, len(self._open_threads) - 1)]
        else:
            target = self._open_threads[0] if self._open_threads else current
        self._switch_session(target)
        self._refresh_tabs()

    def _debug_log(self, msg: str) -> None:
        try:
            from console.session_store import state_dir

            path = state_dir() / "freeze-debug.log"
            with path.open("a") as fh:
                fh.write(f"{time.time():.3f} {msg}\n")
        except Exception:  # noqa: BLE001 - diagnostics must never break the UI
            pass

    def _go_home(self) -> None:
        """Switch to a FRESH home screen (wordmark + prompt) for a new session.

        A new HomeScreen instance is minted per visit: re-switching to the
        previously-removed instance wedges the live driver (remount of a
        removed screen), even though the headless pilot tolerates it.
        Deferred via call_next so the switch never runs inside the outgoing
        screen's message handler (the hazard _enter_console documents)."""
        from console.widgets.home import HomeScreen as _HomeScreen

        if isinstance(self.screen, _HomeScreen):
            return
        self._debug_log("go_home: minting fresh home screen")
        home = _HomeScreen(self.preflight_checks, self.current_alias, EXAMPLES,
                           project_name=self.project_selection.name)
        self._home_screen = home

        def _switch() -> None:
            self._debug_log("go_home: switching")
            try:
                self.switch_screen(home)
                self._debug_log("go_home: switch_screen returned")
            except Exception as exc:  # noqa: BLE001 - already switching/closed
                self._debug_log(f"go_home: switch failed: {exc!r}")
                logging.warning("session-tabs: switch to home failed: %s", exc)

        try:
            self.screen.call_next(_switch)
        except Exception:  # noqa: BLE001
            _switch()

    def _new_session(self) -> None:
        import uuid

        self._debug_log("_new_session entered")
        if self._switch_blocked():
            return
        current = self._session_thread_id
        # Reuse an unsaved empty tab instead of piling up "New session" tabs.
        unsaved = True
        if self.session_store is not None:
            try:
                unsaved = self.session_store.get(current) is None
            except Exception:  # noqa: BLE001
                unsaved = True
        if unsaved and current in self._open_threads:
            self._go_home()
            return
        new_id = uuid.uuid4().hex
        if self.session_holder is not None:
            self.session_holder["thread_id"] = new_id
        if new_id not in self._open_threads:
            self._open_threads.append(new_id)
        self.controller.invalidate_runner()
        self._diff_shown.clear()
        self._last_plan_key = None
        self._session_tokens = 0
        try:
            self.query_one(PlanPane).render_todos([])
        except Exception:  # noqa: BLE001
            pass
        # No tab refresh here: SessionTabs rebuilds via a worker, and
        # spawning it on a screen that is about to be switched away can
        # wedge the live driver. ConsoleScreen.on_mount refreshes tabs.
        self._go_home()
        self._refresh_status()

    def action_cancel_run(self) -> None:
        self._do_cancel()

    def _maybe_sync_back(self) -> None:
        """Copy sandbox project files back to host projects/ (off-loop)."""
        if self.sync_back is not None:
            self._sync_worker()

    @work(exclusive=False)
    async def _sync_worker(self) -> None:
        try:
            paths = await asyncio.to_thread(self.sync_back)
        except Exception as exc:  # noqa: BLE001 - surfacing, never fatal to the run
            self._post(ProgressMessage(text=f"⚠ Sync-back failed: {exc}"))
            self.notify(f"Sync-back failed: {exc}", severity="error")
            return
        if paths:
            self.project_names = self._discover_project_names()
            shown = ", ".join(paths[:5])
            self._post(ProgressMessage(
                text=f"Synced {len(paths)} file(s) to projects/ ({shown})"))
            self.notify(f"Synced {len(paths)} file(s) to projects/")

    def _start_status_timer(self) -> None:
        if self._status_timer is None:
            self._status_timer = self.set_interval(1.0, self._tick_status)

    def _stop_status_timer(self) -> None:
        if self._status_timer is not None:
            self._status_timer.stop()
            self._status_timer = None

    def _tick_status(self) -> None:
        if self._run_started_at and self.controller.status in (
                AgentStatus.RUNNING, AgentStatus.AWAITING_APPROVAL):
            self._refresh_status()

    def _refresh_status(self) -> None:
        done = sum(1 for t in self.controller.todos if t.get("status") == "completed")
        try:
            self.query_one(StatusBar).update_status(
                self.controller.status, self.current_alias, self.sandbox_id, done, len(self.controller.todos),
                elapsed_s=(time.monotonic() - self._run_started_at) if self._run_started_at else None,
                error_count=self.controller.tool_error_count,
                session_tokens=self._session_tokens)
        except Exception:  # noqa: BLE001 - main screen may be unmounted (home active)
            pass
        try:
            self.query_one("#prompt-model", Static).update(f"console · {self.current_alias}")
        except Exception:  # noqa: BLE001 - main screen may be unmounted (home active)
            pass

    def _load_provider_data(self) -> None:
        self._connections = []
        self._discovered = {}
        store = getattr(self, "session_store", None)
        if store is not None:
            try:
                self._connections = store.connections()
                self._discovered = store.discovered_models()
            except Exception:  # noqa: BLE001 - provider data is best-effort
                logger.warning("provider connections unavailable", exc_info=True)
                self._connections, self._discovered = [], {}

    def _preferred_ref(self) -> str:
        if DEFAULT_ALIAS in self.models:
            return DEFAULT_ALIAS
        nebius = sorted(r for r in self.models if r.startswith("nebius/"))
        if nebius:
            return nebius[0]
        for pid in PROVIDERS:
            refs = sorted(r for r in self.models if r.startswith(f"{pid}/"))
            if refs:
                return refs[0]
        return sorted(self.models)[0] if self.models else DEFAULT_ALIAS

    def _recompute_preflight(self) -> None:
        """Single source of truth for readiness checks (env + saved providers).

        Must run after any connection change: submits are blocked while a
        check is missing, so env-only recomputation would ignore a fresh
        /provider connect."""
        self.preflight_checks = [c for c in check_env(self.env) if c.label == "E2B_API_KEY"] + check_models(
            self.env, self._connections, self._discovered)
        self.missing_checks = [c for c in self.preflight_checks if not c.ok]
        self.missing_labels = missing(self.preflight_checks)
        self.missing = self.missing_labels

    def _refresh_models(self) -> None:
        self._load_provider_data()
        self._recompute_preflight()
        self.models = discover(self.env, self._connections, self._discovered)
        if self.models and self.selection.alias not in self.models:
            self.selection.set(self._preferred_ref())

    def _store_list(self, fn) -> list:
        store = getattr(self, "session_store", None)
        if store is None:
            return []
        try:
            return fn(store) or []
        except Exception:  # noqa: BLE001 - favorites/recent are best-effort
            return []

    def _open_provider(self) -> None:
        if self.session_store is None:
            self.notify("Provider connections unavailable (no session store)", severity="warning")
            return
        self._load_provider_data()
        customs = [c for c in self._connections if c.kind == "custom"]
        connected = {c.provider_id for c in self._connections}
        rows = provider_rows(PROVIDERS, customs, connected)
        self.push_screen(ProviderSelectScreen(rows, store=self.session_store, env=self.env),
                         self._on_provider_done)

    def _on_provider_done(self, result) -> None:
        self._refresh_models()
        if self._main_setup_done:
            try:
                self._refresh_status()
            except Exception:  # noqa: BLE001 - status bar may be unmounted
                pass
        elif isinstance(self.screen, HomeScreen):
            try:
                self.screen.set_model(self.current_alias)
            except Exception:  # noqa: BLE001 - home may be mid-teardown
                pass
        if result:
            count = sum(1 for s in self.models.values() if s.provider_id == result)
            self.notify(f"Connected {result} — {count} models available")
            self._open_model_picker()

    def _open_model_picker(self) -> None:
        if not self.models:
            self.notify("No models available — run /provider to connect a provider "
                        "or set NEBIUS_* in .env", severity="warning")
            return
        toggle = None
        if self.session_store is not None:
            def toggle(ref, _store=self.session_store):
                try:
                    return _store.toggle_favorite(ref)
                except Exception:  # noqa: BLE001 - best-effort
                    return False
        self.push_screen(
            ModelSelectScreen(self.models, self.current_alias,
                              favorites=self._store_list(lambda s: s.favorites()),
                              recent=self._store_list(lambda s: s.recent_picks()),
                              on_toggle_favorite=toggle),
            self._on_model_picked)

    def _change_models(self, alias: str) -> None:
        if not alias:
            self._open_model_picker()
            return
        try:
            spec = resolve(alias, self.env, self._connections, self._discovered)
        except UnknownModelError as exc:
            self.notify(str(exc), severity="error")
            return
        self._apply_model(spec.alias)

    def _on_model_picked(self, alias: str | None) -> None:
        if alias == "__connect__":
            self._open_provider()
        elif alias:
            self._apply_model(alias)
            store = getattr(self, "session_store", None)
            if store is not None:
                try:
                    store.record_pick(alias)
                except Exception:  # noqa: BLE001 - recent picks are best-effort
                    pass

    def _apply_model(self, alias: str) -> None:
        self.selection.set(alias)
        # Cached session runner carries the old model: rebuild next run.
        self.controller.invalidate_runner()
        live = self.controller.status in (AgentStatus.RUNNING, AgentStatus.AWAITING_APPROVAL)
        self.notify(f"model → {alias}{' (next run)' if live else ''}")
        if self._main_setup_done:
            self._refresh_status()
        elif isinstance(self.screen, HomeScreen):
            # Main screen not mounted yet (still on home): _refresh_status
            # queries StatusBar on it and would raise NoMatches.
            self.screen.set_model(alias)

    def _change_project(self, arg: str) -> None:
        if self.project_selection.locked:
            self.notify("Project is locked for this session (sandbox already created); "
                        "restart the console to change it", severity="error")
            return
        if not arg:
            if not self.project_names:
                self.notify("No projects found under projects/", severity="warning")
                return
            self.push_screen(ProjectSelectScreen(self.project_names, self.project_selection.name),
                             self._on_project_picked)
            return
        if arg not in self.project_names:
            self.notify(f"Unknown project '{arg}'. Choose one of: {', '.join(self.project_names)}",
                        severity="error")
            return
        self._apply_project(arg)

    def _apply_project(self, name: str) -> None:
        if self.project_selection.locked:
            self.notify("Project is locked for this session (sandbox already created); "
                        "restart the console to change it", severity="error")
            return
        self.project_selection.set(name)
        self.notify(f"project → {name}")
        if isinstance(self.screen, HomeScreen):
            self.screen.set_project(name)

    def _on_project_picked(self, name: str | None) -> None:
        if name:
            self._apply_project(name)

    @work(exclusive=True)
    async def _do_cancel(self) -> None:
        await self.controller.cancel()
        self._refresh_status()
        self.notify("Run cancelled")

    def action_connect(self) -> None:
        if self.sandbox_id:
            self.connected = True
            self.notify(f"Connected: {self.sandbox_id}")
        elif self.demo:
            self.notify("Demo mode — no sandbox")
        else:
            self.notify("Sandbox connects on first Run (Ctrl+Enter)")

    def action_toggle_help(self) -> None:
        self.push_screen(FirstRunScreen())
