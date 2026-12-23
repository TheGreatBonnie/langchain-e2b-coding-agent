"""Slash-command autosuggest: registry-driven suggestions in both the main
prompt and the home TextArea, with keyboard completion."""
import pytest

from console.app import OperatorConsole
from console.commands import COMMANDS, command_suggestions
from console.events import AgentFinished, AgentStarted
from console.runner import ScriptedRunner
from test_chat_streaming import ENV


def _factory_factory(builds):
    def factory(req):
        builds.append(req)
        task = req.task if hasattr(req, "task") else req
        return ScriptedRunner([AgentStarted("s", task, "m"), AgentFinished("done")])
    return factory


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


def test_registry_covers_user_commands_with_descriptions():
    names = {c.name for c in COMMANDS}
    assert {"help", "models", "project", "sessions", "new",
            "cancel", "provider", "diff", "quit"} <= names
    assert all(c.description.strip() for c in COMMANDS)


def test_suggestions_root_and_prefix():
    root = command_suggestions("/")
    assert {s.label for s in root} == {f"/{c.name}" for c in COMMANDS}
    mo = command_suggestions("/mo")
    assert [s.label for s in mo] == ["/models", "/demo"]  # prefix match first, substring follows
    assert command_suggestions("hello") == []


def test_suggestions_model_and_project_args():
    aliases = ["deepseek-pro", "deepseek-flash", "glm-flash"]
    descs = {a: f"model-{a}" for a in aliases}
    got = command_suggestions("/models dee", aliases, model_descriptions=descs)
    assert [g.insert for g in got] == ["/models deepseek-flash", "/models deepseek-pro"]
    assert got[1].description == "model-deepseek-pro"
    got = command_suggestions("/project wea", [], project_names=["calc", "weather-cli"])
    assert [g.label for g in got] == ["weather-cli"]


@pytest.mark.asyncio
async def test_main_prompt_suggestions_complete_without_submitting():
    builds = []
    app = OperatorConsole(_factory_factory(builds), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        inp = app.query_one("#input")
        inp.focus()
        await pilot.press("/")
        await pilot.pause()
        suggest = app.query_one("#command-suggest")
        assert suggest.is_visible
        await pilot.press("s", "e", "s")
        await pilot.pause()
        await pilot.press("tab")
        await pilot.pause()
        assert inp.value == "/sessions"
        assert builds == []  # completion only, not submission


@pytest.mark.asyncio
async def test_main_prompt_arg_completion_for_model():
    builds = []
    env = {**ENV,
           "NEBIUS_DEEPSEEK_FLASH_MODEL": "deepseek-ai/DeepSeek-V4.1-Flash",
           "NEBIUS_DEEPSEEK_FLASH_BASE_URL": "https://api.tokenfactory.us-north1.nebius.com/v1"}
    app = OperatorConsole(_factory_factory(builds), env=env, session_store=SEEDED_STORE)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        inp = app.query_one("#input")
        inp.focus()
        for key in ("/", "m", "o", "d", "e", "l", "s"):
            await pilot.press(key)
        await pilot.press("tab")  # completes /models + space
        await pilot.pause()
        assert inp.value == "/models "
        for key in ("d", "e", "e"):
            await pilot.press(key)
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        # Enter executes the completed arg command (applies the alias),
        # it does not merely fill the input.
        assert app.current_alias == "nebius/deepseek-flash"
        assert inp.value == ""
        assert builds == []


@pytest.mark.asyncio
async def test_home_prompt_suggestions_complete():
    from textual.widgets import TextArea

    builds = []
    app = OperatorConsole(_factory_factory(builds), env=ENV, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        await pilot.press("/")
        await pilot.press("s", "e")
        await pilot.pause()
        area = app.screen.query_one("#home-input", TextArea)
        await pilot.press("tab")
        await pilot.pause()
        assert area.text == "/sessions"
        assert builds == []


@pytest.mark.asyncio
async def test_main_enter_on_command_opens_its_picker():
    from console.widgets.model_select import ModelSelectScreen

    builds = []
    app = OperatorConsole(_factory_factory(builds), env=ENV, session_store=SEEDED_STORE)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        inp = app.query_one("#input")
        inp.focus()
        for key in ("/", "m", "o"):
            await pilot.press(key)
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        assert isinstance(app.screen, ModelSelectScreen)
        assert builds == []


@pytest.mark.asyncio
async def test_home_enter_on_command_opens_its_picker():
    from console.widgets.model_select import ModelSelectScreen

    builds = []
    app = OperatorConsole(_factory_factory(builds), env=ENV, session_store=SEEDED_STORE, start_home=True)
    async with app.run_test(size=(110, 35)) as pilot:
        await pilot.pause()
        for key in ("/", "m", "o"):
            await pilot.press(key)
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        await pilot.pause()
        assert isinstance(app.screen, ModelSelectScreen)
        assert builds == []
