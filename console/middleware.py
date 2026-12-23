"""PermissionMiddleware: the `deny` layer of the permission engine.

Resolved `deny` short-circuits the tool call with a ToolMessage error so
the model adapts. `allow` and `ask` pass through — `ask` is enforced by
the HITL interrupt path in the runner (see console/runner.py).
"""
from __future__ import annotations

from pathlib import Path

from langchain.agents.middleware.types import AgentMiddleware
from langchain_core.messages import ToolMessage

from console.permissions import PermissionRules, external_dir_for, tool_call_action


def _field(obj, name, default=None):
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


class PermissionMiddleware(AgentMiddleware):
    def __init__(self, rules: PermissionRules, root: Path):
        super().__init__()
        self.rules = rules
        self.root = Path(root)

    def _deny_message(self, request) -> ToolMessage | None:
        tc = _field(request, "tool_call", {}) or {}
        name = str(_field(tc, "name", "") or "")
        args = _field(tc, "args", {}) or {}
        tid = str(_field(tc, "id", "") or "")
        try:
            action, resource = tool_call_action(name, args, self.root)
            if action in ("read", "edit"):
                ext = external_dir_for(resource, self.root)
                if ext is not None and self.rules.decide("external_directory", ext) == "deny":
                    return ToolMessage(
                        content=f"Permission denied by rule: external_directory {ext}",
                        tool_call_id=tid, name=name)
            if action == "shell":
                effect, offender = self.rules.decide_shell(resource)
                pattern = offender or resource
            else:
                effect = self.rules.decide(action, resource)
                pattern = resource
            if effect == "deny":
                return ToolMessage(
                    content=f"Permission denied by rule: {action} {pattern}",
                    tool_call_id=tid, name=name)
        except Exception:  # noqa: BLE001 - evaluation errors fail closed to ask, handled upstream
            return None
        return None

    def wrap_tool_call(self, request, handler):
        denied = self._deny_message(request)
        if denied is not None:
            return denied
        return handler(request)

    async def awrap_tool_call(self, request, handler):
        denied = self._deny_message(request)
        if denied is not None:
            return denied
        return await handler(request)
