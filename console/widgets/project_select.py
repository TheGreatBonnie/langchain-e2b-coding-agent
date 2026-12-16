"""Modal project picker for the /project command (OpenCode palette style)."""
from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from console.widgets.model_select import _hints_text


class ProjectSelectScreen(ModalScreen[str]):
    BINDINGS = [("escape", "cancel", "Cancel"),
                ("down", "cursor_down", "Next"),
                ("up", "cursor_up", "Previous")]

    def __init__(self, names: list[str], current: str | None):
        super().__init__(classes="palette-modal")
        self.names = list(names)
        self.current = current
        self._built: list[Option] = []

    def _prompt(self, name: str) -> Text:
        text = Text()
        if name == self.current:
            text.append("■ ", style="#5b8def")
            text.append(name, style="bold white")
        else:
            text.append("  ")
            text.append(name, style="white")
        return text

    def _build_options(self, filter_text: str = "") -> list[Option]:
        needle = (filter_text or "").strip().lower()
        matched = [n for n in sorted(self.names) if needle in n.lower()]
        options: list[Option] = []
        if matched:
            options.append(Option(Text("Projects", style="bold"),
                                  id="__section_projects", disabled=True))
            options.extend(Option(self._prompt(n), id=n) for n in matched)
        self._built = options
        return options

    def _highlight_index(self) -> int:
        for idx, option in enumerate(self._built):
            if option.id == self.current:
                return idx
        for idx, option in enumerate(self._built):
            if not option.disabled:
                return idx
        return 0

    def _selected_name(self) -> str | None:
        options = self.query_one(OptionList)
        idx = options.highlighted
        if idx is not None and 0 <= idx < len(self._built):
            option = self._built[idx]
            if not option.disabled:
                return str(option.id)
        for option in self._built:
            if not option.disabled:
                return str(option.id)
        return None

    def compose(self) -> ComposeResult:
        with Vertical(id="project-select"):
            with Horizontal(classes="modal-search-row"):
                yield Input(placeholder="Search projects", id="project-search",
                            classes="modal-search")
                yield Static("esc", classes="modal-esc")
            yield OptionList(*self._build_options(), id="project-options")
            with Horizontal(classes="modal-footer"):
                yield Static(_hints_text())

    def on_mount(self) -> None:
        options = self.query_one(OptionList)
        options.highlighted = self._highlight_index()
        options.focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "project-search":
            return
        options = self.query_one(OptionList)
        options.clear_options()
        options.add_options(self._build_options(event.value))
        options.highlighted = self._highlight_index()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "project-search":
            name = self._selected_name()
            if name:
                self.dismiss(name)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def action_cursor_down(self) -> None:
        self.query_one(OptionList).action_cursor_down()

    def action_cursor_up(self) -> None:
        self.query_one(OptionList).action_cursor_up()

    def action_cancel(self) -> None:
        self.dismiss(None)
