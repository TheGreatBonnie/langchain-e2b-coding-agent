"""Host tools + subagent loading for the console (extracted from the legacy
headless entry point so the console no longer imports it)."""
from __future__ import annotations

from pathlib import Path

from langchain_community.utilities import DuckDuckGoSearchAPIWrapper
from langchain_core.tools import tool


@tool
def web_search(query: str, max_results: int = 5) -> dict:
    """Search the web for current information.

    Args:
        query: The search query (be specific and detailed)
        max_results: Number of results to return (default: 5)

    Returns:
        Search results with titles, URLs, and content excerpts.
    """
    if not query.strip():
        return {"error": "Empty query"}
    try:
        wrapper = DuckDuckGoSearchAPIWrapper(max_results=max_results)
        results = wrapper.results(query, max_results=max_results)
        return {
            "results": [
                {
                    "title": r["title"],
                    "url": r["link"],
                    "content": r["snippet"],
                }
                for r in results
            ]
        }
    except Exception as e:
        return {"error": f"Search failed: {e}"}


def _permissions_from_yaml(raw) -> list:
    """Convert YAML permission dicts to FilesystemPermission rules."""
    from deepagents.middleware.filesystem import FilesystemPermission

    return [
        FilesystemPermission(
            operations=list(rule.get("operations") or []),
            paths=list(rule.get("paths") or []),
            mode=rule.get("mode", "allow"),
        )
        for rule in (raw or [])
    ]


def load_subagents(config_path: Path) -> list:
    """Load subagent definitions from YAML and wire up tools."""
    import yaml

    available_tools = {
        "web_search": web_search,
    }

    if not config_path.exists():
        return []

    with open(config_path) as f:
        config = yaml.safe_load(f)
        if config is None:
            return []

    subagents = []
    for name, spec in config.items():
        subagent = {
            "name": name,
            "description": spec["description"],
            "system_prompt": spec["system_prompt"],
        }
        if "model" in spec:
            subagent["model"] = spec["model"]
        if "tools" in spec:
            subagent["tools"] = [
                available_tools[t] for t in spec["tools"] if t in available_tools
            ]
        if "permissions" in spec:
            subagent["permissions"] = _permissions_from_yaml(spec["permissions"])
        if "interrupt_on" in spec:
            subagent["interrupt_on"] = spec["interrupt_on"]
        if "skills" in spec:
            subagent["skills"] = spec["skills"]
        subagents.append(subagent)

    return subagents
