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


def sync_back_projects(backend, sandbox, local_root: Path, remote_root: str) -> list[str]:
    """Download new/modified files from the sandbox back to the host.

    Selective by content: byte-identical files are skipped, host-only files
    (deleted in the sandbox) are left untouched — sync-back never deletes.
    Returns the sorted relative paths actually written."""
    local_root = Path(local_root)
    skip = {".venv", ".git", "__pycache__", ".mypy_cache", ".pytest_cache",
            ".ruff_cache", "node_modules"}
    try:
        result = sandbox.commands.run(f"find {remote_root} -type f")
    except Exception:  # noqa: BLE001 - remote tree missing: nothing to sync
        return []
    stdout = getattr(result, "stdout", "") or ""
    candidates: list[tuple[str, Path]] = []
    for line in stdout.splitlines():
        remote = line.strip()
        if not remote:
            continue
        try:
            rel = Path(remote).relative_to(remote_root)
        except ValueError:
            continue
        if any(part in skip for part in rel.parts):
            continue
        candidates.append((remote, rel))
    if not candidates:
        return []
    responses = backend.download_files([remote for remote, _ in candidates])
    synced: list[str] = []
    for (remote, rel), resp in zip(candidates, responses):
        content = getattr(resp, "content", None)
        error = getattr(resp, "error", None)
        if error or content is None:
            raise RuntimeError(
                f"sync-back download failed for {rel}: {error or 'no content'}")
        data = content.encode() if isinstance(content, str) else bytes(content)
        local = local_root / rel
        if local.exists() and local.read_bytes() == data:
            continue
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(data)
        synced.append(rel.as_posix())
    return sorted(synced)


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
