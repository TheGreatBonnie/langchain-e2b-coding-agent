"""Sandbox lifecycle helpers lifted from coding_agent.py with no globals.

Uploads are single tarballs (one round-trip) instead of per-file uploads:
E2B per-file latency dominated session startup at ~0.9s/file.
"""
from __future__ import annotations

import io
import tarfile
from pathlib import Path


class SandboxSetupError(Exception):
    """Sandbox provisioning failed at a named stage (create/upload/...).

    Carries the stage so the UI can say *where* setup failed instead of
    surfacing a bare exception string."""

    def __init__(self, stage: str, message: str):
        super().__init__(message)
        self.stage = stage
        self.message = message


def _tarball(entries: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _upload_tar(backend, sandbox, entries: list[tuple[str, bytes]], remote: str,
                stage: str = "upload") -> None:
    if not entries:
        return
    archive = f"{remote}/.coding-agent-upload.tar.gz"
    try:
        backend.upload_files([(archive, _tarball(entries))])
        sandbox.commands.run(
            f"mkdir -p {remote} && tar -xzf {archive} -C {remote} && rm -f {archive}")
    except SandboxSetupError:
        raise
    except Exception as exc:  # noqa: BLE001 - tag the failing stage for the UI
        raise SandboxSetupError(stage, str(exc)) from exc


def upload_config(backend, sandbox, base: Path, remote: str = "/home/user") -> None:
    entries: list[tuple[str, bytes]] = []
    agents_md = base / "AGENTS.md"
    if agents_md.exists():
        entries.append(("AGENTS.md", agents_md.read_bytes()))
    skills = base / "skills"
    if skills.exists():
        for f in sorted(skills.rglob("*")):
            if f.is_file():
                entries.append((f.relative_to(base).as_posix(), f.read_bytes()))
    _upload_tar(backend, sandbox, entries, remote, stage="upload_config")


def upload_project(backend, sandbox, projects_dir: Path, remote: str = "/home/user/projects") -> None:
    try:
        sandbox.commands.run(f"mkdir -p {remote}")
    except Exception as exc:  # noqa: BLE001
        raise SandboxSetupError("upload_project", str(exc)) from exc
    if not projects_dir.exists():
        return
    skip = {".venv", ".git", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", "node_modules"}
    entries: list[tuple[str, bytes]] = []
    for f in sorted(projects_dir.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(projects_dir)
        if any(p in skip or p.startswith(".") for p in rel.parts):
            continue
        entries.append((rel.as_posix(), f.read_bytes()))
    _upload_tar(backend, sandbox, entries, remote, stage="upload_project")
