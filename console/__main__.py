"""Entry point: python -m console [--demo] "<task>"."""
import argparse
import importlib
import logging
import os
from pathlib import Path

from console.app import OperatorConsole
from console.events import AgentFinished, AgentStarted, ApprovalRequested, DiffProduced, Message, PlanUpdated
from console.models import DEFAULT_ALIAS, ModelSelection, ProjectSelection, discover, resolve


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


def _localize_skill_paths(specs, base):
    """Rewrite sandbox-home skill paths (/home/user/skills/…) to the repo-local
    skills/ tree so subagent skills resolve on the host."""
    prefix = "/home/user/skills/"
    local = str(Path(base) / "skills")
    for spec in specs or []:
        if not isinstance(spec, dict):
            continue
        skills = spec.get("skills")
        if not skills:
            continue
        spec["skills"] = [
            f"{local}/{s[len(prefix):]}" if isinstance(s, str) and s.startswith(prefix) else s
            for s in skills
        ]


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
        _localize_skill_paths(specs, config_path.resolve().parent)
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
        _localize_skill_paths(subagents, base)
        return tools, subagents
    except Exception as exc:  # noqa: BLE001 - degrade gracefully without OpenRouter etc.
        logging.warning("coding_agent headless helpers unavailable, continuing without them: %s", exc)
        return [], _fallback_subagent_specs(Path(base) / "subagents.yaml")


def _work_root(project_name, base, cwd=None):
    """Local execution root: projects/<name> when selected, else the cwd."""
    if project_name:
        return Path(base) / "projects" / project_name
    return Path(cwd) if cwd is not None else Path.cwd()


def _local_backend(root):
    """Host filesystem+shell backend rooted at `root` (no sandbox)."""
    from deepagents.backends.local_shell import LocalShellBackend

    return LocalShellBackend(root_dir=str(root))


def main() -> None:
    from dotenv import find_dotenv, load_dotenv
    dotenv_path = find_dotenv(usecwd=True)
    if dotenv_path:
        load_dotenv(dotenv_path)

    parser = argparse.ArgumentParser(prog="console")
    parser.add_argument("task", nargs="*", default=None)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--project", default=None,
                        help="root the agent at projects/<name> instead of the cwd")
    parser.add_argument("--continue", action="store_true", dest="continue_last",
                        help="resume the most recent saved session (conversation)")
    args = parser.parse_args()
    supplied_task = " ".join(args.task) if args.task else ""
    task = supplied_task or "Explore the current codebase and suggest improvements"

    base = Path(__file__).resolve().parent.parent
    projects_root = base / "projects"
    project_names = sorted(p.name for p in projects_root.iterdir() if p.is_dir()) if projects_root.exists() else []
    if args.project and args.project not in project_names:
        parser.error(f"unknown project '{args.project}' (available: {', '.join(project_names) or 'none'})")
    project_selection = ProjectSelection(name=args.project)
    root = _work_root(args.project, base)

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
            initial_session_title = row.get("title") or row["thread_id"]
    saver = session_store.saver if session_store is not None else None

    if args.demo:
        factory = _demo_factory
    else:
        def factory(task: str, _root=root, _holder=holder, _saver=saver, _store=store):
            return _real_runner(task, selection.alias, root=_root,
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
                        session_store=session_store,
                        session_holder=holder,
                        work_root=root,
                        initial_session_title=initial_session_title).run()
    finally:
        if store is not None:
            store.close()


def _real_runner(task: str, alias: str, *, root, holder=None, saver=None, store=None):  # pragma: no cover - requires model credentials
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
    backend = _local_backend(root)
    base = Path(__file__).resolve().parent.parent
    tools, subagents = _headless_tools_and_subagents(base)
    permissions = None
    try:
        from console.permissions import load_rules
        from console.session_store import state_dir
        saved = store.saved_approvals(str(root)) if store is not None else ()
        permissions = load_rules(Path(root), state_dir(), saved)
    except Exception:  # noqa: BLE001 - permissions are best-effort; defaults apply in runner absence
        logging.warning("permission rules unavailable, continuing without", exc_info=True)
    runner = RealRunner(model, None, backend,
                        memory=[str(base / "AGENTS.md")],
                        skills=[str(base / "skills")],
                        tools=tools,
                        subagents=subagents,
                        session_id=(holder or {}).get("thread_id") or "session",
                        checkpointer=saver,
                        permissions=permissions,
                        root=Path(root))
    runner._task = task
    return runner


if __name__ == "__main__":
    main()
