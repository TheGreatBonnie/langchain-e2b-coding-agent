# tests/test_home_switch.py
"""Home-as-root via switch_screen: start_home gates the home screen."""
import pytest

from console.app import ConsoleScreen, OperatorConsole
from console.events import AgentFinished, AgentStarted, AgentStatus
from console.runner import ScriptedRunner
from console.widgets.home import HomeScreen

ENV = {
    "E2B_API_KEY": "e", "NEBIUS_API_KEY": "k",
    "NEBIUS_MODEL": "m", "NEBIUS_BASE_URL": "https://x/v1",
}


def _factory(task):
    return ScriptedRunner([
        AgentStarted("s", task, "m"),
        AgentFinished("done"),
    ])


def _live_nebius_store():
    import tempfile
    from pathlib import Path
    from console.models import ConnectionRecord
    from console.session_store import SessionStore
    store = SessionStore(Path(tempfile.mkdtemp()) / "sessions.db")
    store.save_connection(ConnectionRecord(
        "nebius", "Nebius Token Factory", "builtin",
        "https://api.tokenfactory.uk-south1.nebius.com/v1", "k"))
    store.replace_discovered("nebius", {
        "deepseek-pro": "https://api.tokenfactory.uk-south1.nebius.com/v1",
        "deepseek-flash": "https://api.tokenfactory.us-north1.nebius.com/v1",
    })
    return store


SEEDED_STORE = _live_nebius_store()


@pytest.mark.asyncio
async def test_start_home_shows_home_first():
    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, HomeScreen)
        assert app.screen.query_one("#home-input") is not None
        assert len(app.query("#input")) == 0  # main screen not mounted yet


@pytest.mark.asyncio
async def test_home_quit_exits_instead_of_submitting_task():
    builds = []

    def factory(task):
        builds.append(task)
        from console.runner import ScriptedRunner
        return ScriptedRunner([])

    app = OperatorConsole(factory, env=ENV, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input").text = "/quit"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert app._exit is True     # exit requested…
        assert builds == []          # …and "/quit" was not submitted as a task
        assert isinstance(app.screen, HomeScreen)  # no detour through the main screen


@pytest.mark.asyncio
async def test_home_submit_switches_to_main_and_runs():
    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input").text = "run ls"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        await pilot.pause()
        assert isinstance(app.screen, ConsoleScreen)
        assert app.controller.status == AgentStatus.FINISHED


@pytest.mark.asyncio
async def test_home_escape_lands_on_main_idle():
    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        assert isinstance(app.screen, ConsoleScreen)
        assert app.controller.status == AgentStatus.IDLE
        assert app.query_one("#input") is not None


@pytest.mark.asyncio
async def test_initial_task_skips_home():
    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE, start_home=True, initial_task="hello")
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert not isinstance(app.screen, HomeScreen)
        assert app.query_one("#input").value == "hello"


@pytest.mark.asyncio
async def test_default_no_home_legacy_main_screen():
    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(120, 40)) as pilot:
        assert not isinstance(app.screen, HomeScreen)
        assert app.query_one("#input") is not None


ENV_TWO_MODELS = {
    "E2B_API_KEY": "e", "NEBIUS_API_KEY": "k",
    "NEBIUS_MODEL": "deepseek-ai/DeepSeek-V4-Pro-0813",
    "NEBIUS_BASE_URL": "https://api.tokenfactory.uk-south1.nebius.com/v1",
    "NEBIUS_DEEPSEEK_FLASH_MODEL": "deepseek-ai/DeepSeek-V4.1-Flash-1017",
    "NEBIUS_DEEPSEEK_FLASH_BASE_URL": "https://api.tokenfactory.us-north1.nebius.com/v1/",
}


def _static_text(widget) -> str:
    return str(getattr(widget, "_Static__content", "") or "")


@pytest.mark.asyncio
async def test_home_model_picker_stays_on_home():
    from textual.widgets import Static
    from console.widgets.model_select import ModelSelectScreen

    app = OperatorConsole(_factory, env=ENV_TWO_MODELS, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, HomeScreen)
        app.screen.query_one("#home-input").text = "/models"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert isinstance(app.screen, ModelSelectScreen)
        # current=deepseek-pro is highlighted (sorted index 1); up -> deepseek-flash
        await pilot.press("up")
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, HomeScreen)
        assert app.current_alias == "nebius/deepseek-flash"
        assert "deepseek-flash" in _static_text(app.screen.query_one("#home-model", Static))


@pytest.mark.asyncio
async def test_home_model_direct_arg_stays_on_home():
    app = OperatorConsole(_factory, env=ENV_TWO_MODELS, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input").text = "/models deepseek-flash"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert isinstance(app.screen, HomeScreen)
        assert app.current_alias == "nebius/deepseek-flash"


@pytest.mark.asyncio
async def test_home_models_unknown_ref_stays_on_home():
    app = OperatorConsole(_factory, env=ENV_TWO_MODELS, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input").text = "/models nope"
        await pilot.press("ctrl+enter")
        await pilot.pause()
        assert isinstance(app.screen, HomeScreen)
        assert app.current_alias == "nebius/deepseek-pro"


@pytest.mark.asyncio
async def test_home_layout_wordmark_above_input_model_below():
    """OpenCode-style home: wordmark only above the input; model line below."""
    from textual.widgets import Static

    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        logo = app.screen.query_one(".logo", Static)
        inp = app.screen.query_one("#home-input")
        model = app.screen.query_one("#home-model")
        assert logo.region.y + logo.region.height <= inp.region.y
        assert model.region.y >= inp.region.y + inp.region.height


@pytest.mark.asyncio
async def test_home_model_inside_prompt_box():
    """Model line renders inside the prompt container (OpenCode-style box)."""
    from textual.widgets import Static

    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        box = app.screen.query_one("#home-prompt")
        inp = app.screen.query_one("#home-input")
        model = app.screen.query_one("#home-model", Static)
        for region in (inp.region, model.region):
            assert box.region.x <= region.x
            assert box.region.y <= region.y
            assert region.x + region.width <= box.region.x + box.region.width
            assert region.y + region.height <= box.region.y + box.region.height


@pytest.mark.asyncio
async def test_home_prompt_box_does_not_stretch_to_terminal_height():
    """#home-prompt height:auto — box hugs content even on tall terminals."""
    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(120, 80)) as pilot:
        await pilot.pause()
        box = app.screen.query_one("#home-prompt")
        assert box.region.height <= 8


def test_wordmark_g_is_capital_style():
    """G must read as capital G (open right side + mid bar), no descender hook."""
    from console.widgets.home import FONT

    g = FONT["g"]
    assert g[2] == "█   "       # open middle-right (no right stem)
    assert g[3] == "█ ██"       # mid bar joining right stem
    assert g[4] == " ██ "       # bottom curve, open at bottom-right
    assert all(len(row) == 4 for row in g)


def _logo_plain_text(app) -> str:
    from textual.widgets import Static
    widget = app.screen.query_one(".logo", Static)
    return str(getattr(widget, "_Static__content", "") or "")


def test_wordmark_text_is_pixel_block_two_tone():
    from console.widgets.home import wordmark_text

    text = wordmark_text()
    plain = str(text)
    lines = plain.split("\n")
    assert len(lines) == 5
    assert len({len(line) for line in lines}) == 1  # uniform width -> centers as one block
    assert "█" in plain
    styles = {span.style for span in text.spans}
    assert "#9e9e9e" in styles and "white" in styles


@pytest.mark.asyncio
async def test_home_wordmark_falls_back_to_plain_on_narrow_terminal():
    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(50, 40)) as pilot:
        await pilot.pause()
        assert _logo_plain_text(app).strip() == "coding-agent"


@pytest.mark.asyncio
async def test_home_has_no_lists_under_prompt():
    """Checks/examples lists removed from home; model line + hints remain."""
    from textual.widgets import Static

    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        texts = [
            _static_text(w)
            for w in app.screen.query(Static)
        ]
        joined = "\n".join(texts)
        assert "•" not in joined  # no example bullets
        assert "✓" not in joined and "✗" not in joined  # no preflight check list
        assert "E2B_API_KEY" not in joined
        assert "model:" in joined  # model line under input retained
        assert "sandbox:" not in joined  # sandbox status text removed
        assert "enter run" in joined  # hints line retained


@pytest.mark.asyncio
async def test_default_cli_task_does_not_skip_home():
    """Regression: `python -m console` with no task must show home, even
    though __main__ prefills the default explore task as initial_task."""
    app = OperatorConsole(
        _factory, env=ENV, session_store=SEEDED_STORE, start_home=True,
        initial_task="Explore the current codebase and suggest improvements",
        initial_task_explicit=False)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, HomeScreen)


def test_main_marks_initial_task_explicit_only_when_supplied(monkeypatch):
    import sys
    import console.__main__ as entry

    captured = {}

    class FakeConsole:
        def __init__(self, factory, **kwargs):
            captured.update(kwargs)

        def run(self):
            pass

    monkeypatch.setattr(entry, "OperatorConsole", FakeConsole)

    monkeypatch.setattr(sys, "argv", ["console", "--demo"])
    entry.main()
    assert captured["initial_task_explicit"] is False

    monkeypatch.setattr(sys, "argv", ["console", "--demo", "explicit task"])
    entry.main()
    assert captured["initial_task_explicit"] is True
    assert captured["initial_task"] == "explicit task"


@pytest.mark.asyncio
async def test_home_plain_enter_submits():
    """Enter submits from the home TextArea (priority binding, OpenCode-style);
    Ctrl+Enter remains an alias."""
    from textual.widgets import TextArea

    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        app.screen.query_one("#home-input", TextArea).text = "run ls"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        assert not isinstance(app.screen, HomeScreen)
        assert app.controller.status == AgentStatus.FINISHED


@pytest.mark.asyncio
async def test_home_long_prompt_wraps_and_ctrl_enter_submits_full_text():
    """Home prompt is a wrapping TextArea: long text folds to multiple rows
    and Ctrl+Enter submits the complete text (tail visible in chat echo)."""
    from textual.widgets import TextArea

    app = OperatorConsole(_factory, env=ENV, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        area = app.screen.query_one("#home-input", TextArea)
        area.text = " ".join(f"w{i}" for i in range(60))
        await pilot.pause()
        assert area.region.height >= 3
        await pilot.press("ctrl+enter")
        await pilot.pause()
        await pilot.pause()
        assert not isinstance(app.screen, HomeScreen)
        assert app.controller.status == AgentStatus.FINISHED
        from test_chat_streaming import history_text
        assert "w59" in history_text(app)
