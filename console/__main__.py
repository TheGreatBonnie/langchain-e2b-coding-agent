"""Entry point: python -m console [--demo] "<task>"."""
import argparse
import importlib
import logging
import os
from pathlib import Path

from console.app import OperatorConsole
from console.events import AgentFinished, AgentStarted, ApprovalRequested, DiffProduced, Message, PlanUpdated
from console.models import DEFAULT_ALIAS, ModelSelection, ProjectSelection, discover, resolve
from console.progress import emit_progress

REMOTE_CONFIG = "/home/user"
REMOTE_HOME = "/home/user/projects"


def _demo_factory(task: str):
    from console.runner import ScriptedRunner
    return ScriptedRunner([
        AgentStarted("demo", task, "scripted"),
        PlanUpdated([{"content": "Explore", "status": "completed"},
                     {"content": "Edit file", "status": "in_progress"}]),
        Message("assistant", "Here is a **demo** run."),
        ApprovalRequested("demo-int", [{"name": "execute", "args": {"command": "pytest -q"}}], []),
        DiffProduced("/home/user/projects/demo.py", "-old\n+new\n", 1, 1),
        AgentFinished("Demo complete"),
    ])


def _fallback_subagent_specs(config_path: Path) -> list[dict]:
    """Parse subagents.yaml console-side when coding_agent can't be imported.

    Specs whose declared tools can't be resolved here (researcher needs the
    web_search callable from coding_agent) are dropped; tool-less reliability
    roles (planner/tester/reviewer/debugger) still load with their enforced
    permissions converted to FilesystemPermission rules. Never raises."""
    try:
        import yaml
        from deepagents.middleware.filesystem import FilesystemPermission

        config_path = Path(config_path)
        if not config_path.exists():
            return []
        config = yaml.safe_load(config_path.read_text()) or {}
        specs = []
        for name, spec in config.items():
            declared = spec.get("tools") or []
            if declared:
                continue  # unresolved callables: skip (e.g. researcher)
            entry = {
                "name": name,
                "description": spec.get("description", ""),
                "system_prompt": spec.get("system_prompt", ""),
                "tools": [],
            }
            if "permissions" in spec:
                entry["permissions"] = [
                    FilesystemPermission(
                        operations=list(r.get("operations") or []),
                        paths=list(r.get("paths") or []),
                        mode=r.get("mode", "allow"),
                    )
                    for r in spec["permissions"]
                ]
            if "interrupt_on" in spec:
                entry["interrupt_on"] = spec["interrupt_on"]
            if "skills" in spec:
                entry["skills"] = spec["skills"]
            if "model" in spec:
                entry["model"] = spec["model"]
            specs.append(entry)
        return specs
    except Exception:  # noqa: BLE001 - fallback must never be fatal
        return []


def _headless_tools_and_subagents(base, _importer=None, importer=None, import_module=None):
    """Load web_search/subagents from coding_agent if available; never fatal."""
    try:
        importer = _importer or importer or import_module or importlib.import_module
        ca = importer("coding_agent")
        tools = [ca.web_search]
        subagents = ca.load_subagents(Path(base) / "subagents.yaml")
        return tools, subagents
    except Exception as exc:  # noqa: BLE001 - degrade gracefully without OpenRouter etc.
        logging.warning("coding_agent headless helpers unavailable, continuing without them: %s", exc)
        return [], _fallback_subagent_specs(Path(base) / "subagents.yaml")


def _default_sandbox_creator(project_selection=None, resume_sandbox_id=None):
    from e2b import Sandbox as E2BSandbox
    from langchain_e2b import E2BSandbox as E2BBackend
    from console.sandbox import SandboxSetupError, upload_config, upload_project

    # Progress narration only for selected-project execution (scratch runs
    # stay silent apart from the Thinking indicator).
    _show = bool(project_selection is not None and project_selection.name)

    def progress(msg: str) -> None:
        if _show:
            emit_progress(msg)

    if resume_sandbox_id:
        progress("Resuming sandbox…")
        try:
            sandbox = E2BSandbox.connect(resume_sandbox_id, timeout=3600)
        except Exception as exc:  # noqa: BLE001 - lease falls back to fresh
            raise SandboxSetupError("connect", str(exc)) from exc
        progress("Initializing sandbox backend…")
        try:
            backend = E2BBackend(sandbox=sandbox, workdir=REMOTE_HOME)
        except Exception as exc:  # noqa: BLE001
            raise SandboxSetupError("backend_init", str(exc)) from exc
        # Resumed sandbox is trusted as-is: no re-upload, no mkdir.
        progress("Sandbox ready")
        return sandbox, backend

    progress("Creating sandbox…")
    try:
        sandbox = E2BSandbox.create(timeout=3600)
    except Exception as exc:  # noqa: BLE001 - tag stage for UI surfacing
        raise SandboxSetupError("create", str(exc)) from exc
    progress("Initializing sandbox backend…")
    try:
        backend = E2BBackend(sandbox=sandbox, workdir=REMOTE_HOME)
    except Exception as exc:  # noqa: BLE001
        raise SandboxSetupError("backend_init", str(exc)) from exc
    base = Path(__file__).resolve().parent.parent
    progress("Uploading agent config (tarball)…")
    upload_config(backend, sandbox, base)
    if project_selection is not None:
        project_selection.locked = True
        if project_selection.name:
            progress(f"Uploading {project_selection.name} (tarball)…")
            upload_project(backend, sandbox, base / "projects" / project_selection.name,
                           remote=f"{REMOTE_HOME}/{project_selection.name}")
        else:
            try:
                sandbox.commands.run(f"mkdir -p {REMOTE_HOME}")
            except Exception as exc:  # noqa: BLE001
                raise SandboxSetupError("upload_project", str(exc)) from exc
    else:
        upload_project(backend, sandbox, base / "projects")
    progress("Sandbox ready")
    return sandbox, backend


def _sandbox_sync_back(lease, project_selection, base: Path):
    """Build the sync-back callable for OperatorConsole from the lease pair.

    Selected project -> only that subtree; otherwise all of projects/.
    Returns [] when no sandbox was ever created."""
    def sync_back():
        if lease.sandbox is None or lease.backend is None:
            return []
        from console.sandbox import sync_back_projects

        name = project_selection.name if project_selection is not None else None
        local_root = (base / "projects" / name) if name else (base / "projects")
        remote_root = f"{REMOTE_HOME}/{name}" if name else REMOTE_HOME
        return sync_back_projects(lease.backend, lease.sandbox, local_root, remote_root)

    return sync_back


class _SandboxLease:
    """Create the E2B sandbox/backend once and reuse it across runs/steers."""

    def __init__(self, creator=None, factory=None, _creator=None, create=None):
        self._creator = creator or factory or _creator or create or _default_sandbox_creator
        self._sandbox = None
        self._backend = None
        self._pair = None
        self.resume_sandbox_id: str | None = None
        self.last_resume_warning: str | None = None

    @property
    def sandbox(self):
        return self._sandbox

    @property
    def backend(self):
        return self._backend

    def get_or_create(self):
        if self._pair is None:
            try:
                result = self._creator()
            except Exception as exc:  # noqa: BLE001 - typed check below
                from console.sandbox import SandboxSetupError

                if (not isinstance(exc, SandboxSetupError) or exc.stage != "connect"
                        or not self.resume_sandbox_id):
                    raise
                # Paused sandbox is gone or unreachable: record it and retry
                # once on the fresh-create path (the creator closure reads
                # resume_sandbox_id late, so clearing it switches behavior).
                self.last_resume_warning = (
                    f"Could not resume sandbox {self.resume_sandbox_id}: {exc.message}"
                    " — starting a fresh sandbox")
                logging.warning(self.last_resume_warning)
                self.resume_sandbox_id = None
                result = self._creator()
            if isinstance(result, (tuple, list)) and len(result) == 2:
                self._pair = (result[0], result[1])
            else:
                self._pair = (result, None)
            self._sandbox, self._backend = self._pair
        return self._pair

    def close(self):
        sandbox = self._sandbox
        self._sandbox = None
        self._backend = None
        self._pair = None
        if sandbox is not None:
            try:
                sandbox.kill()
            except Exception as exc:  # noqa: BLE001 - best-effort cleanup
                logging.warning("Failed to kill sandbox on exit: %s", exc)

    def pause_and_close(self):
        """Pause (keep memory) so a later session can reconnect by ID;
        fall back to kill if pause is unsupported or fails."""
        sandbox = self._sandbox
        self._sandbox = None
        self._backend = None
        self._pair = None
        if sandbox is None:
            return
        try:
            sandbox.pause(keep_memory=True)
        except Exception as exc:  # noqa: BLE001 - never leak a running sandbox
            logging.warning("Failed to pause sandbox, killing instead: %s", exc)
            try:
                sandbox.kill()
            except Exception as kill_exc:  # noqa: BLE001
                logging.warning("Failed to kill sandbox on exit: %s", kill_exc)


def main() -> None:
    from dotenv import find_dotenv, load_dotenv
    dotenv_path = find_dotenv(usecwd=True)
    if dotenv_path:
        load_dotenv(dotenv_path)

    parser = argparse.ArgumentParser(prog="console")
    parser.add_argument("task", nargs="*", default=None)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--project", default=None,
                        help="only upload this projects/<name> subtree to the sandbox")
    parser.add_argument("--continue", action="store_true", dest="continue_last",
                        help="resume the most recent saved session (conversation + paused sandbox)")
    args = parser.parse_args()
    supplied_task = " ".join(args.task) if args.task else ""
    task = supplied_task or "Explore the current codebase and suggest improvements"

    base = Path(__file__).resolve().parent.parent
    projects_root = base / "projects"
    project_names = sorted(p.name for p in projects_root.iterdir() if p.is_dir()) if projects_root.exists() else []
    if args.project and args.project not in project_names:
        parser.error(f"unknown project '{args.project}' (available: {', '.join(project_names) or 'none'})")
    project_selection = ProjectSelection(name=args.project)

    lease = _SandboxLease(creator=lambda: _default_sandbox_creator(
        project_selection=project_selection, resume_sandbox_id=lease.resume_sandbox_id))
    sync_back = None if args.demo else _sandbox_sync_back(lease, project_selection, base)

    import uuid
    from console.session_store import SessionStore, state_dir

    holder: dict = {"thread_id": uuid.uuid4().hex, "sandbox_id": None}
    initial_session_title = None
    session_store = None
    store = None
    if not args.demo:
        try:
            store = SessionStore(state_dir() / "sessions.db")
        except Exception as exc:  # noqa: BLE001 - persistence is optional
            logging.warning("session store unavailable: %s", exc)
            store = None
        if store is not None and store.available:
            session_store = store
    provider_connections, provider_discovered = [], {}
    if session_store is not None:
        try:
            provider_connections = session_store.connections()
            provider_discovered = session_store.discovered_models()
        except Exception:  # noqa: BLE001 - provider data is best-effort
            provider_connections, provider_discovered = [], {}
    specs = discover(os.environ, provider_connections, provider_discovered)
    default = (DEFAULT_ALIAS if DEFAULT_ALIAS in specs
               else next((r for r in sorted(specs) if r.startswith("nebius/")),
                         next(iter(specs), DEFAULT_ALIAS)))
    selection = ModelSelection(default)
    if args.continue_last and session_store is not None:
        row = session_store.latest()
        if row is not None:
            holder["thread_id"] = row["thread_id"]
            holder["sandbox_id"] = row.get("sandbox_id")
            initial_session_title = row.get("title") or row["thread_id"]
    saver = session_store.saver if session_store is not None else None

    if args.demo:
        factory = _demo_factory
    else:
        def factory(task: str, _lease=lease, _holder=holder, _saver=saver, _store=store):
            if _lease._pair is None:
                # First sandbox build of this console: resume the holder's
                # paused sandbox when one is recorded (--continue / /sessions).
                _lease.resume_sandbox_id = _holder.get("sandbox_id")
            return _real_runner(task, selection.alias, lease=_lease,
                                holder=_holder, saver=_saver, store=_store)

    first_run = False
    if not args.demo:
        sentinel = Path.home() / ".config" / "coding-agent" / "first-run-seen"
        first_run = not sentinel.exists()
        if first_run:
            try:
                sentinel.parent.mkdir(parents=True, exist_ok=True)
                sentinel.write_text("1\n")
            except OSError:
                pass
    start_home = not args.demo and not (args.continue_last and initial_session_title)
    try:
        OperatorConsole(factory, demo=args.demo, first_run=first_run,
                        model_selection=selection,
                        initial_task=task if not initial_session_title else "",
                        start_home=start_home,
                        initial_task_explicit=bool(supplied_task),
                        project_selection=project_selection,
                        project_names=project_names,
                        sync_back=sync_back,
                        session_store=session_store,
                        session_holder=holder,
                        initial_session_title=initial_session_title).run()
    finally:
        if sync_back is not None:
            try:
                sync_back()
            except Exception as exc:  # noqa: BLE001 - best-effort on exit
                logging.warning("sync-back on exit failed: %s", exc)
        lease.pause_and_close()
        if store is not None:
            store.close()


def _real_runner(task: str, alias: str, lease=None, holder=None, saver=None, store=None):  # pragma: no cover - requires E2B credentials
    from dotenv import load_dotenv
    from console.runner import RealRunner, build_chat_model

    load_dotenv()
    env = dict(os.environ)
    connections, discovered = [], {}
    if store is not None:
        try:
            connections = store.connections()
            discovered = store.discovered_models()
        except Exception:  # noqa: BLE001 - provider data is best-effort
            connections, discovered = [], {}
    model = build_chat_model(resolve(alias, env, connections, discovered), env)
    if lease is None:
        lease = _SandboxLease()
    sandbox, backend = lease.get_or_create()
    if getattr(lease, "last_resume_warning", None):
        emit_progress(lease.last_resume_warning)
    base = Path(__file__).resolve().parent.parent
    tools, subagents = _headless_tools_and_subagents(base)
    runner = RealRunner(model, sandbox, backend,
                        memory=[f"{REMOTE_CONFIG}/AGENTS.md"],
                        skills=[f"{REMOTE_CONFIG}/skills/"],
                        tools=tools,
                        subagents=subagents,
                        session_id=(holder or {}).get("thread_id") or "session",
                        checkpointer=saver)
    runner._task = task
    return runner


if __name__ == "__main__":
    main()
