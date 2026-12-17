"""Slash-command suggestion dropdown (OpenCode-style autosuggest)."""
from __future__ import annotations

from rich.text import Text
from textual.widgets import OptionList
from textual.widgets.option_list import Option

from console.commands import Suggestion


class CommandSuggest(OptionList):
    """Dropdown of command/argument suggestions above the prompt input.

    Hidden (display: none) until `show()` receives suggestions; keyboard
    navigation is driven by the owning screen's priority bindings, which
    call `complete_highlighted()` to fill the prompt instead of submitting.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._suggestions: list[Suggestion] = []
        self._visible = False
        self.styles.display = "none"

    @property
    def is_visible(self) -> bool:
        return self._visible

    def show(self, suggestions: list[Suggestion]) -> None:
        self._suggestions = list(suggestions)
        self.clear_options()
        if not self._suggestions:
            self.hide()
            return
        options = []
        for idx, sug in enumerate(self._suggestions):
            prompt = Text()
            prompt.append(sug.label, style="bold white")
            prompt.append(f"  {sug.description}", style="dim")
            options.append(Option(prompt, id=f"sug-{idx}"))
        self.add_options(options)
        self.highlighted = 0
        self._visible = True
        self.styles.display = "block"

    def hide(self) -> None:
        self._visible = False
        self._suggestions = []
        self.styles.display = "none"

    def complete_highlighted(self) -> str | None:
        """Insert text for the highlighted suggestion, or None."""
        idx = self.highlighted if self.highlighted is not None else 0
        if 0 <= idx < len(self._suggestions):
            return self._suggestions[idx].insert
        return None
