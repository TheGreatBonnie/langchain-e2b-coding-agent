"""Modal session picker for resuming a past conversation (palette style)."""
from __future__ import annotations

import time

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from console.render import fmt_tokens
from console.widgets.model_select import _hints_text


def _rel_time(ts: float | None) -> str:
    if not ts:
        return "?"
    delta = max(0, time.time() - float(ts))
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{int(delta // 60)}m ago"
    if delta < 86400:
        return f"{int(delta // 3600)}h ago"
    return f"{int(delta // 86400)}d ago"


class SessionSelectScreen(ModalScreen[str]):
    BINDINGS = [("escape", "cancel", "Cancel"),
                ("down", "cursor_down", "Next"),
                ("up", "cursor_up", "Previous")]

    def __init__(self, rows: list[dict]):
        super().__init__(classes="palette-modal")
        self.rows = list(rows)
        self._built: list[Option] = []

    def _prompt(self, row: dict, latest: bool) -> Text:
        text = Text()
        total = int(row.get("input_tokens") or 0) + int(row.get("output_tokens") or 0)
        text.append("■ " if latest else "  ", style="#5b8def")
        text.append(str(row.get("title") or "(untitled)"),
                    style="bold white" if latest else "white")
        meta = (f"{row.get('model_alias') or '?'} · {row.get('project_name') or 'scratch'}"
                f" · {_rel_time(row.get('updated_at'))} · {fmt_tokens(total)} tok")
        text.append(f"  {meta}", style="dim")
        return text

    def _build_options(self, filter_text: str = "") -> list[Option]:
        needle = (filter_text or "").strip().lower()
        matched = [r for r in self.rows
                   if not needle or needle in " ".join(
                       str(r.get(k) or "") for k in
                       ("title", "model_alias", "project_name")).lower()]
        options: list[Option] = []
        if matched:
            options.append(Option(Text("Sessions", style="bold"),
                                  id="__section_sessions", disabled=True))
            options.extend(
                Option(self._prompt(r, latest=(i == 0)), id=str(r["thread_id"]))
                for i, r in enumerate(matched))
        self._built = options
        return options

    def _highlight_index(self) -> int:
        for idx, option in enumerate(self._built):
            if not option.disabled:
                return idx
        return 0

    def compose(self) -> ComposeResult:
        with Vertical(id="session-select"):
            with Horizontal(classes="modal-search-row"):
                yield Input(placeholder="Search sessions", id="session-search",
                            classes="modal-search")
                yield Static("esc", classes="modal-esc")
            yield OptionList(*self._build_options(), id="session-options")
            with Horizontal(classes="modal-footer"):
                yield Static(_hints_text())

    def on_mount(self) -> None:
        options = self.query_one(OptionList)
        options.highlighted = self._highlight_index()
        options.focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "session-search":
            return
        options = self.query_one(OptionList)
        options.clear_options()
        options.add_options(self._build_options(event.value))
        options.highlighted = self._highlight_index()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "session-search":
            self._select_highlighted()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(str(event.option.id))

    def _select_highlighted(self) -> None:
        idx = self.query_one(OptionList).highlighted
        if idx is not None and 0 <= idx < len(self._built) and not self._built[idx].disabled:
            self.dismiss(str(self._built[idx].id))

    def action_cursor_down(self) -> None:
        self.query_one(OptionList).action_cursor_down()

    def action_cursor_up(self) -> None:
        self.query_one(OptionList).action_cursor_up()

    def action_cancel(self) -> None:
        self.dismiss(None)
