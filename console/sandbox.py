"""Sandbox lifecycle helpers lifted from coding_agent.py with no globals."""
from pathlib import Path


def upload_config(backend, sandbox, base: Path, remote: str = "/home/user") -> None:
    files = []
    agents_md = base / "AGENTS.md"
    if agents_md.exists():
        files.append((f"{remote}/AGENTS.md", agents_md.read_bytes()))
    skills = base / "skills"
    if skills.exists():
        for f in skills.rglob("*"):
            if f.is_file():
                files.append((f"{remote}/{f.relative_to(base)}", f.read_bytes()))
    if files:
        backend.upload_files(files)


def upload_project(backend, sandbox, projects_dir: Path, remote: str = "/home/user/projects") -> None:
    sandbox.commands.run(f"mkdir -p {remote}")
    if not projects_dir.exists():
        return
    skip = {".venv", ".git", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", "node_modules"}
    files = []
    for f in projects_dir.rglob("*"):
        if not f.is_file():
            continue
        rel = f.relative_to(projects_dir)
        if any(p in skip or p.startswith(".") for p in rel.parts):
            continue
        files.append((f"{remote}/{rel}", f.read_bytes()))
    if files:
        backend.upload_files(files)
