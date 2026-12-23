"""README currency guard: the console is the primary interface now."""
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
README = (REPO / "README.md").read_text(encoding="utf-8")
README_LOWER = README.lower()
ENV_EXAMPLE = (REPO / ".env.example").read_text(encoding="utf-8")


def test_readme_documents_console_as_primary_entry():
    assert "python -m console" in README
    assert "nebius" in README_LOWER
    assert "/sessions" in README
    assert "--continue" in README
    assert "--project" in README
    assert "permissions" in README_LOWER  # local permission rules are the security model


def test_readme_lists_current_skills_and_subagents():
    for name in ("systematic-debugging", "test-driven-development",
                 "verification-before-completion", "planning", "code-review"):
        assert name in README
    for role in ("planner", "tester", "reviewer", "debugger", "researcher"):
        assert role in README_LOWER


def test_readme_has_no_stale_pane_or_lifecycle_claims():
    assert "Tool Log" not in README  # pane removed long ago
    assert "destroyed after each session" not in README_LOWER
    assert "no state persists between runs" not in README_LOWER


def test_env_example_documents_nebius_catalog():
    assert "NEBIUS_API_KEY" in ENV_EXAMPLE
    assert "NEBIUS_BASE_URL" in ENV_EXAMPLE
    assert "E2B_API_KEY" not in ENV_EXAMPLE  # local mode: no sandbox key
