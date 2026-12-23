from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import ToolMessage

from console.middleware import PermissionMiddleware
from console.permissions import PermissionRule, PermissionRules


def _mw(*rules):
    return PermissionMiddleware(PermissionRules(list(rules)), Path("/work/proj"))


def _req(name, args, tid="call-1"):
    return SimpleNamespace(tool_call={"name": name, "args": args, "id": tid})


async def _handler(request):
    return ToolMessage(content="ran", tool_call_id="call-1", name=request.tool_call["name"])


@pytest.mark.asyncio
async def test_deny_short_circuits_without_handler():
    mw = _mw(PermissionRule("shell", "git push *", "deny"))
    called = []

    async def handler(request):
        called.append(request)
        return ToolMessage(content="ran", tool_call_id="call-1", name="execute")

    out = await mw.awrap_tool_call(
        _req("execute", {"command": "git push origin main"}), handler)
    assert called == []
    assert "denied by rule" in out.content and "git push" in out.content


@pytest.mark.asyncio
async def test_allow_and_ask_pass_through_to_handler():
    mw = _mw(PermissionRule("shell", "git status *", "allow"),
             PermissionRule("*", "*", "ask"))
    out = await mw.awrap_tool_call(
        _req("execute", {"command": "git status --short"}), _handler)
    assert out.content == "ran"
    out = await mw.awrap_tool_call(_req("execute", {"command": "make coffee"}), _handler)
    assert out.content == "ran"  # ask is handled by the HITL interrupt layer, not here


@pytest.mark.asyncio
async def test_external_directory_deny_blocks_read(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    outside = tmp_path / "secret.txt"
    mw = PermissionMiddleware(
        PermissionRules([PermissionRule("read", "*", "allow"),
                        PermissionRule("external_directory", f"{tmp_path}/*", "deny")]),
        root)
    out = await mw.awrap_tool_call(_req("read_file", {"file_path": str(outside)}), _handler)
    assert "denied by rule" in out.content and "external_directory" in out.content
