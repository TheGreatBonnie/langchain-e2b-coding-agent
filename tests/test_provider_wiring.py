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
    store.save_connection(ConnectionRecord("nebius", "Nebius Token Factory", "builtin",
                                           "https://api.tokenfactory.uk-south1.nebius.com/v1", "k"))
    store.replace_discovered("nebius", {"deepseek-pro": "https://api.tokenfactory.uk-south1.nebius.com/v1"})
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


@pytest.mark.asyncio
async def test_connect_refreshes_preflight_so_submit_is_not_blocked(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    sel = ModelSelection("nebius/deepseek-pro")
    app = OperatorConsole(lambda t: ScriptedRunner([]), env={"E2B_API_KEY": "e"},
                          model_selection=sel, session_store=store)
    async with app.run_test() as pilot:
        await pilot.pause()
        # no key, no models: preflight blocks
        assert app.missing_checks
        store.save_connection(ConnectionRecord("nebius", "Nebius Token Factory",
                                               "builtin", "https://x/v1", "k"))
        store.replace_discovered("nebius", {"deepseek-pro": "https://x/v1"})
        app._refresh_models()   # same path the /provider dismissal takes
        await pilot.pause()
        assert app.missing_checks == []
        assert app.models
    store.close()


@pytest.mark.asyncio
async def test_always_saves_rule_and_reloads_runner_permissions(tmp_path):
    from console.events import ApprovalRequested
    store = SessionStore(tmp_path / "s.db")
    captured = {}

    class FakeRunner:
        def set_permissions(self, rules):
            captured["rules"] = rules

    app = OperatorConsole(lambda t: ScriptedRunner([]), env={},
                          session_store=store, work_root=tmp_path)
    app.controller._runner = FakeRunner()
    req = ApprovalRequested(
        "i1", [{"name": "execute", "args": {"command": "git status --short"}}], [])
    app._save_always(req)
    saved = store.saved_approvals(str(tmp_path))
    assert [(r.action, r.resource) for r in saved] == [("shell", "git status *")]
    assert captured["rules"].decide("shell", "git status --short") == "allow"
    store.close()
