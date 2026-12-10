# tests/test_sandbox_upload.py
"""Tarball uploads: one archive per batch instead of per-file round-trips."""
import io
import tarfile

from console.sandbox import upload_config, upload_project


class FakeSandbox:
    def __init__(self):
        self.ran = []
        self.commands = self

    def run(self, cmd):
        self.ran.append(cmd)
        return type("R", (), {"stdout": ""})()


class FakeBackend:
    def __init__(self):
        self.uploads = []

    def upload_files(self, files):
        self.uploads.extend(files)


def _tar_names_and_contents(data: bytes):
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
        return {m.name: tf.extractfile(m).read() for m in tf.getmembers() if m.isfile()}


def test_upload_project_single_tarball_skips_caches(tmp_path):
    proj = tmp_path / "proj"
    (proj / "pkg").mkdir(parents=True)
    (proj / "pkg/main.py").write_bytes(b"x=1")
    (proj / "data.txt").write_bytes(b"hello")
    (proj / ".pytest_cache").mkdir()
    (proj / ".pytest_cache/junk").write_bytes(b"junk")
    (proj / ".env").write_bytes(b"SECRET=1")

    backend, sandbox = FakeBackend(), FakeSandbox()
    upload_project(backend, sandbox, proj, remote="/home/user/projects/demo")

    assert len(backend.uploads) == 1
    path, data = backend.uploads[0]
    assert path == "/home/user/projects/demo/.coding-agent-upload.tar.gz"
    contents = _tar_names_and_contents(data)
    assert contents == {"pkg/main.py": b"x=1", "data.txt": b"hello"}
    assert any("tar -xzf" in c and "/home/user/projects/demo" in c for c in sandbox.ran)


def test_upload_config_single_tarball(tmp_path):
    (tmp_path / "AGENTS.md").write_bytes(b"# agents")
    (tmp_path / "skills" / "x").mkdir(parents=True)
    (tmp_path / "skills" / "x" / "SKILL.md").write_bytes(b"# skill")

    backend, sandbox = FakeBackend(), FakeSandbox()
    upload_config(backend, sandbox, tmp_path, remote="/home/user")

    assert len(backend.uploads) == 1
    path, data = backend.uploads[0]
    assert path == "/home/user/.coding-agent-upload.tar.gz"
    contents = _tar_names_and_contents(data)
    assert contents == {
        "AGENTS.md": b"# agents",
        "skills/x/SKILL.md": b"# skill",
    }
    assert any("tar -xzf" in c for c in sandbox.ran)


def test_upload_project_empty_dir_only_mkdirs(tmp_path):
    backend, sandbox = FakeBackend(), FakeSandbox()
    upload_project(backend, sandbox, tmp_path / "empty", remote="/home/user/projects")
    assert backend.uploads == []
    assert any("mkdir -p /home/user/projects" in c for c in sandbox.ran)
