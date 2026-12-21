import pytest
from textual.app import App

from console.connections import ProviderDiscoveryError
from console.models import PROVIDERS
from console.session_store import SessionStore
from console.widgets.provider_select import ProviderSelectScreen, provider_rows


@pytest.mark.asyncio
async def test_connect_form_saves_key_and_discovered_models(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    rows = provider_rows(PROVIDERS, [], set())

    class A(App):
        def on_mount(self):
            self.push_screen(
                ProviderSelectScreen(rows, store=store, env={},
                                     fetch_models_fn=lambda eps, k: {m: eps[0] for m in ("m1", "m2")}),
                lambda r: setattr(self, "result", r))

    app = A()
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("down")       # Popular rows: nebius(0th enabled) -> openrouter
        await pilot.press("enter")      # opens the OpenRouter connect form
        await pilot.pause()
        await pilot.press(*"sk-or-test")  # key Input is focused on mount
        await pilot.click("#provider-submit")
        await pilot.pause()
        assert app.result == "openrouter"
    conns = {c.provider_id: c for c in store.connections()}
    assert conns["openrouter"].api_key == "sk-or-test"
    assert conns["openrouter"].base_url == "https://openrouter.ai/api/v1"
    assert store.discovered_models() == {
        "openrouter": {"m1": "https://openrouter.ai/api/v1",
                       "m2": "https://openrouter.ai/api/v1"}}
    store.close()


@pytest.mark.asyncio
async def test_connect_form_failure_saves_nothing(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    rows = provider_rows(PROVIDERS, [], set())

    def reject(endpoints, key):
        raise ProviderDiscoveryError(
            "provider rejected the key (HTTP 401) at https://openrouter.ai/api/v1/models",
            status=401)

    class A(App):
        def on_mount(self):
            self.push_screen(
                ProviderSelectScreen(rows, store=store, env={}, fetch_models_fn=reject))

    app = A()
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter")      # Nebius row (first, Popular order)
        await pilot.pause()
        await pilot.press(*"bad-key")
        await pilot.click("#provider-submit")
        await pilot.pause()
        from textual.widgets import Static
        assert "401" in str(app.screen.query_one("#provider-error", Static).render())
    assert store.connections() == []
    store.close()
