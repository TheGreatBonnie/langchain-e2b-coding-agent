"""Modal model picker for the /model command (OpenCode palette style)."""
from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from console.models import PROVIDERS, ModelSpec, region_of


def _hints_text() -> Text:
    text = Text()
    text.append("enter", style="white")
    text.append(" select", style="dim")
    text.append("   ·   ", style="dim")
    text.append("ctrl+f", style="white")
    text.append(" favorite", style="dim")
    text.append("   ·   ", style="dim")
    text.append("ctrl+a", style="white")
    text.append(" connect", style="dim")
    text.append("   ·   ", style="dim")
    text.append("esc", style="white")
    text.append(" close", style="dim")
    return text


def _display_name(spec: ModelSpec) -> str:
    """One clean label per row, OpenCode-style: last path segment of the
    upstream model id with separators as spaces (no ref/id/region echoes)."""
    segment = spec.model.rsplit("/", 1)[-1].replace("-", " ").replace("_", " ")
    if segment:
        segment = segment[:1].upper() + segment[1:]
    if len(segment) > 56:
        return segment[:55].rstrip() + "…"
    return segment


class ModelSelectScreen(ModalScreen[str]):
    BINDINGS = [("escape", "cancel", "Cancel"),
                ("down", "cursor_down", "Next"),
                ("up", "cursor_up", "Previous"),
                Binding("ctrl+f", "toggle_favorite", "Favorite", priority=True),
                Binding("ctrl+a", "connect", "Connect integration", priority=True)]

    def __init__(self, specs: dict[str, ModelSpec], current: str, *,
                 favorites=(), recent=(), on_toggle_favorite=None):
        super().__init__(classes="palette-modal")
        self.specs = specs
        self.current = current
        self.favorites = list(favorites)
        self.recent = list(recent)
        self.on_toggle_favorite = on_toggle_favorite
        self._filter = ""
        self._built: list[Option] = []
        names = {alias: _display_name(spec) for alias, spec in specs.items()}
        counts: dict[str, int] = {}
        for name in names.values():
            counts[name] = counts.get(name, 0) + 1
        # Colliding display names (curated alias + discovered same model)
        # fall back to the full ref so rows stay distinguishable.
        self._labels = {alias: (name if counts[name] == 1 else alias)
                        for alias, name in names.items()}

    def _prompt(self, alias: str) -> Text:
        text = Text()
        if alias == self.current:
            text.append("■ ", style="#5b8def")
        else:
            text.append("  ")
        text.append(self._labels.get(alias, alias),
                    style="bold white" if alias == self.current else "white")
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
        shown: set[str] = set()

        def take(aliases) -> list[str]:
            out = []
            for a in aliases:
                if a in self.specs and a not in shown and matches(a):
                    shown.add(a)
                    out.append(a)
            return out

        recent = take(self.recent)
        if recent:
            groups.append(("Recent", recent))
        favorites = take(self.favorites)
        if favorites:
            groups.append(("Favorites", favorites))
        by_provider: dict[str, list[str]] = {}
        for alias in sorted(self.specs):
            by_provider.setdefault(self.specs[alias].provider_id, []).append(alias)
        ordered_pids = [p for p in PROVIDERS if p in by_provider]
        ordered_pids += sorted(p for p in by_provider if p not in PROVIDERS)
        for pid in ordered_pids:
            aliases = take(by_provider[pid])
            if aliases:
                title = PROVIDERS[pid].name if pid in PROVIDERS else pid
                groups.append((title, aliases))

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
        self._filter = event.value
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

    def action_toggle_favorite(self) -> None:
        ref = self._selected_alias()
        if not ref:
            return
        if self.on_toggle_favorite:
            self.on_toggle_favorite(ref)
        if ref in self.favorites:
            self.favorites.remove(ref)
        else:
            self.favorites.append(ref)
        options = self.query_one(OptionList)
        options.clear_options()
        options.add_options(self._build_options(self._filter))
        for idx, option in enumerate(self._built):
            if option.id == ref:
                options.highlighted = idx
                break

    def action_connect(self) -> None:
        self.dismiss("__connect__")

    def action_cancel(self) -> None:
        self.dismiss(None)
