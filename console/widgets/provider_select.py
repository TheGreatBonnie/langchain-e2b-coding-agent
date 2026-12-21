"""Modal provider picker + connect form for /provider (OpenCode palette style).

Built-in providers ask for the API key only — their endpoints live in the
console.models registry. The Base URL field appears only for custom
providers, where no known endpoint exists.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, OptionList, Static
from textual.widgets.option_list import Option

from console.connections import ProviderDiscoveryError, fetch_models_multi
from console.models import PROVIDERS, ConnectionRecord, provider_endpoints


@dataclass(frozen=True)
class ProviderRow:
    provider_id: str
    name: str
    base_url: str
    kind: str            # "builtin" | "custom"
    connected: bool


def provider_rows(providers, custom_records, connected_ids) -> list[ProviderRow]:
    rows = [ProviderRow(p.id, p.name, p.endpoints[0], "builtin", p.id in connected_ids)
            for p in providers.values()]
    rows += [ProviderRow(c.provider_id, c.display_name, c.base_url, "custom", True)
             for c in custom_records]
    return rows


def _slug(name: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-") or "custom"
    candidate, n = base, 2
    while candidate in taken:
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def _hints_text() -> Text:
    text = Text()
    text.append("select", style="white")
    text.append(" enter", style="dim")
    text.append("   ·   ", style="dim")
    text.append("close", style="white")
    text.append(" esc", style="dim")
    return text


class ProviderSelectScreen(ModalScreen[str]):
    BINDINGS = [Binding("escape", "cancel", "Cancel"),
                Binding("down", "cursor_down", "Next"),
                Binding("up", "cursor_up", "Previous")]

    def __init__(self, rows, *, store, env, fetch_models_fn=fetch_models_multi):
        super().__init__(classes="palette-modal")
        self.rows = list(rows)
        self.store = store
        self.env = env
        self.fetch_models_fn = fetch_models_fn
        self._built: list[Option] = []

    def _prompt(self, row: ProviderRow) -> Text:
        text = Text()
        if row.connected:
            text.append("✓ ", style="green")
        else:
            text.append("  ")
        text.append(row.name, style="white")
        text.append(f"  {row.base_url}", style="dim")
        return text

    def _build_options(self, filter_text: str = "") -> list[Option]:
        needle = (filter_text or "").strip().lower()

        def matches(row: ProviderRow) -> bool:
            return not needle or needle in f"{row.name} {row.provider_id}".lower()

        options: list[Option] = []
        for title, kind in (("Popular", "builtin"), ("Custom", "custom")):
            group = [r for r in self.rows if r.kind == kind and matches(r)]
            if not group:
                continue
            options.append(Option(Text(title, style="bold"),
                                  id=f"__section_{title}", disabled=True))
            options.extend(Option(self._prompt(r), id=r.provider_id) for r in group)
        if not needle or "custom" in needle:
            options.append(Option(Text("+ Custom provider…", style="white"), id="__custom__"))
        self._built = options
        return options

    def _first_enabled_index(self) -> int:
        for idx, option in enumerate(self._built):
            if not option.disabled:
                return idx
        return 0

    def _refresh_rows(self) -> None:
        customs = [c for c in self.store.connections() if c.kind == "custom"]
        connected = {c.provider_id for c in self.store.connections()}
        self.rows = provider_rows(PROVIDERS, customs, connected)
        search = self.query_one("#provider-search", Input).value
        options = self.query_one(OptionList)
        options.clear_options()
        options.add_options(self._build_options(search))
        options.highlighted = self._first_enabled_index()

    def compose(self) -> ComposeResult:
        with Vertical(id="provider-select"):
            yield Static("Connect an integration", classes="modal-title")
            with Horizontal(classes="modal-search-row"):
                yield Input(placeholder="Search", id="provider-search",
                            classes="modal-search")
                yield Static("esc", classes="modal-esc")
            yield OptionList(*self._build_options(), id="provider-options")
            with Horizontal(classes="modal-footer"):
                yield Static(_hints_text())

    def on_mount(self) -> None:
        options = self.query_one(OptionList)
        options.highlighted = self._first_enabled_index()
        options.focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "provider-search":
            return
        options = self.query_one(OptionList)
        options.clear_options()
        options.add_options(self._build_options(event.value))
        options.highlighted = self._first_enabled_index()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        option_id = event.option.id or ""
        if option_id == "__custom__":
            self._open_connect("", "", "custom")
            return
        row = next((r for r in self.rows if r.provider_id == option_id), None)
        if row is None:
            return
        if row.connected:
            self._open_account(row)
        else:
            self._open_connect(row.provider_id, row.name, row.kind)

    def _open_connect(self, provider_id: str, name: str, kind: str) -> None:
        screen = ProviderConnectScreen(provider_id, name, kind=kind, store=self.store,
                                       env=self.env, fetch_models_fn=self.fetch_models_fn)
        self.app.push_screen(screen, self._on_connect_done)

    def _on_connect_done(self, result: str | None) -> None:
        if result:
            self.dismiss(result)

    def _open_account(self, row: ProviderRow) -> None:
        screen = ProviderAccountScreen(row.provider_id, row.name)
        self.app.push_screen(screen, lambda action: self._on_account_action(row, action))

    def _on_account_action(self, row: ProviderRow, action: str | None) -> None:
        if action == "replace":
            self._open_connect(row.provider_id, row.name, row.kind)
        elif action == "disconnect":
            self.store.delete_connection(row.provider_id)
            self._refresh_rows()

    def action_cursor_down(self) -> None:
        self.query_one(OptionList).action_cursor_down()

    def action_cursor_up(self) -> None:
        self.query_one(OptionList).action_cursor_up()

    def action_cancel(self) -> None:
        self.dismiss(None)


class ProviderConnectScreen(ModalScreen[str]):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, provider_id, name, *, kind, store, env,
                 fetch_models_fn=fetch_models_multi):
        super().__init__()  # centered form panel (ModalScreen align: center middle), not top-anchored palette
        self.provider_id = provider_id
        self.display_name = name
        self.kind = kind
        self.store = store
        self.env = env
        self.fetch_models_fn = fetch_models_fn
        self._busy = False

    def _env_keys(self) -> tuple[str, ...]:
        spec = PROVIDERS.get(self.provider_id)
        return spec.env_keys if spec else ()

    def _key_hint(self) -> str:
        if any(self.env.get(k) for k in self._env_keys()):
            return "API key (env key present — leave blank to use it)"
        return "API key"

    def compose(self) -> ComposeResult:
        with Vertical(id="provider-connect"):
            with Horizontal(classes="modal-search-row"):
                yield Static(f"Connect {self.display_name or 'custom provider'}",
                             classes="modal-title")
                yield Static("esc", classes="modal-esc")
            if self.kind == "custom":
                yield Input(placeholder="Name", id="provider-name", classes="modal-search")
            yield Input(placeholder=self._key_hint(), id="provider-key",
                        password=True, classes="modal-search")
            if self.kind == "custom":
                yield Input(placeholder="Base URL", id="provider-base", classes="modal-search")
            yield Static("", id="provider-error")
            with Horizontal(id="provider-actions"):
                yield Button("Submit", id="provider-submit")

    def on_mount(self) -> None:
        self.query_one("#provider-key", Input).focus()

    def _show_error(self, message: str) -> None:
        self.query_one("#provider-error", Static).update(message)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id in ("provider-key", "provider-base", "provider-name"):
            asyncio.create_task(self._submit())

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "provider-submit":
            asyncio.create_task(self._submit())

    async def _submit(self) -> None:
        if self._busy:
            return
        key = self.query_one("#provider-key", Input).value.strip()
        if not key:
            key = next((self.env.get(k, "") for k in self._env_keys()
                        if self.env.get(k)), "")
        name = self.display_name
        if self.kind == "custom":
            base = self.query_one("#provider-base", Input).value.strip()
            endpoints = (base,) if base else ()
            name = self.query_one("#provider-name", Input).value.strip()
            if not name:
                self._show_error("Name is required")
                return
        else:
            endpoints = provider_endpoints(self.provider_id, self.env)
        if not key:
            self._show_error("API key is required")
            return
        if not endpoints:
            self._show_error("Base URL is required")
            return
        self._busy = True
        self._show_error("Connecting…")
        try:
            models = await asyncio.to_thread(self.fetch_models_fn, endpoints, key)
        except ProviderDiscoveryError as exc:
            self._busy = False
            self._show_error(str(exc))
            return
        provider_id = self.provider_id
        if self.kind == "custom" and not provider_id:
            taken = set(PROVIDERS) | {c.provider_id for c in self.store.connections()}
            provider_id = _slug(name, taken)
        self.store.save_connection(ConnectionRecord(
            provider_id, name, self.kind, endpoints[0], key))
        self.store.replace_discovered(provider_id, models)
        self.dismiss(provider_id)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ProviderAccountScreen(ModalScreen[str]):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, provider_id, name):
        super().__init__()  # centered like the connect form
        self.provider_id = provider_id
        self.display_name = name

    def compose(self) -> ComposeResult:
        with Vertical(id="provider-account"):
            yield Static(self.display_name, classes="modal-title")
            yield Button("Replace key", id="provider-replace")
            yield Button("Disconnect", id="provider-disconnect")

    def on_mount(self) -> None:
        self.query_one("#provider-replace", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "provider-replace":
            self.dismiss("replace")
        elif event.button.id == "provider-disconnect":
            self.dismiss("disconnect")

    def action_cancel(self) -> None:
        self.dismiss(None)
