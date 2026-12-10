import pytest
from console.diff_backend import DiffTrackingBackend
from console.events import DiffProduced


class FakeReadResult:
    def __init__(self, text): self.text = text


class FakeBackend:
    def __init__(self, files=None): self.files = dict(files or {}); self.calls = []
    async def aread(self, file_path, offset=0, limit=2000):
        return FakeReadResult(self.files[file_path])
    async def awrite(self, file_path, content):
        self.files[file_path] = content; self.calls.append(("write", file_path)); return "ok"
    async def aedit(self, file_path, old_string, new_string, replace_all=False):
        self.files[file_path] = self.files[file_path].replace(old_string, new_string)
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
