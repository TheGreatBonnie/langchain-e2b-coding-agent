"""Reliability skills: adapted playbooks in skills/, attached to the
tester/debugger subagents, mandated from AGENTS.md."""
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
TRIO = {"systematic-debugging", "test-driven-development", "verification-before-completion"}


def _skill_text(name):
    return (REPO / "skills" / name / "SKILL.md").read_text()


def test_reliability_skill_files_exist_with_trigger_descriptions():
    for name in TRIO:
        text = _skill_text(name)
        assert text.startswith("---")
        assert f"name: {name}" in text
        assert "Use when" in text  # trigger-shaped description


def test_skill_contents_encode_hard_rules():
    debugging = _skill_text("systematic-debugging").lower()
    assert "reproduce" in debugging and "root cause" in debugging

    tdd = _skill_text("test-driven-development").lower()
    assert "failing test" in tdd and "execute" in tdd

    verification = _skill_text("verification-before-completion").lower()
    assert "exit code" in verification and "evidence" in verification


def test_subagent_yaml_attaches_skills_to_tester_and_debugger():
    config = yaml.safe_load((REPO / "subagents.yaml").read_text())
    assert config["tester"]["skills"] == ["/home/user/skills/verification-before-completion"]
    assert config["debugger"]["skills"] == ["/home/user/skills/systematic-debugging"]
    for spec in (config["tester"], config["debugger"]):
        for path in spec["skills"]:
            assert (REPO / "skills" / Path(path).name).is_dir()


def test_fallback_specs_carry_skill_attachments():
    from console.__main__ import _headless_tools_and_subagents

    def boom(_name):
        raise RuntimeError("no api key")

    _tools, specs = _headless_tools_and_subagents(REPO, _importer=boom)
    by_name = {s["name"]: s for s in specs}
    assert by_name["tester"]["skills"] == ["/home/user/skills/verification-before-completion"]
    assert by_name["debugger"]["skills"] == ["/home/user/skills/systematic-debugging"]


def test_agents_md_mandates_skills():
    text = (REPO / "AGENTS.md").read_text()
    assert "test-driven-development" in text
    assert "systematic-debugging" in text
    assert "verification-before-completion" in text
