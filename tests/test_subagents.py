"""Reliability subagents: planner/tester/reviewer/debugger defined in
subagents.yaml. Boundaries are prompt contracts + inherited approval gating:
FilesystemMiddleware rejects permission rules on execution backends, so the
specs carry interrupt_on for read-only roles instead of permissions.
Loaders pass spec keys through; the console fallback loader keeps the roles
available even when coding_agent itself fails to import."""
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent
ROLES = {"planner", "tester", "reviewer", "debugger"}


def _deny_write(spec):
    return any(
        "write" in (rule.get("operations") or []) and rule.get("mode") == "deny"
        for rule in (spec.get("permissions") or [])
    )


def test_yaml_defines_reliability_roles_with_contracts():
    config = yaml.safe_load((REPO / "subagents.yaml").read_text())
    assert ROLES <= set(config)
    assert "researcher" in config  # pre-existing role preserved
    for role in ROLES:
        spec = config[role]
        assert spec["description"].strip()
        assert spec["system_prompt"].strip()
        # No permission rules: unsupported with execution backends upstream.
        assert "permissions" not in spec, f"{role} must not carry permissions"
    # Read-only roles gate every risky tool via approvals instead.
    for role in ("planner", "reviewer"):
        assert config[role]["interrupt_on"]["execute"] is True
    assert "acceptance" in config["planner"]["system_prompt"].lower()
    assert "exit" in config["tester"]["system_prompt"].lower()
    assert "APPROVED" in config["reviewer"]["system_prompt"]
    assert "root cause" in config["debugger"]["system_prompt"].lower()


def test_coding_agent_loader_passes_through_permissions(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("REQUESTY_API_KEY", "test-key")
    monkeypatch.setenv("REQUESTY_BASE_URL", "https://example.invalid/v1")
    import sys

    sys.modules.pop("coding_agent", None)
    import coding_agent as ca

    cfg = tmp_path / "subs.yaml"
    cfg.write_text(
        "probe:\n"
        "  description: 'probe role'\n"
        "  system_prompt: 'probe prompt'\n"
        "  tools: [web_search]\n"
        "  permissions:\n"
        "    - operations: [write]\n"
        "      paths: ['/**']\n"
        "      mode: deny\n"
        "  interrupt_on:\n"
        "    execute: true\n"
        "  skills: ['/home/user/skills/planning']\n"
    )
    specs = ca.load_subagents(cfg)
    assert len(specs) == 1
    spec = specs[0]
    perm = spec["permissions"][0]
    assert perm.mode == "deny" and perm.operations == ["write"]
    assert spec["interrupt_on"] == {"execute": True}
    assert spec["skills"] == ["/home/user/skills/planning"]
    assert spec["tools"] == [ca.web_search]


def test_console_fallback_loader_when_coding_agent_import_fails():
    from console.__main__ import _headless_tools_and_subagents

    def boom(_name):
        raise RuntimeError("no api key")

    tools, specs = _headless_tools_and_subagents(REPO, _importer=boom)
    assert tools == []
    names = {s["name"] for s in specs}
    assert ROLES <= names
    assert "researcher" not in names  # needs the web_search callable: dropped
    by_name = {s["name"]: s for s in specs}
    assert by_name["planner"]["interrupt_on"]["execute"] is True
    assert by_name["reviewer"]["interrupt_on"]["edit_file"] is True


def test_real_runner_receives_fallback_specs_with_permissions(monkeypatch):
    from console.__main__ import _headless_tools_and_subagents
    from console.runner import RealRunner

    def boom(_name):
        raise RuntimeError("no api key")

    _tools, specs = _headless_tools_and_subagents(REPO, _importer=boom)
    captured = {}

    def fake_create_deep_agent(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("deepagents.create_deep_agent", fake_create_deep_agent)

    class DummyModel:
        model_name = "dummy"

    RealRunner(DummyModel(), object(), object(), subagents=specs, build_graph=True)
    passed = {s["name"]: s for s in captured["subagents"]}
    assert ROLES <= set(passed)
    assert passed["planner"]["interrupt_on"]["execute"] is True
    assert passed["reviewer"]["interrupt_on"]["write_file"] is True


def test_agents_md_mandates_delegation_workflow():
    text = (REPO / "AGENTS.md").read_text()
    assert 'subagent_type="planner"' in text
    assert 'subagent_type="tester"' in text
    assert 'subagent_type="reviewer"' in text
    assert 'subagent_type="debugger"' in text
    assert "plan → implement → tester → reviewer → fix" in text
