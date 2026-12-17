import subprocess
import sys
from pathlib import Path

import console.__main__ as entry


def test_remote_constants_inlined():
    assert entry.REMOTE_CONFIG == "/home/user"
    assert entry.REMOTE_HOME == "/home/user/projects"


def test_sandbox_lease_creates_once_and_kills_once():
    calls = {"create": 0, "kill": 0}

    class FakeSandbox:
        sandbox_id = "sb-fake"

        def kill(self):
            calls["kill"] += 1

    class FakeBackend:
        pass

    def creator():
        calls["create"] += 1
        return FakeSandbox(), FakeBackend()

    lease = entry._SandboxLease(creator=creator)
    first_sandbox, first_backend = lease.get_or_create()
    second_sandbox, second_backend = lease.get_or_create()
    assert first_sandbox is second_sandbox
    assert first_backend is second_backend
    assert calls["create"] == 1
    lease.close()
    assert calls["kill"] == 1
    lease.close()
    assert calls["kill"] == 1


def test_headless_helpers_degrade_when_importer_fails(tmp_path, caplog):
    def bad_importer(name):
        raise ImportError(f"broken {name}")

    tools, subagents = entry._headless_tools_and_subagents(tmp_path, _importer=bad_importer)
    assert tools == [] and subagents == []
    assert any("coding_agent" in r.message or "warning" in r.levelname.lower()
               for r in caplog.records) or caplog.records


def test_headless_helpers_degrade_when_attribute_access_raises(tmp_path):
    class BrokenModule:
        @property
        def web_search(self):
            raise RuntimeError("validate boom")

    tools, subagents = entry._headless_tools_and_subagents(
        tmp_path, _importer=lambda name: BrokenModule())
    assert tools == [] and subagents == []


def test_headless_helpers_return_tools_and_subagents(tmp_path):
    seen = {}
    sentinel_tool = object()

    class FakeModule:
        web_search = sentinel_tool

        def load_subagents(self, path):
            seen["path"] = path
            return ["sub1"]

    tools, subagents = entry._headless_tools_and_subagents(
        tmp_path, _importer=lambda name: FakeModule())
    assert tools == [sentinel_tool]
    assert subagents == ["sub1"]
    assert seen["path"] == tmp_path / "subagents.yaml"


def test_importing_main_does_not_load_heavy_modules():
    code = (
        "import sys; import console.__main__; "
        "bad=[m for m in ('e2b','langchain_e2b','coding_agent','langchain_openai') if m in sys.modules]; "
        "print(bad); assert not bad, bad"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(Path(__file__).resolve().parent.parent),
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_main_pauses_lease_on_exit(monkeypatch):
    closed = {"n": 0}

    class FakeLease:
        def __init__(self, creator=None):
            pass

        def get_or_create(self):
            raise AssertionError("demo should not create sandbox")

        def pause_and_close(self):
            closed["n"] += 1

    class FakeConsole:
        def __init__(self, factory, **kwargs):
            self.kwargs = kwargs

        def run(self):
            pass

    monkeypatch.setattr(entry, "_SandboxLease", FakeLease)
    monkeypatch.setattr(entry, "OperatorConsole", FakeConsole)
    monkeypatch.setattr(sys, "argv", ["console", "--demo", "hello", "world"])
    entry.main()
    assert closed["n"] == 1


def test_main_passes_initial_task(monkeypatch):
    captured = {}

    class FakeConsole:
        def __init__(self, factory, **kwargs):
            captured.update(kwargs)

        def run(self):
            pass

    monkeypatch.setattr(entry, "OperatorConsole", FakeConsole)
    monkeypatch.setattr(sys, "argv", ["console", "--demo", "hello", "world"])
    entry.main()
    assert captured.get("initial_task") == "hello world"
