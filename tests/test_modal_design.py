"""OpenCode-style modal redesign: borderless flat panels on a dimmed
backdrop, palette positioning for pickers, integrated search header with
esc hint, two-tone grouped option rows, slate highlight, footer hint band."""
import pytest
from textual.app import App
from textual.widgets import Input, OptionList, Static

from console.events import ApprovalRequested
from console.models import ModelSpec
from console.widgets.approval import ApprovalScreen
from console.widgets.model_select import ModelSelectScreen
from console.widgets.project_select import ProjectSelectScreen

SPECS = {
    "deepseek-pro": ModelSpec("deepseek-pro", "deepseek-ai/DeepSeek-V4-Pro",
                              "https://api.tokenfactory.uk-south1.nebius.com/v1"),
    "glm-flash": ModelSpec("glm-flash", "GLM-5.3-Flash",
                           "https://api.tokenfactory.eu-south1.nebius.com/v1"),
}


def _harness(screen):
    class Harness(App):
        def on_mount(self):
            self.push_screen(screen, lambda r: setattr(self, "result", r))
    return Harness()


def _static_texts(app):
    out = []
    for w in app.screen.query(Static):
        val = getattr(w, "content", None)
        if val is not None:
            code = getattr(val, "code", None)
            out.append(code if isinstance(code, str) else str(val))
    return out


def _enabled_ids(app):
    ol = app.screen.query_one(OptionList)
    return [o.id for o in ol.options if not o.disabled]


@pytest.mark.asyncio
async def test_modals_borderless_flat_shell():
    app = _harness(ModelSelectScreen(SPECS, "deepseek-pro"))
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        container = app.screen.query_one("#model-select")
        assert str(container.styles.border) == "Edges()"  # borderless panel

    req = ApprovalRequested("i1", [{"name": "execute", "args": {"command": "ls"}}], [])
    app2 = _harness(ApprovalScreen(req))
    async with app2.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        container2 = app2.screen.query_one("#approval")
        assert str(container2.styles.border) == "Edges()"
        assert app2.screen.query_one(".modal-footer") is not None


@pytest.mark.asyncio
async def test_model_picker_search_header_esc_and_footer():
    app = _harness(ModelSelectScreen(SPECS, "deepseek-pro"))
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        search = app.screen.query_one("#model-search", Input)
        assert search.placeholder == "Search models"
        texts = _static_texts(app)
        assert "esc" in texts
        footer = app.screen.query_one(".modal-footer")
        footer_text = " ".join(
            str(getattr(w, "content", "") or "") for w in footer.query(Static))
        assert "enter" in footer_text


@pytest.mark.asyncio
async def test_model_picker_two_tone_rows_marker_and_sections():
    app = _harness(ModelSelectScreen(SPECS, "deepseek-pro"))
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        ol = app.screen.query_one(OptionList)
        by_id = {o.id: o for o in ol.options}
        current = by_id["deepseek-pro"].prompt
        current_plain = getattr(current, "plain", str(current))
        assert current_plain.startswith("■")
        styles = {span.style for span in getattr(current, "spans", [])}
        # clean single-label rows: bold current name, no dim secondary columns
        assert "bold white" in styles and "dim" not in styles
        other_plain = getattr(by_id["glm-flash"].prompt, "plain", "")
        assert not other_plain.startswith("■")
        assert any(o.disabled for o in ol.options)  # section headers present


@pytest.mark.asyncio
async def test_model_search_filters_options():
    app = _harness(ModelSelectScreen(SPECS, "deepseek-pro"))
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        app.screen.query_one("#model-search", Input).focus()
        await pilot.press("g", "l", "m")
        await pilot.pause()
        assert _enabled_ids(app) == ["glm-flash"]


@pytest.mark.asyncio
async def test_project_picker_search_filters_options():
    app = _harness(ProjectSelectScreen(["calc", "weather-cli"], "calc"))
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        app.screen.query_one("#project-search", Input).focus()
        await pilot.press("w", "e", "a", "t", "h")
        await pilot.pause()
        assert _enabled_ids(app) == ["weather-cli"]
