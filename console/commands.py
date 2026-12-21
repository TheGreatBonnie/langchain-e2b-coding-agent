"""Slash-command parsing and suggestion registry shared by the TUI inputs."""
from __future__ import annotations
from dataclasses import dataclass
from collections.abc import Iterable, Mapping

from console.events import AgentStatus


@dataclass(frozen=True)
class Command:
    kind: str
    arg: str = ""


@dataclass(frozen=True)
class CommandInfo:
    name: str
    description: str
    takes_arg: bool = False


@dataclass(frozen=True)
class Suggestion:
    insert: str        # full replacement text for the prompt input
    label: str         # primary row text
    description: str   # secondary row text


# Single registry behind both parsing and autosuggest. `steer` is parsed for
# compatibility but deliberately not suggested (steering is typing while a
# run is active, not a slash command users pick from a menu).
COMMANDS: tuple[CommandInfo, ...] = (
    CommandInfo("help", "Show help and keyboard shortcuts"),
    CommandInfo("model", "Switch model for the next run", takes_arg=True),
    CommandInfo("models", "List available models"),
    CommandInfo("provider", "Connect a model provider (API key)"),
    CommandInfo("project", "Select the project uploaded to the sandbox", takes_arg=True),
    CommandInfo("sessions", "Resume a saved session"),
    CommandInfo("new", "Start a new session"),
    CommandInfo("cancel", "Cancel the current run"),
    CommandInfo("connect", "Show sandbox connection status"),
    CommandInfo("diff", "About inline diffs in the chat"),
    CommandInfo("demo", "Demo mode information"),
    CommandInfo("quit", "Quit the console"),
)
_BY_NAME = {c.name: c for c in COMMANDS}
_ARG_KINDS = {c.name for c in COMMANDS if c.takes_arg} | {"steer", "diff"}


def command_suggestions(
    text: str,
    model_aliases: Iterable[str] = (),
    model_descriptions: Mapping[str, str] | None = None,
    project_names: Iterable[str] = (),
) -> list[Suggestion]:
    """Suggestions for prompt text starting with '/', OpenCode-style.

    Before any space: command names (prefix matches first, then substring).
    After `/model ` or `/project `: argument completion from the live
    alias/project lists."""
    if not text.startswith("/"):
        return []
    body = text[1:]
    if " " not in body:
        needle = body.lower()
        prefix = [c for c in COMMANDS if c.name.startswith(needle)]
        substr = [c for c in COMMANDS
                  if needle and needle in c.name and c not in prefix]
        return [
            Suggestion(f"/{c.name}" + (" " if c.takes_arg else ""),
                       f"/{c.name}", c.description)
            for c in prefix + substr
        ]
    head, _, rest = body.partition(" ")
    head = head.lower()
    partial = rest.strip().lower()
    if head == "model":
        descs = model_descriptions or {}
        return [
            Suggestion(f"/model {alias}", alias, descs.get(alias, "model"))
            for alias in sorted(model_aliases) if partial in alias.lower()
        ]
    if head == "project":
        return [
            Suggestion(f"/project {name}", name, "project")
            for name in sorted(project_names) if partial in name.lower()
        ]
    return []


def parse(text: str, status: AgentStatus) -> Command:
    raw = text.strip()
    if not raw:
        return Command("noop")
    if raw.startswith("/"):
        head, _, rest = raw[1:].partition(" ")
        head = head.lower()
        if head in _ARG_KINDS:
            return Command(head, rest.strip())
        if head in _BY_NAME:
            return Command(head)
        return Command("help", raw)
    return Command("steer" if status == AgentStatus.RUNNING else "task", raw)
