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


@pytest.mark.asyncio
async def test_picker_dismisses_with_highlighted_alias():
    specs = discover(ENV)

    class A(App):
        def on_mount(self):
            self.push_screen(ModelSelectScreen(specs, "deepseek-pro"), self._got)

        def _got(self, alias):
            self.picked = alias

    app = A()
    async with app.run_test() as pilot:
        await pilot.press("enter")
        await pilot.pause()
        assert app.picked in specs
