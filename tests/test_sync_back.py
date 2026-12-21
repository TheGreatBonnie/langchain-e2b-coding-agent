"""Selective sync-back: sandbox project files land in host projects/ after a
run (new + modified only, host deletions never applied, caches skipped),
and the app runs it off-loop on finish/error with progress surfacing."""
from types import SimpleNamespace

import pytest

from test_chat_streaming import ENV, history_text


def sync_back_projects(*args, **kwargs):  # lazy: RED until implemented
    from console.sandbox import sync_back_projects as impl
    return impl(*args, **kwargs)

SKIP = {"__pycache__", ".pytest_cache", ".venv", ".git", "node_modules"}


class FakeCommands:
    def __init__(self, files):
        self.files = files

    def run(self, cmd, **kwargs):
        assert "find" in cmd
        return SimpleNamespace(stdout="\n".join(sorted(self.files)), stderr="", exit_code=0)


class FakeSandbox:
    def __init__(self, files):
        self.commands = FakeCommands(files)


class FakeBackend:
    def __init__(self, files, errors=()):
        self.files = files
        self.errors = set(errors)

    def download_files(self, paths):
        out = []
        for p in paths:
            if p in self.errors:
                out.append(SimpleNamespace(path=p, content=None, error="file_not_found"))
            else:
                out.append(SimpleNamespace(path=p, content=self.files[p], error=None))
        return out


def _fakes(files, errors=()):
    return FakeSandbox(files), FakeBackend(files, errors)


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


def test_sync_back_new_project_written_to_host(tmp_path):
    files = {
        "/home/user/projects/wordfreq/wordfreq.py": b"code",
        "/home/user/projects/wordfreq/sample.txt": b"data",
        "/home/user/projects/wordfreq/test_wordfreq.py": b"tests",
    }
    sandbox, backend = _fakes(files)
    synced = sync_back_projects(backend, sandbox, tmp_path / "projects",
                                "/home/user/projects")
    assert synced == ["wordfreq/sample.txt", "wordfreq/test_wordfreq.py",
                      "wordfreq/wordfreq.py"]
    assert (tmp_path / "projects/wordfreq/wordfreq.py").read_bytes() == b"code"


def test_sync_back_skips_unchanged_overwrites_modified_keeps_host_only(tmp_path):
    root = tmp_path / "projects"
    (root / "calc").mkdir(parents=True)
    (root / "calc" / "same.py").write_bytes(b"same")
    (root / "calc" / "changed.py").write_bytes(b"old")
    (root / "calc" / "deleted_in_sandbox.py").write_bytes(b"keep me")
    files = {
        "/home/user/projects/calc/same.py": b"same",
        "/home/user/projects/calc/changed.py": b"new",
    }
    sandbox, backend = _fakes(files)
    synced = sync_back_projects(backend, sandbox, root, "/home/user/projects")
    assert synced == ["calc/changed.py"]
    assert (root / "calc" / "changed.py").read_bytes() == b"new"
    assert (root / "calc" / "deleted_in_sandbox.py").read_bytes() == b"keep me"


def test_sync_back_skips_caches(tmp_path):
    files = {
        "/home/user/projects/wf/a.py": b"a",
        "/home/user/projects/wf/__pycache__/a.cpython.pyc": b"x",
        "/home/user/projects/wf/.pytest_cache/v.py": b"y",
    }
    sandbox, backend = _fakes(files)
    synced = sync_back_projects(backend, sandbox, tmp_path / "projects",
                                "/home/user/projects")
    assert synced == ["wf/a.py"]
    assert not (tmp_path / "projects/wf/__pycache__").exists()


def test_sync_back_download_error_surfaces(tmp_path):
    files = {"/home/user/projects/wf/a.py": b"a"}
    sandbox, backend = _fakes(files, errors={"/home/user/projects/wf/a.py"})
    with pytest.raises(RuntimeError, match="a.py"):
        sync_back_projects(backend, sandbox, tmp_path / "projects",
                           "/home/user/projects")


def test_main_sync_back_callable_uses_lease_pair(tmp_path):
    from console.__main__ import _SandboxLease, _sandbox_sync_back
    from console.models import ProjectSelection

    files = {"/home/user/projects/wordfreq/wordfreq.py": b"code"}
    sandbox, backend = _fakes(files)
    lease = _SandboxLease(creator=lambda: (sandbox, backend))
    lease.get_or_create()
    (tmp_path / "projects").mkdir()
    sync = _sandbox_sync_back(lease, ProjectSelection(name="wordfreq"), tmp_path)
    assert sync() == ["wordfreq.py"]
    assert (tmp_path / "projects/wordfreq/wordfreq.py").read_bytes() == b"code"


def _scripted_factory(events):
    from console.events import AgentStarted
    from console.runner import ScriptedRunner

    def factory(req):
        task = req.task if hasattr(req, "task") else req
        return ScriptedRunner([AgentStarted("s", task, "m"), *events])
    return factory


@pytest.mark.asyncio
async def test_app_syncs_back_after_finish_with_progress():
    from console.app import OperatorConsole
    from console.events import AgentFinished

    calls = []

    def sync_back():
        calls.append(1)
        return ["wordfreq/wordfreq.py", "wordfreq/sample.txt"]

    app = OperatorConsole(
        _scripted_factory([AgentFinished("done")]), env=ENV, session_store=SEEDED_STORE, sync_back=sync_back)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "build wordfreq"
        await pilot.press("enter")
        for _ in range(6):
            await pilot.pause()
        assert calls == [1]
        assert "Synced 2 file(s)" in history_text(app)


@pytest.mark.asyncio
async def test_app_sync_failure_surfaces_but_run_still_finished():
    from console.app import OperatorConsole
    from console.events import AgentFinished

    def sync_back():
        raise RuntimeError("sandbox gone")

    app = OperatorConsole(
        _scripted_factory([AgentFinished("done")]), env=ENV, session_store=SEEDED_STORE, sync_back=sync_back)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "build wordfreq"
        await pilot.press("enter")
        for _ in range(6):
            await pilot.pause()
        assert "Sync-back failed" in history_text(app)
        assert "sandbox gone" in history_text(app)
        from console.events import AgentStatus
        assert app.controller.status == AgentStatus.FINISHED


@pytest.mark.asyncio
async def test_app_syncs_back_after_agent_error():
    from console.app import OperatorConsole
    from console.events import AgentError

    calls = []

    def sync_back():
        calls.append(1)
        return []

    app = OperatorConsole(
        _scripted_factory([AgentError(message="boom")]), env=ENV, session_store=SEEDED_STORE, sync_back=sync_back)
    async with app.run_test(size=(120, 40)) as pilot:
        app.query_one("#input").value = "build wordfreq"
        await pilot.press("enter")
        for _ in range(6):
            await pilot.pause()
        assert calls == [1]
