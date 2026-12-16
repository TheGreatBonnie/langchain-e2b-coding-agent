import logging

import pytest
from console.diff_backend import DiffTrackingBackend
from console.events import DiffProduced


class FakeReadResult:
    def __init__(self, text): self.text = text


class FakeBackend:
    def __init__(self, files=None, fail_write=False, fail_edit=False):
        self.files = dict(files or {}); self.calls = []
        self.fail_write = fail_write; self.fail_edit = fail_edit
    async def aread(self, file_path, offset=0, limit=2000):
        lines = self.files[file_path].splitlines(keepends=True)
        return FakeReadResult("".join(lines[offset:offset + limit]))
    async def awrite(self, file_path, content):
        if self.fail_write: raise RuntimeError("write failed")
        self.files[file_path] = content; self.calls.append(("write", file_path)); return "ok"
    async def aedit(self, file_path, old_string, new_string, replace_all=False):
        if self.fail_edit: raise RuntimeError("edit failed")
        count = -1 if replace_all else 1
        self.files[file_path] = self.files[file_path].replace(old_string, new_string, count)
        self.calls.append(("edit", file_path)); return "ok"


@pytest.mark.asyncio
async def test_write_of_known_file_emits_diff_and_updates_cache():
    events = []
    be = DiffTrackingBackend(FakeBackend({"/p/a.py": "x = 1\n"}), events.append)
    await be.aread("/p/a.py")
    await be.awrite("/p/a.py", "x = 2\n")
    assert len(events) == 1 and isinstance(events[0], DiffProduced)
    assert events[0].path == "/p/a.py" and events[0].added == 1 and events[0].removed == 1
    assert "-x = 1" in events[0].unified_diff and "+x = 2" in events[0].unified_diff


@pytest.mark.asyncio
async def test_write_of_unknown_file_diffs_against_empty():
    events = []
    be = DiffTrackingBackend(FakeBackend({}), events.append)
    await be.awrite("/p/new.py", "print(1)\n")
    assert events[0].added == 1 and events[0].removed == 0


@pytest.mark.asyncio
async def test_edit_uses_cached_content():
    events = []
    be = DiffTrackingBackend(FakeBackend({"/p/a.py": "a\nb\n"}), events.append)
    await be.aread("/p/a.py")
    await be.aedit("/p/a.py", "b\n", "c\n")
    assert "+c" in events[0].unified_diff


@pytest.mark.asyncio
async def test_diff_failure_is_non_fatal():
    events = []
    be = DiffTrackingBackend(FakeBackend({}), events.append)
    # content that breaks nothing should still write; simulate bad old type
    be._cache["/p/x"] = 12345  # non-str cache to force diff() failure
    await be.awrite("/p/x", "ok\n")  # must not raise
    assert be._inner.calls == [("write", "/p/x")]


def test_proxies_unknown_attributes():
    class Inner: marker = 42
    be = DiffTrackingBackend(Inner(), lambda e: None)
    assert be.marker == 42


# --- Fix round 1: replace_all semantics ---

@pytest.mark.asyncio
async def test_edit_replace_all_false_only_first_occurrence():
    events = []
    inner = FakeBackend({"/p/a.py": "x\nx\nx\n"})
    be = DiffTrackingBackend(inner, events.append)
    await be.aread("/p/a.py")
    await be.aedit("/p/a.py", "x\n", "y\n", replace_all=False)
    assert len(events) == 1
    assert events[0].added == 1 and events[0].removed == 1
    assert be._cache["/p/a.py"] == "y\nx\nx\n"
    assert inner.files["/p/a.py"] == "y\nx\nx\n"
    # Follow-up edit proves cache was not poisoned to all-replaced content.
    await be.aedit("/p/a.py", "x\n", "z\n", replace_all=False)
    assert events[1].added == 1 and events[1].removed == 1
    assert be._cache["/p/a.py"] == "y\nz\nx\n"
    assert inner.files["/p/a.py"] == "y\nz\nx\n"


@pytest.mark.asyncio
async def test_edit_replace_all_true_all_occurrences():
    events = []
    inner = FakeBackend({"/p/a.py": "x\nx\nx\n"})
    be = DiffTrackingBackend(inner, events.append)
    await be.aread("/p/a.py")
    await be.aedit("/p/a.py", "x\n", "y\n", replace_all=True)
    assert len(events) == 1
    assert events[0].added == 3 and events[0].removed == 3
    assert be._cache["/p/a.py"] == "y\ny\ny\n"
    assert inner.files["/p/a.py"] == "y\ny\ny\n"
    # Follow-up edit proves cache holds the all-replaced content.
    await be.aedit("/p/a.py", "y\n", "z\n", replace_all=False)
    assert events[1].added == 1 and events[1].removed == 1
    assert be._cache["/p/a.py"] == "z\ny\ny\n"
    assert inner.files["/p/a.py"] == "z\ny\ny\n"


# --- Fix round 1: emit/cache only after inner succeeds ---

@pytest.mark.asyncio
async def test_failed_write_emits_nothing_and_preserves_cache():
    events = []
    inner = FakeBackend({"/p/a.py": "x = 1\n"})
    be = DiffTrackingBackend(inner, events.append)
    await be.aread("/p/a.py")
    inner.fail_write = True
    with pytest.raises(RuntimeError):
        await be.awrite("/p/a.py", "x = 99\n")
    assert events == []
    assert be._cache["/p/a.py"] == "x = 1\n"
    # Subsequent successful write diffs against the pre-failure content.
    inner.fail_write = False
    await be.awrite("/p/a.py", "x = 2\n")
    assert len(events) == 1
    assert "-x = 1" in events[0].unified_diff and "+x = 2" in events[0].unified_diff
    assert "99" not in events[0].unified_diff


@pytest.mark.asyncio
async def test_failed_edit_emits_nothing_and_preserves_cache():
    events = []
    inner = FakeBackend({"/p/a.py": "a\nb\n"})
    be = DiffTrackingBackend(inner, events.append)
    await be.aread("/p/a.py")
    inner.fail_edit = True
    with pytest.raises(RuntimeError):
        await be.aedit("/p/a.py", "b\n", "99\n")
    assert events == []
    assert be._cache["/p/a.py"] == "a\nb\n"
    assert inner.files["/p/a.py"] == "a\nb\n"
    # Subsequent successful edit diffs against the pre-failure content.
    inner.fail_edit = False
    await be.aedit("/p/a.py", "b\n", "c\n")
    assert len(events) == 1
    assert "-b" in events[0].unified_diff and "+c" in events[0].unified_diff
    assert "99" not in events[0].unified_diff


# --- Fix round 1: partial reads invalidate cache ---

@pytest.mark.asyncio
async def test_partial_read_with_offset_invalidates_cache():
    events = []
    be = DiffTrackingBackend(FakeBackend({"/p/a.py": "l1\nl2\nl3\nl4\n"}), events.append)
    await be.aread("/p/a.py")  # full read caches the whole file
    assert be._cache["/p/a.py"] == "l1\nl2\nl3\nl4\n"
    result = await be.aread("/p/a.py", offset=2, limit=2)
    assert result.text == "l3\nl4\n"
    assert "/p/a.py" not in be._cache
    # Later write diffs against empty, not against the "l3\nl4\n" slice.
    await be.awrite("/p/a.py", "new\n")
    assert events[0].added == 1 and events[0].removed == 0
    assert "-l3" not in events[0].unified_diff and "-l4" not in events[0].unified_diff


@pytest.mark.asyncio
async def test_partial_read_at_limit_invalidates_cache():
    events = []
    be = DiffTrackingBackend(FakeBackend({"/p/a.py": "l1\nl2\nl3\n"}), events.append)
    await be.aread("/p/a.py")  # full read caches the whole file
    result = await be.aread("/p/a.py", offset=0, limit=2)
    assert result.text == "l1\nl2\n"
    # Returned line count == limit => possibly truncated => do not cache.
    assert "/p/a.py" not in be._cache
    await be.awrite("/p/a.py", "new\n")
    assert events[0].added == 1 and events[0].removed == 0
    assert "-l1" not in events[0].unified_diff


# --- Fix round 1: minor fixes ---

@pytest.mark.asyncio
async def test_diff_failure_is_logged(caplog):
    events = []
    be = DiffTrackingBackend(FakeBackend({}), events.append)
    be._cache["/p/x"] = 12345  # non-str cache to force diff() failure
    with caplog.at_level(logging.ERROR, logger="console.diff_backend"):
        await be.awrite("/p/x", "ok\n")  # must not raise
    assert "failed to compute diff" in caplog.text
    assert be._inner.calls == [("write", "/p/x")]


def test_getattr_inner_missing_raises_attribute_error():
    be = object.__new__(DiffTrackingBackend)  # __init__ never ran; _inner missing
    with pytest.raises(AttributeError):
        be._inner
    with pytest.raises(AttributeError):
        be.marker


@pytest.mark.asyncio
async def test_noop_write_emits_nothing():
    events = []
    inner = FakeBackend({"/p/a.py": "x = 1\n"})
    be = DiffTrackingBackend(inner, events.append)
    await be.aread("/p/a.py")
    await be.awrite("/p/a.py", "x = 1\n")  # identical content
    assert events == []
    assert inner.calls == [("write", "/p/a.py")]  # still delegated
    # Follow-up real change still diffs against the cached content.
    await be.awrite("/p/a.py", "x = 2\n")
    assert len(events) == 1 and "-x = 1" in events[0].unified_diff


@pytest.mark.asyncio
async def test_noop_edit_emits_nothing():
    events = []
    inner = FakeBackend({"/p/a.py": "a\nb\n"})
    be = DiffTrackingBackend(inner, events.append)
    await be.aread("/p/a.py")
    await be.aedit("/p/a.py", "missing\n", "c\n")  # old_string not present
    assert events == []
    assert inner.calls == [("edit", "/p/a.py")]  # still delegated
    assert be._cache["/p/a.py"] == "a\nb\n"


@pytest.mark.asyncio
async def test_content_lines_starting_plusplus_and_minusminus_count():
    events = []
    be = DiffTrackingBackend(FakeBackend({"/p/a.py": "--gone\nkeep\n"}), events.append)
    await be.aread("/p/a.py")
    await be.awrite("/p/a.py", "keep\n++added\n")
    # Removed content "--gone" renders as "---gone" and added "++added" as
    # "+++added"; neither is a header line, so both must be counted.
    assert events[0].added == 1 and events[0].removed == 1
    assert "---gone" in events[0].unified_diff and "+++added" in events[0].unified_diff


# --- execute tool registration through the diff proxy ---

def _raw_e2b_backend():
    from types import SimpleNamespace

    from langchain_e2b import E2BSandbox as E2BBackend

    return E2BBackend(sandbox=SimpleNamespace(sandbox_id="probe"),
                      workdir="/home/user/projects")


def test_wrapped_backend_passes_sandbox_protocol_check():
    """FilesystemMiddleware filters the execute tool out of every model
    request unless supports_execution(backend) — an isinstance check against
    SandboxBackendProtocol. The diff proxy must not break that check
    (regression: live agent had no shell tool at all)."""
    from deepagents.backends.protocol import SandboxBackendProtocol
    from deepagents.middleware.filesystem import supports_execution

    wrapped = DiffTrackingBackend(_raw_e2b_backend(), lambda e: None)
    assert isinstance(wrapped, SandboxBackendProtocol)
    assert supports_execution(wrapped) is True


def test_graph_with_wrapped_backend_registers_execute_tool():
    from deepagents import create_deep_agent
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    wrapped = DiffTrackingBackend(_raw_e2b_backend(), lambda e: None)
    graph = create_deep_agent(
        model=FakeListChatModel(responses=["ok"]), backend=wrapped, subagents=[])
    assert "execute" in graph.nodes["tools"].bound.tools_by_name


def test_graph_builds_with_interrupt_gated_subagent_through_wrapped_backend():
    """Regression: permission rules + execution backend → NotImplementedError
    upstream, so subagent boundaries use interrupt_on gating instead; the
    wrapped backend must still pass supports_execution (execute visible)."""
    from deepagents import create_deep_agent
    from deepagents.middleware.filesystem import supports_execution
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    wrapped = DiffTrackingBackend(_raw_e2b_backend(), lambda e: None)
    assert supports_execution(wrapped) is True
    spec = {
        "name": "planner", "description": "plan", "system_prompt": "plan",
        "tools": [],
        "interrupt_on": {"execute": True, "write_file": True, "edit_file": True},
    }
    graph = create_deep_agent(
        model=FakeListChatModel(responses=["ok"]), backend=wrapped, subagents=[spec])
    assert "execute" in graph.nodes["tools"].bound.tools_by_name
