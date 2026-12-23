import pytest
from console.permissions import (
    PermissionRule, PermissionRules, external_dir_for, load_rules,
    proposed_pattern, shell_subcommands, tool_call_action, wildcard_match,
)


def R(action, resource, effect, source="config"):
    return PermissionRule(action, resource, effect, source)


def test_wildcard_match():
    assert wildcard_match("git status *", "git status --short")
    assert wildcard_match("git status *", "git status")
    assert wildcard_match("*.env", "a/b/.env")
    assert wildcard_match("a?c", "abc") and not wildcard_match("a?c", "ac")
    assert not wildcard_match("git *", "hg status")


def test_decide_last_match_wins_and_default_ask():
    rules = PermissionRules([R("*", "*", "allow"), R("shell", "git push *", "deny")])
    assert rules.decide("shell", "git push origin main") == "deny"
    assert rules.decide("shell", "ls") == "allow"
    assert PermissionRules([]).decide("shell", "ls") == "ask"


def test_decide_saved_allow_never_overrides_configured_deny():
    rules = PermissionRules([
        R("shell", "*", "deny"),
        R("shell", "git status *", "allow", source="saved"),
    ])
    assert rules.decide("shell", "git status --short") == "deny"


def test_defaults_ask_on_env(tmp_path):
    rules = load_rules(tmp_path)
    assert rules.decide("read", "config/.env") == "ask"
    assert rules.decide("read", "config/.env.example") == "allow"
    assert rules.decide("shell", "ls") == "allow"


def test_load_rules_precedence_and_malformed_entries(tmp_path):
    (tmp_path / "permissions.jsonc").write_text(
        '[ // comment\n'
        '  {"action": "shell", "resource": "make test *", "effect": "allow"},\n'
        '  {"action": "shell"},\n'
        '  {"action": "shell", "resource": "rm *", "effect": "deny"}\n]')
    rules = load_rules(tmp_path)
    assert rules.decide("shell", "make test unit") == "allow"
    assert rules.decide("shell", "rm -rf x") == "deny"


def test_shell_subcommands_and_decide_shell():
    assert shell_subcommands("git status && ls | head -5; echo done") == \
        ["git status", "ls | head -5", "echo done"] or \
        shell_subcommands("git status && ls | head -5; echo done") == \
        ["git status", "ls", "head -5", "echo done"]
    rules = PermissionRules([R("*", "*", "ask"), R("shell", "git status *", "allow")])
    assert rules.decide_shell("git status --short && ls") == ("ask", "ls")
    assert rules.decide_shell("git status") == ("allow", None)


def test_external_dir_and_decide_path(tmp_path):
    root = tmp_path / "proj"; root.mkdir()
    outside = tmp_path / "secret.txt"
    assert external_dir_for(outside, root) == str(tmp_path) + "/*"
    assert external_dir_for(root / "a.py", root) is None
    rules = PermissionRules([R("read", "*", "allow"),
                             R("external_directory", str(tmp_path) + "/*", "deny")])
    assert rules.decide_path("read", outside, root) == "deny"
    assert rules.decide_path("read", root / "a.py", root) == "allow"


def test_tool_call_action_and_proposed_pattern():
    from pathlib import Path
    assert tool_call_action("execute", {"command": "git status"}, Path(".")) == ("shell", "git status")
    assert tool_call_action("read_file", {"file_path": "a.py"}, Path(".")) == ("read", "a.py")
    assert tool_call_action("task", {"subagent_type": "tester"}, Path(".")) == ("subagent", "tester")
    assert proposed_pattern("shell", "git status --short") == "git status *"
    assert proposed_pattern("shell", "pytest -q tests/") == "pytest *"
    assert proposed_pattern("edit", "projects/calc/main.py") == "projects/calc/*"


def test_saved_approvals_roundtrip(tmp_path):
    from console.session_store import SessionStore
    store = SessionStore(tmp_path / "s.db")
    store.save_approval("/work/proj", "shell", "git status *")
    store.save_approval("/work/proj", "shell", "git status *")  # upsert, no dup
    store.save_approval("/work/other", "shell", "ls *")
    rules = store.saved_approvals("/work/proj")
    assert [(r.action, r.resource, r.effect, r.source) for r in rules] == \
        [("shell", "git status *", "allow", "saved")]
    store.close()
