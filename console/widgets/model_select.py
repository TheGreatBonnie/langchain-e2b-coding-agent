"""Modal model picker for the /model command (OpenCode palette style)."""
from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from console.models import ModelSpec, region_of


def _hints_text() -> Text:
    text = Text()
    text.append("select", style="white")
    text.append(" enter", style="dim")
    text.append("   ·   ", style="dim")
    text.append("close", style="white")
    text.append(" esc", style="dim")
    return text


class ModelSelectScreen(ModalScreen[str]):
    BINDINGS = [("escape", "cancel", "Cancel"),
                ("down", "cursor_down", "Next"),
                ("up", "cursor_up", "Previous")]

    def __init__(self, specs: dict[str, ModelSpec], current: str):
        super().__init__(classes="palette-modal")
        self.specs = specs
        self.current = current
        self._built: list[Option] = []

    def _prompt(self, alias: str) -> Text:
        spec = self.specs[alias]
        text = Text()
        if alias == self.current:
            text.append("■ ", style="#5b8def")
        else:
            text.append("  ")
        text.append(alias, style="bold white" if alias == self.current else "white")
        text.append(f"  {spec.model}  [{region_of(spec.base_url)}]", style="dim")
        return text

    def _build_options(self, filter_text: str = "") -> list[Option]:
        needle = (filter_text or "").strip().lower()

        def matches(alias: str) -> bool:
            if not needle:
                return True
            spec = self.specs[alias]
            haystack = f"{alias} {spec.model} {region_of(spec.base_url)}".lower()
            return needle in haystack

        groups: list[tuple[str, list[str]]] = []
        if self.current in self.specs and matches(self.current):
            groups.append(("Current", [self.current]))
        by_region: dict[str, list[str]] = {}
        for alias in sorted(self.specs):
            if alias == self.current or not matches(alias):
                continue
            by_region.setdefault(region_of(self.specs[alias].base_url), []).append(alias)
        groups.extend((region, by_region[region]) for region in sorted(by_region))

        options: list[Option] = []
        for title, aliases in groups:
            options.append(Option(Text(title, style="bold"),
                                  id=f"__section_{title}", disabled=True))
            options.extend(Option(self._prompt(a), id=a) for a in aliases)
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

    def _selected_alias(self) -> str | None:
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
        with Vertical(id="model-select"):
            with Horizontal(classes="modal-search-row"):
                yield Input(placeholder="Search models", id="model-search",
                            classes="modal-search")
                yield Static("esc", classes="modal-esc")
            yield OptionList(*self._build_options(), id="model-options")
            with Horizontal(classes="modal-footer"):
                yield Static(_hints_text())

    def on_mount(self) -> None:
        options = self.query_one(OptionList)
        options.highlighted = self._highlight_index()
        options.focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "model-search":
            return
        options = self.query_one(OptionList)
        options.clear_options()
        options.add_options(self._build_options(event.value))
        options.highlighted = self._highlight_index()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "model-search":
            alias = self._selected_alias()
            if alias:
                self.dismiss(alias)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def action_cursor_down(self) -> None:
        self.query_one(OptionList).action_cursor_down()

    def action_cursor_up(self) -> None:
        self.query_one(OptionList).action_cursor_up()

    def action_cancel(self) -> None:
        self.dismiss(None)
