from pathlib import Path
from types import SimpleNamespace

import pytest

from console.events import ApprovalRequested
from console.permissions import PermissionRule, PermissionRules
from console.runner import ApprovalDecision, RealRunner


class FakeBackend:
    async def aread(self, p): return ""
    async def awrite(self, p, c): return SimpleNamespace(error=None)
    async def aedit(self, p, o, n, replace_all=False): return SimpleNamespace(error=None)
    async def aexecute(self, c, timeout=None): return SimpleNamespace(error=None, output="", exit_code=0)
    async def aglob(self, p, path=None): return []
    async def agrep(self, p, path=None): return []
    async def als(self, p): return []


def _runner(rules):
    return RealRunner(SimpleNamespace(model_name="m"), None, FakeBackend(),
                      build_graph=False, permissions=rules, root=Path("/work"))


def _req(actions):
    return ApprovalRequested(interrupt_id="i1", actions=actions, review_configs=[])


@pytest.mark.asyncio
async def test_allow_rule_auto_resumes_without_approval_event():
    r = _runner(PermissionRules([PermissionRule("shell", "git status *", "allow")]))
    events = [e async for e in r._emit_all([
        _req([{"name": "execute", "args": {"command": "git status --short"}}])])]
    assert events == []                       # nothing shown to the user
    assert r._auto_resume == [{"type": "approve"}]


@pytest.mark.asyncio
async def test_deny_rule_auto_rejects_with_reason():
    r = _runner(PermissionRules([PermissionRule("shell", "git push *", "deny")]))
    events = [e async for e in r._emit_all([
        _req([{"name": "execute", "args": {"command": "git push origin main"}}])])]
    assert events == []
    assert r._auto_resume[0]["type"] == "reject"
    assert "git push" in r._auto_resume[0]["message"]


@pytest.mark.asyncio
async def test_mixed_batch_asks_only_for_undetermined_and_merges_on_resume():
    r = _runner(PermissionRules([PermissionRule("shell", "git status *", "allow")]))
    out = [e async for e in r._emit_all([_req([
        {"name": "execute", "args": {"command": "git status"}},
        {"name": "execute", "args": {"command": "make coffee"}},
    ])])]
    assert len(out) == 1 and isinstance(out[0], ApprovalRequested)
    assert out[0].actions == [{"name": "execute", "args": {"command": "make coffee"}}]
    assert r._pending_count == 2
    seen = {}

    async def fake_pump(command):
        seen["command"] = command
        if False:
            yield

    r._pump = fake_pump
    [e async for e in r.resume(ApprovalDecision(approve=True))]
    assert seen["command"].resume["decisions"] == [
        {"type": "approve"}, {"type": "approve"}]  # auto + user, original order
