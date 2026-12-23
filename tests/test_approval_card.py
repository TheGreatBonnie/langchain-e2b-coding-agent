"""Approval card restyle: syntax-highlighted bounded previews, decision-bar
footer layout (reason + Deny/Approve on one row, no overlap at small heights),
batch numbering/"Approve all", Enter-in-reason denies with the reason."""
import pytest
from textual.app import App
from textual.widgets import Button, Input, Static

from console.events import ApprovalRequested
from console.widgets.approval import ApprovalResult, ApprovalScreen


def _harness(req):
    class Harness(App):
        def on_mount(self):
            self.push_screen(ApprovalScreen(req), self._got)
        def _got(self, result):
            self.result = result
    return Harness()


def _static_texts(app):
    from textual.widgets import RichLog

    texts = []
    for w in app.screen.query(Static):
        val = getattr(w, "content", None)
        if val is None:
            continue
        code = getattr(val, "code", None)  # rich Syntax renderable
        texts.append(code if isinstance(code, str) else str(val))
    for w in app.screen.query(RichLog):
        texts.append("\n".join(getattr(line, "text", "") or "" for line in w.lines))
    return texts


def _panel_texts(app):
    from textual.widgets import RichLog

    return ["\n".join(getattr(line, "text", "") or "" for line in w.lines)
            for w in app.screen.query(".approval-preview") if isinstance(w, RichLog)]


def _approve_label(app):
    return str(app.screen.query_one("#approve", Button).label)


LONG_CODE = "\n".join([f"line_{i} = {i}" for i in range(30)] + ["def main():", "    pass"])


@pytest.mark.asyncio
async def test_write_preview_full_text_in_bounded_scrollable_panel():
    from textual.widgets import RichLog

    req = ApprovalRequested("i1", [{"name": "write_file", "args": {
        "file_path": "/home/user/projects/wordfreq/wordfreq.py",
        "content": LONG_CODE}}], [])
    app = _harness(req)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        panels = [w for w in app.screen.query(".approval-preview") if isinstance(w, RichLog)]
        assert len(panels) == 1
        joined = _panel_texts(app)[0]
        assert "line_0" in joined
        assert "line_29" in joined  # FULL text loaded, not a 20-line sample
        assert panels[0].virtual_size.height > panels[0].region.height  # scrollable
        assert panels[0].region.height <= 16  # bounded viewport
        texts = _static_texts(app)
        assert any("expand" in t for t in texts)
        assert any("write_file" in t and "📝" in t for t in texts)


@pytest.mark.asyncio
async def test_preview_scrolls_with_arrow_keys_and_expands_with_e():
    req = ApprovalRequested("i1", [{"name": "write_file", "args": {
        "file_path": "/home/user/projects/a.py", "content": LONG_CODE}}], [])
    app = _harness(req)
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause()
        panel = app.screen.query_one(".approval-preview")
        assert panel.scroll_y == 0
        await pilot.press("down")
        await pilot.pause()
        assert panel.scroll_y > 0
        collapsed = panel.region.height
        await pilot.press("e")
        await pilot.pause()
        assert panel.region.height > collapsed
        await pilot.press("e")
        await pilot.pause()
        assert panel.region.height == collapsed


@pytest.mark.asyncio
async def test_decision_bar_single_row_no_overlap_at_small_height():
    req = ApprovalRequested("i1", [{"name": "write_file", "args": {
        "file_path": "/home/user/projects/a.py", "content": LONG_CODE}}], [])
    app = _harness(req)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        panel = app.screen.query_one(".approval-preview")
        reason = app.screen.query_one("#reason", Input)
        approve = app.screen.query_one("#approve", Button)
        deny = app.screen.query_one("#deny", Button)
        assert panel.region.bottom <= reason.region.y
        assert approve.region.y == deny.region.y == reason.region.y
        assert deny.region.x < approve.region.x
        assert approve.region.width == deny.region.width


@pytest.mark.asyncio
async def test_batch_actions_numbered_and_approve_all_label():
    req = ApprovalRequested("i1", [
        {"name": "write_file", "args": {"file_path": "/home/user/projects/a.py", "content": "x"}},
        {"name": "write_file", "args": {"file_path": "/home/user/projects/b.py", "content": "y"}},
    ], [])
    app = _harness(req)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        texts = _static_texts(app)
        assert any("Action 1/2" in t for t in texts)
        assert any("Action 2/2" in t for t in texts)
        assert "Approve all" in _approve_label(app)


@pytest.mark.asyncio
async def test_edit_file_two_preview_panels():
    req = ApprovalRequested("i1", [{"name": "edit_file", "args": {
        "file_path": "/home/user/projects/a.py",
        "old_string": "UNIQUE_OLD_1", "new_string": "UNIQUE_NEW_2"}}], [])
    app = _harness(req)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        panels = list(app.screen.query(".approval-preview"))
        assert len(panels) == 2
        codes = _panel_texts(app)
        assert any("UNIQUE_OLD_1" in c for c in codes)
        assert any("UNIQUE_NEW_2" in c for c in codes)


@pytest.mark.asyncio
async def test_execute_preview_panel_and_risk_flag():
    req = ApprovalRequested("i1", [{"name": "execute", "args": {
        "command": "rm -rf /home/user/projects/old"}}], [])
    app = _harness(req)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        panels = list(app.screen.query(".approval-preview"))
        assert len(panels) == 1
        assert "rm -rf" in _panel_texts(app)[0]
        texts = _static_texts(app)
        assert any("recursive delete" in t for t in texts)


@pytest.mark.asyncio
async def test_enter_in_reason_input_denies_with_reason():
    req = ApprovalRequested("i1", [{"name": "execute", "args": {"command": "ls"}}], [])
    app = _harness(req)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        reason = app.screen.query_one("#reason", Input)
        reason.focus()
        reason.value = "use pytest instead"
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.result, ApprovalResult)
        assert app.result.approve is False
        assert app.result.reason == "use pytest instead"


@pytest.mark.asyncio
async def test_approval_card_always_key_returns_always_result():
    req = ApprovalRequested(
        "i1", [{"name": "execute", "args": {"command": "git status --short"}}], [])
    app = _harness(req)
    async with app.run_test() as pilot:
        await pilot.press("A")
        await pilot.pause()
        assert app.result is not None and app.result.approve and app.result.always
