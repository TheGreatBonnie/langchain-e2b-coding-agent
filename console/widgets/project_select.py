"""Modal project picker for the /project command."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import OptionList, Static
from textual.widgets.option_list import Option


class ProjectSelectScreen(ModalScreen[str]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, names: list[str], current: str | None):
        super().__init__()
        self.names = list(names)
        self.current = current

    def compose(self) -> ComposeResult:
        with Vertical(id="project-select"):
            yield Static("Select a project (Enter to apply, Esc to cancel)", classes="title")
            options = []
            for name in sorted(self.names):
                marker = "●" if name == self.current else "○"
                options.append(Option(f"{marker} {name}", id=name))
            yield OptionList(*options, id="project-options")

    def on_mount(self) -> None:
        options = self.query_one(OptionList)
        options.highlighted = (
            self.names.index(self.current) if self.current in self.names else 0
        )
        options.focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def action_cancel(self) -> None:
        self.dismiss(None)
