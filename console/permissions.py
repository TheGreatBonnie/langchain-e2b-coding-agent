"""Permission rules (OpenCode-style): ordered allow/ask/deny over tool calls.

Pure and dependency-free. Sources, lowest to highest precedence: built-in
defaults, global permissions.jsonc, repo permissions.jsonc, saved approvals.
Last match wins, except a configured `deny` is terminal (saved approvals
never override it). Evaluation errors resolve to `ask` — never `allow`.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

logger = logging.getLogger(__name__)

EFFECTS = ("allow", "ask", "deny")


@dataclass(frozen=True)
class PermissionRule:
    action: str
    resource: str
    effect: str
    source: str = "config"  # "config" | "saved"


DEFAULT_RULES: tuple[PermissionRule, ...] = (
    PermissionRule("*", "*", "allow"),
    PermissionRule("read", "*.env", "ask"),
    PermissionRule("read", "*.env.*", "ask"),
    PermissionRule("read", "*.env.example", "allow"),
)


def wildcard_match(pattern: str, value: str) -> bool:
    # OpenCode shell rule: a pattern ending in " *" also matches the bare command.
    if pattern.endswith(" *") and value == pattern[:-2]:
        return True
    regex = "".join(
        ".*" if ch == "*" else "." if ch == "?" else re.escape(ch) for ch in pattern)
    return re.fullmatch(regex, value, flags=re.DOTALL) is not None


def strip_jsonc(text: str) -> str:
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and text[i:i + 2] != "*/":
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _read_rules_file(path: Path) -> list[PermissionRule]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("permissions file unreadable, skipping %s: %s", path, exc)
        return []
    try:
        data = json.loads(strip_jsonc(text))
    except Exception:  # noqa: BLE001 - malformed rules file must not block runs
        logger.warning("permissions file malformed, skipping %s", path)
        return []
    if not isinstance(data, list):
        logger.warning("permissions file %s is not a JSON array, skipping", path)
        return []
    rules: list[PermissionRule] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        action, resource, effect = entry.get("action"), entry.get("resource"), entry.get("effect")
        if not (isinstance(action, str) and isinstance(resource, str) and effect in EFFECTS):
            logger.warning("skipping malformed permission rule in %s: %r", path, entry)
            continue
        rules.append(PermissionRule(action, resource, effect))
    return rules


def shell_subcommands(command: str) -> list[str]:
    """Best-effort split on &&, ||, ; and & (pipes stay inside segments).

    Quote-aware manual scan: operators inside '…' or "…" don't split."""
    if not command or not command.strip():
        return []
    segments: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    text = command
    while i < len(text):
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < len(text):
                buf.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
        elif ch == "\\" and i + 1 < len(text):
            buf.append(ch)
            buf.append(text[i + 1])
            i += 2
        elif text.startswith("&&", i) or text.startswith("||", i):
            seg = "".join(buf).strip()
            if seg:
                segments.append(seg)
            buf = []
            i += 2
        elif ch in (";", "&"):
            seg = "".join(buf).strip()
            if seg:
                segments.append(seg)
            buf = []
            i += 1
        else:
            buf.append(ch)
            i += 1
    seg = "".join(buf).strip()
    if seg:
        segments.append(seg)
    return segments


def external_dir_for(path, root) -> str | None:
    try:
        p = Path(path).resolve()
        r = Path(root).resolve()
    except Exception:  # noqa: BLE001 - unresolvable path counts as external
        return str(Path(str(path)).parent) + "/*"
    if p == r or r in p.parents:
        return None
    return str(p.parent) + "/*"


class PermissionRules:
    def __init__(self, rules: Iterable[PermissionRule] = ()):
        self.rules: tuple[PermissionRule, ...] = tuple(rules)

    def _last_match(self, action: str, resource: str, *, saved: bool) -> str | None:
        result = None
        for rule in self.rules:
            if (rule.source == "saved") != saved:
                continue
            if wildcard_match(rule.action, action) and wildcard_match(rule.resource, resource):
                result = rule.effect
        return result

    def decide(self, action: str, resource: str) -> str:
        try:
            configured = self._last_match(action, resource, saved=False)
            if configured == "deny":
                return "deny"  # terminal: saved approvals never override deny
            saved = self._last_match(action, resource, saved=True)
            if saved is not None:
                return saved
            return configured if configured is not None else "ask"
        except Exception:  # noqa: BLE001 - fail closed
            return "ask"

    def decide_shell(self, command: str) -> tuple[str, str | None]:
        try:
            subs = shell_subcommands(command)
            if not subs:
                return ("ask", None)
            first_ask: str | None = None
            for sub in subs:
                effect = self.decide("shell", sub)
                if effect == "deny":
                    return ("deny", sub)
                if effect == "ask" and first_ask is None:
                    first_ask = sub
            if first_ask is not None:
                return ("ask", first_ask)
            return ("allow", None)
        except Exception:  # noqa: BLE001 - fail closed
            return ("ask", command or None)

    def decide_path(self, action: str, path, root: Path) -> str:
        eff = self.decide(action, str(path))
        ext = external_dir_for(path, root)
        if ext is not None:
            ext_eff = self.decide("external_directory", ext)
            if ext_eff == "deny":
                return "deny"
            if ext_eff == "ask" and eff == "allow":
                return "ask"
        return eff


def load_rules(root: Path, home: Path | None = None, saved: Iterable[PermissionRule] = ()) -> PermissionRules:
    rules: list[PermissionRule] = list(DEFAULT_RULES)
    if home is not None:
        rules += _read_rules_file(Path(home) / "permissions.jsonc")
    rules += _read_rules_file(Path(root) / "permissions.jsonc")
    rules += list(saved)
    return PermissionRules(rules)


def tool_call_action(name: str, args: Mapping, root: Path) -> tuple[str, str]:
    args = args or {}

    def _str(key, fallback="*"):
        val = args.get(key)
        return str(val) if val is not None else fallback

    if name == "execute":
        return ("shell", _str("command"))
    if name in ("write_file", "edit_file"):
        return ("edit", _str("file_path"))
    if name in ("read_file", "ls"):
        return ("read", _str("file_path") or _str("path") or ".")
    if name == "glob":
        return ("glob", _str("pattern") if args.get("pattern") else _str("glob_pattern"))
    if name == "grep":
        return ("grep", _str("pattern"))
    if name == "web_fetch":
        return ("webfetch", _str("url"))
    if name == "web_search":
        return ("websearch", _str("query"))
    if name == "task":
        return ("subagent", _str("subagent_type"))
    for val in args.values():
        if isinstance(val, str) and val:
            return (name, val)
    return (name, "*")


def proposed_pattern(action: str, resource: str) -> str:
    """Saved-approval pattern proposed for an Allow-always decision."""
    if action == "shell":
        parts = resource.split()
        if not parts:
            return "*"
        if len(parts) > 1 and not parts[1].startswith("-"):
            return f"{parts[0]} {parts[1]} *"
        return f"{parts[0]} *"
    if action == "edit":
        parent = PurePosixPath(resource.replace("\\", "/")).parent.as_posix()
        return "*" if parent == "." else f"{parent}/*"
    if action in ("read", "glob", "grep", "webfetch", "websearch", "subagent"):
        return resource
    return "*"
