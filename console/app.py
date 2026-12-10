from __future__ import annotations
from collections.abc import Mapping
from typing import Callable

from textual import on, work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.message import Message as TMessage
from textual.widgets import Footer, Header, TabbedContent, TabPane

from console import commands
from console.controller import AgentController
from console.events import (
    AgentEvent, AgentStatus, ApprovalRequested, DiffProduced, Message,
    PlanUpdated, ToolCallResult, ToolCallStarted,
)
from console.models import (
    DEFAULT_ALIAS, ModelSelection, UnknownModelError, discover, region_of, resolve,
)
from console.preflight import check_env, missing
from console.runner import SessionRunner
from console.widgets.approval import ApprovalScreen
from console.widgets.chat_pane import ChatPane
from console.widgets.diff_pane import DiffPane
from console.widgets.input_pane import InputPane
from console.widgets.model_select import ModelSelectScreen
from console.widgets.plan import PlanPane
from console.widgets.status_bar import StatusBar
from console.widgets.tool_log import ToolLogPane
from console.widgets.welcome import FirstRunScreen

EXAMPLES = ["Write tests for main.py", "Fix the off-by-one in pagination",
            "Use task(researcher) to study async SQLAlchemy"]


class AgentEventMessage(TMessage):
    def __init__(self, event: AgentEvent):
        super().__init__()
        self.event = event


class OperatorConsole(App):
    CSS_PATH = ["console.tcss", "theme.tcss"]
    BINDINGS = [("ctrl+enter", "submit_task", "Run"), ("ctrl+c", "cancel_run", "Cancel"),
                ("ctrl+g", "connect", "Connect"), ("f1", "toggle_help", "Help"),
                ("ctrl+q", "quit", "Quit")]

    def __init__(self, runner_factory: Callable[[str], SessionRunner], *,
                 demo: bool = False, first_run: bool = False,
                 env: Mapping[str, str] | None = None,
                 model_selection: ModelSelection | None = None):
        super().__init__()
        import os
        self.runner_factory = runner_factory
        self.demo = demo
        self.first_run = first_run
        self.env = dict(os.environ) if env is None else dict(env)
        self.models = discover(self.env)
        default = (DEFAULT_ALIAS if DEFAULT_ALIAS in self.models
                   else next(iter(self.models), DEFAULT_ALIAS))
        self.selection = model_selection or ModelSelection(default)
        self.controller = AgentController(runner_factory)
        self.sandbox_id: str | None = None
        self.connected = False

    @property
    def current_alias(self) -> str:
        return self.selection.alias

    def compose(self) -> ComposeResult:
        yield Header()
        yield StatusBar()
        with Horizontal(id="main"):
            yield ChatPane()
            with Vertical(id="right"):
                yield ToolLogPane()
                with TabbedContent():
                    with TabPane("Plan", id="plan"):
                        yield PlanPane()
                    with TabPane("Diff", id="diff"):
                        yield DiffPane()
        yield InputPane()
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(StatusBar).update_status(AgentStatus.IDLE, self.current_alias, None, 0, 0)
        checks = check_env(self.env)
        self.query_one(ChatPane).show_welcome({"checks": checks, "examples": EXAMPLES})
        if missing(checks):
            self.notify(f"Missing: {', '.join(missing(checks))}", severity="warning")
        if self.first_run and not self.demo:
            self.push_screen(FirstRunScreen())

    def _post(self, event: AgentEvent) -> None:
        self.post_message(AgentEventMessage(event))

    @on(AgentEventMessage)
    def _apply(self, msg: AgentEventMessage) -> None:
        event = msg.event
        self.controller._apply(event)
        chat = self.query_one(ChatPane)
        if isinstance(event, Message):
            chat.add_event(event)
        elif isinstance(event, PlanUpdated):
            self.query_one(PlanPane).render_todos(event.todos)
        elif isinstance(event, ToolCallStarted):
            self.query_one(ToolLogPane).upsert_started(event)
        elif isinstance(event, ToolCallResult):
            self.query_one(ToolLogPane).upsert_result(event)
        elif isinstance(event, DiffProduced):
            self.query_one(DiffPane).add_diff(event)
        done = sum(1 for t in self.controller.todos if t.get("status") == "completed")
        self.query_one(StatusBar).update_status(
            self.controller.status, self.current_alias, self.sandbox_id, done, len(self.controller.todos))

    @work(exclusive=True)
    async def _pump(self, coro_factory) -> None:
        async for event in coro_factory():
            self._post(event)
            if isinstance(event, ApprovalRequested):
                result = await self.push_screen_wait(ApprovalScreen(event))
                async for follow in self.controller.approve(result.approve, result.reason):
                    self._post(follow)

    def action_submit_task(self) -> None:
        pane = self.query_one(InputPane)
        cmd = commands.parse(pane.value, self.controller.status)
        pane.value = ""
        if cmd.kind == "task":
            self._pump(lambda: self.controller.start(cmd.arg))
        elif cmd.kind == "steer":
            self._pump(lambda: self.controller.steer(cmd.arg))
        elif cmd.kind == "cancel":
            self.action_cancel_run()
        elif cmd.kind == "connect":
            self.action_connect()
        elif cmd.kind == "models":
            self._list_models()
        elif cmd.kind == "model":
            self._change_model(cmd.arg)

    def action_cancel_run(self) -> None:
        self._do_cancel()

    def _refresh_status(self) -> None:
        done = sum(1 for t in self.controller.todos if t.get("status") == "completed")
        self.query_one(StatusBar).update_status(
            self.controller.status, self.current_alias, self.sandbox_id, done, len(self.controller.todos))

    def _list_models(self) -> None:
        if not self.models:
            self.notify("No Nebius models configured — set NEBIUS_* in .env", severity="warning")
            return
        lines = [
            f"{'●' if alias == self.current_alias else '○'} {alias:<20} "
            f"{spec.model}  [{region_of(spec.base_url)}]"
            for alias, spec in sorted(self.models.items())
        ]
        self.query_one(ChatPane).write_catalog(lines)

    def _change_model(self, alias: str) -> None:
        if not alias:
            if not self.models:
                self.notify("No Nebius models configured — set NEBIUS_* in .env", severity="warning")
                return
            self.push_screen(ModelSelectScreen(self.models, self.current_alias), self._on_model_picked)
            return
        try:
            spec = resolve(alias, self.env)
        except UnknownModelError as exc:
            self.notify(str(exc), severity="error")
            return
        self._apply_model(spec.alias)

    def _on_model_picked(self, alias: str | None) -> None:
        if alias:
            self._apply_model(alias)

    def _apply_model(self, alias: str) -> None:
        self.selection.set(alias)
        live = self.controller.status in (AgentStatus.RUNNING, AgentStatus.AWAITING_APPROVAL)
        self.notify(f"model → {alias}{' (next run)' if live else ''}")
        self._refresh_status()

    @work(exclusive=True)
    async def _do_cancel(self) -> None:
        await self.controller.cancel()
        self._refresh_status()
        self.notify("Run cancelled")

    def action_connect(self) -> None:
        self.connected = True
        self.sandbox_id = "sandbox-pending"
        self.notify("Connect requested")

    def action_toggle_help(self) -> None:
        self.push_screen(FirstRunScreen())
