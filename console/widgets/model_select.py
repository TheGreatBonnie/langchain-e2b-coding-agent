"""Modal model picker for the /model command."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import OptionList, Static
from textual.widgets.option_list import Option

from console.models import ModelSpec, region_of


class ModelSelectScreen(ModalScreen[str]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, specs: dict[str, ModelSpec], current: str):
        super().__init__()
        self.specs = specs
        self.current = current

    def compose(self) -> ComposeResult:
        with Vertical(id="model-select"):
            yield Static("Select a model (Enter to apply, Esc to cancel)", classes="title")
            options = []
            for alias in sorted(self.specs):
                spec = self.specs[alias]
                marker = "●" if alias == self.current else "○"
                options.append(Option(
                    f"{marker} {alias:<20} {spec.model}  [{region_of(spec.base_url)}]", id=alias))
            yield OptionList(*options, id="model-options")

    def on_mount(self) -> None:
        options = self.query_one(OptionList)
        aliases = sorted(self.specs)
        options.highlighted = aliases.index(self.current) if self.current in aliases else 0
        options.focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def action_cancel(self) -> None:
        self.dismiss(None)
