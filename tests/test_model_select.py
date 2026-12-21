import pytest
from textual.app import App
from console.models import discover
from console.widgets.model_select import ModelSelectScreen

ENV = {
    "NEBIUS_API_KEY": "k",
    "NEBIUS_MODEL": "deepseek-ai/DeepSeek-V4-Pro-0813",
    "NEBIUS_BASE_URL": "https://api.tokenfactory.uk-south1.nebius.com/v1",
    "NEBIUS_DEEPSEEK_FLASH_MODEL": "deepseek-ai/DeepSeek-V4.1-Flash-1017",
    "NEBIUS_DEEPSEEK_FLASH_BASE_URL": "https://api.tokenfactory.us-north1.nebius.com/v1/",
}


def _specs():
    """Catalog as live discovery would produce it (saved connection + cache)."""
    from console.models import ConnectionRecord
    conn = ConnectionRecord("nebius", "Nebius Token Factory", "builtin",
                            "https://api.tokenfactory.uk-south1.nebius.com/v1", "k")
    return discover({}, connections=[conn], discovered={"nebius": {
        "deepseek-pro": "https://api.tokenfactory.uk-south1.nebius.com/v1",
        "deepseek-flash": "https://api.tokenfactory.us-north1.nebius.com/v1"}})


@pytest.mark.asyncio
async def test_picker_dismisses_with_highlighted_alias():
    specs = _specs()

    class A(App):
        def on_mount(self):
            self.push_screen(ModelSelectScreen(specs, "nebius/deepseek-pro"), self._got)

        def _got(self, alias):
            self.picked = alias

    app = A()
    async with app.run_test() as pilot:
        await pilot.press("enter")
        await pilot.pause()
        assert app.picked in specs


@pytest.mark.asyncio
async def test_picker_highlights_current_alias():
    specs = _specs()

    class A(App):
        def on_mount(self):
            self.push_screen(ModelSelectScreen(specs, "nebius/deepseek-pro"), self._got)

        def _got(self, alias):
            self.picked = alias

    app = A()
    async with app.run_test() as pilot:
        await pilot.press("enter")
        await pilot.pause()
        assert app.picked == "nebius/deepseek-pro"


def test_main_demo_selection_without_store_is_default_only(tmp_path, monkeypatch):
    # Demo mode has no session store, and .env pairs alone list nothing
    # (live-only catalog): selection falls back to the default ref.
    import os
    import sys
    import console.__main__ as entry

    captured = {}

    class FakeConsole:
        def __init__(self, factory, **kwargs):
            captured["factory"] = factory
            captured.update(kwargs)

        def run(self):
            pass

    monkeypatch.setattr(entry, "OperatorConsole", FakeConsole)
    monkeypatch.setattr(sys, "argv", ["console", "--demo"])
    for key in [k for k in os.environ if k.startswith("NEBIUS_")]:
        monkeypatch.delenv(key, raising=False)
    (tmp_path / ".env").write_text(
        "NEBIUS_API_KEY=k\n"
        "NEBIUS_DEEPSEEK_FLASH_MODEL=deepseek-ai/DeepSeek-V4.1-Flash-1017\n"
        "NEBIUS_DEEPSEEK_FLASH_BASE_URL=https://api.tokenfactory.us-north1.nebius.com/v1/\n"
    )
    monkeypatch.chdir(tmp_path)

    entry.main()

    assert captured["model_selection"].alias == "nebius/deepseek-pro"
    assert captured["first_run"] is False
    assert captured["demo"] is True


@pytest.mark.asyncio
async def test_picker_is_palette_anchored_and_shrinks_on_narrow_terminals():
    from pathlib import Path

    specs = _specs()
    css = Path("console/console.tcss").read_text()

    class A(App):
        CSS = css

        def on_mount(self):
            self.push_screen(ModelSelectScreen(specs, "nebius/deepseek-pro"))

    app = A()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        r = app.screen.query_one("#model-select").region
        assert r.x == (120 - r.width) // 2
        assert r.y == 6  # palette anchor: top padding, not vertical centering

    narrow = A()
    async with narrow.run_test(size=(60, 40)) as pilot:
        await pilot.pause()
        r = narrow.screen.query_one("#model-select").region
        assert r.width <= 57  # max-width: 95% of 60
        assert r.x == (60 - r.width) // 2


def _enabled_labels(screen):
    labels = []
    for o in screen._built:
        if not o.disabled:
            text = str(o.prompt)
            labels.append(text[2:] if text[:2] in ("■ ", "  ") else text)
    return labels


def test_picker_rows_show_display_name_only():
    from console.models import ConnectionRecord
    conn = ConnectionRecord("openrouter", "OpenRouter", "builtin",
                            "https://openrouter.ai/api/v1", "k")
    nebius = ConnectionRecord("nebius", "Nebius Token Factory", "builtin",
                              "https://api.tokenfactory.uk-south1.nebius.com/v1", "k")
    specs = discover({}, connections=[nebius, conn], discovered={
        "nebius": {"deepseek-ai/DeepSeek-V4.1-Flash-1017": "https://api.tokenfactory.us-north1.nebius.com/v1",
                   "deepseek-ai/DeepSeek-V4-Pro-0813": "https://api.tokenfactory.uk-south1.nebius.com/v1"},
        "openrouter": {"aion-labs/aion-rp-llama-3.1-8b": "https://openrouter.ai/api/v1"}})
    screen = ModelSelectScreen(specs, "nebius/deepseek-pro")
    screen._build_options()
    labels = _enabled_labels(screen)
    # curated flash alias renders from its upstream model id, prettified
    assert "DeepSeek V4.1 Flash 1017" in labels
    assert "Aion rp llama 3.1 8b" in labels
    # no ref/duplicate-id/region noise on any row
    assert all("[" not in label and "/" not in label for label in labels)


def test_picker_duplicate_display_names_fall_back_to_ref():
    from console.models import ConnectionRecord
    nebius = ConnectionRecord("nebius", "Nebius Token Factory", "builtin",
                              "https://api.tokenfactory.uk-south1.nebius.com/v1", "k")
    orouter = ConnectionRecord("openrouter", "OpenRouter", "builtin",
                               "https://openrouter.ai/api/v1", "k")
    specs = discover({}, connections=[nebius, orouter], discovered={
        "nebius": {"deepseek-ai/DeepSeek-V4.1-Flash-1017": "https://api.tokenfactory.us-north1.nebius.com/v1"},
        "openrouter": {"x/DeepSeek-V4.1-Flash-1017": "https://openrouter.ai/api/v1"}})
    screen = ModelSelectScreen(specs, "nebius/deepseek-ai/DeepSeek-V4.1-Flash-1017")
    screen._build_options()
    labels = _enabled_labels(screen)
    assert "nebius/deepseek-ai/DeepSeek-V4.1-Flash-1017" in labels
    assert "openrouter/x/DeepSeek-V4.1-Flash-1017" in labels
    assert "DeepSeek V4.1 Flash 1017" not in labels


def test_picker_long_display_names_are_truncated():
    from console.models import ConnectionRecord
    long_id = "vendor/" + "verylongmodelname" * 5
    conn = ConnectionRecord("openrouter", "OpenRouter", "builtin",
                            "https://openrouter.ai/api/v1", "k")
    specs = discover({}, connections=[conn],
                     discovered={"openrouter": {long_id: "https://openrouter.ai/api/v1"}})
    screen = ModelSelectScreen(specs, "openrouter/" + long_id)
    screen._build_options()
    labels = _enabled_labels(screen)
    assert len(labels) == 1 and labels[0].endswith("…") and len(labels[0]) <= 56


@pytest.mark.asyncio
async def test_picker_recent_first_and_ctrl_f_toggles_highlighted():
    from console.models import ConnectionRecord
    conn = ConnectionRecord("openrouter", "OpenRouter", "builtin",
                            "https://openrouter.ai/api/v1", "k")
    specs = _specs()
    specs.update(discover({}, connections=[conn],
                          discovered={"openrouter": {"x": "https://openrouter.ai/api/v1"}}))
    toggled = []

    class A(App):
        def on_mount(self):
            self.push_screen(ModelSelectScreen(
                specs, "nebius/deepseek-pro", favorites=["openrouter/x"],
                recent=["openrouter/x"], on_toggle_favorite=toggled.append))

    app = A()
    async with app.run_test() as pilot:
        await pilot.pause()
        enabled = [o.id for o in app.screen._built if not o.disabled]
        assert enabled[0] == "openrouter/x"          # Recent group first
        assert enabled.count("openrouter/x") == 1     # deduped across groups
        await pilot.press("ctrl+f")                   # highlight starts on current model
        assert toggled == ["nebius/deepseek-pro"]


@pytest.mark.asyncio
async def test_picker_ctrl_a_from_search_focus_dismisses_connect():
    specs = _specs()

    class A(App):
        def on_mount(self):
            self.push_screen(ModelSelectScreen(specs, "nebius/deepseek-pro"), self._got)

        def _got(self, result):
            self.picked = result

    app = A()
    async with app.run_test() as pilot:
        await pilot.pause()
        app.screen.query_one("#model-search").focus()
        await pilot.press("ctrl+a")
        await pilot.pause()
        assert app.picked == "__connect__"
