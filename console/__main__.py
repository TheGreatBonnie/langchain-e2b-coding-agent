"""Entry point: python -m console [--demo] "<task>"."""
import argparse
import asyncio
from console.app import OperatorConsole
from console.events import AgentFinished, AgentStarted, ApprovalRequested, DiffProduced, Message, PlanUpdated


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


def main() -> None:
    parser = argparse.ArgumentParser(prog="console")
    parser.add_argument("task", nargs="*", default=["Explore the current codebase and suggest improvements"])
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    task = " ".join(args.task)
    factory = _demo_factory if args.demo else _real_factory
    first_run = False
    if not args.demo:
        from pathlib import Path
        sentinel = Path.home() / ".config" / "coding-agent" / "first-run-seen"
        first_run = not sentinel.exists()
        if first_run:
            try:
                sentinel.parent.mkdir(parents=True, exist_ok=True)
                sentinel.write_text("1\n")
            except OSError:
                pass
    OperatorConsole(factory, demo=args.demo, first_run=first_run).run()


def _real_factory(task: str):  # pragma: no cover - requires E2B credentials
    from pathlib import Path
    from dotenv import load_dotenv
    from e2b import Sandbox as E2BSandbox
    from langchain_e2b import E2BSandbox as E2BBackend
    from console.runner import RealRunner
    from console.sandbox import upload_config, upload_project
    import coding_agent as ca

    load_dotenv()
    sandbox = E2BSandbox.create(timeout=3600)
    backend = E2BBackend(sandbox=sandbox, workdir=ca.REMOTE_HOME)
    base = Path(ca.__file__).parent
    upload_config(backend, sandbox, base)
    upload_project(backend, sandbox, base / "projects")
    runner = RealRunner(ca.llm, sandbox, backend,
                        memory=[f"{ca.REMOTE_CONFIG}/AGENTS.md"],
                        skills=[f"{ca.REMOTE_CONFIG}/skills/"],
                        tools=[ca.web_search],
                        subagents=ca.load_subagents(base / "subagents.yaml"))
    runner._task = task
    return runner


if __name__ == "__main__":
    main()
