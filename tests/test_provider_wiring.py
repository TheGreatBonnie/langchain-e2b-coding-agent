import pytest

from console.app import OperatorConsole
from console.models import ConnectionRecord, ModelSelection
from console.preflight import check_models
from console.runner import ScriptedRunner
from console.session_store import SessionStore
from console.widgets.provider_select import ProviderSelectScreen

ENV_NEBIUS = {
    "NEBIUS_API_KEY": "k",
    "NEBIUS_MODEL": "deepseek-ai/DeepSeek-V4-Pro-0813",
    "NEBIUS_BASE_URL": "https://api.tokenfactory.uk-south1.nebius.com/v1",
}


def test_check_models_accepts_stored_connections_without_env():
    conn = ConnectionRecord("openrouter", "OpenRouter", "builtin",
                            "https://openrouter.ai/api/v1", "k")
    checks = check_models({}, connections=[conn],
                          discovered={"openrouter": {"x/y": "https://openrouter.ai/api/v1"}})
    catalog = next(c for c in checks if c.label == "model catalog")
    assert catalog.ok and "openrouter/x/y" in catalog.detail


@pytest.mark.asyncio
async def test_provider_command_opens_screen_and_ref_model_switches(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    store.save_connection(ConnectionRecord("openrouter", "OpenRouter", "builtin",
                                           "https://openrouter.ai/api/v1", "k"))
    store.replace_discovered("openrouter", {"x/y": "https://openrouter.ai/api/v1"})
    sel = ModelSelection("nebius/deepseek-pro")
    app = OperatorConsole(lambda t: ScriptedRunner([]), env=ENV_NEBIUS,
                          model_selection=sel, session_store=store)
    async with app.run_test() as pilot:
        app.query_one("#input").value = "/provider"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert isinstance(app.screen, ProviderSelectScreen)
        await pilot.press("escape")
        await pilot.pause()
        app.query_one("#input").value = "/models openrouter/x/y"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert sel.alias == "openrouter/x/y"
        # legacy bare alias still accepted as input, lands on the ref
        app.query_one("#input").value = "/models deepseek-pro"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert sel.alias == "nebius/deepseek-pro"
    store.close()
