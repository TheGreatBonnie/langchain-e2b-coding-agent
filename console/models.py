"""Nebius model catalog: alias -> (model id, region-bound base URL).

Dependency-free by design so the TUI layer can import it without pulling in
langchain. The only LangChain construction point is runner.build_chat_model.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

DEFAULT_ALIAS = "deepseek-pro"
DEFAULT_API_KEY_ENV = "NEBIUS_API_KEY"

_ALIAS_ENV_PREFIX = {
    "deepseek-flash": "NEBIUS_DEEPSEEK_FLASH",
    "deepseek-flash-fast": "NEBIUS_DEEPSEEK_FLASH_FAST",
    "glm-flash": "NEBIUS_GLM_5_3_FLASH",
    "minimax-flash": "NEBIUS_MINIMAX_M3_1_FLASH",
}


@dataclass(frozen=True)
class ModelSpec:
    alias: str
    model: str
    base_url: str
    api_key_env: str = DEFAULT_API_KEY_ENV


@dataclass(frozen=True)
class ConnectionRecord:
    provider_id: str
    display_name: str
    kind: str            # "builtin" | "custom"
    base_url: str
    api_key: str


@dataclass
class ModelSelection:
    """Mutable holder shared by the TUI and the runner factory closure."""

    alias: str

    def set(self, alias: str) -> None:
        self.alias = alias


@dataclass
class ProjectSelection:
    """Mutable holder for the per-project upload selection (shared __main__/app)."""

    name: str | None = None
    locked: bool = False

    def set(self, name: str) -> None:
        self.name = name


class UnknownModelError(ValueError):
    pass


def region_of(base_url: str) -> str:
    host = base_url.split("//", 1)[-1].split("/", 1)[0]
    parts = host.split(".")
    if "nebius" not in parts:
        return "custom"
    ignored = {"api", "tokenfactory", "nebius", "com", "v1", "www"}
    for part in parts:
        if part and part not in ignored:
            return part
    return "custom"


def discover(env: Mapping[str, str]) -> dict[str, ModelSpec]:
    specs: dict[str, ModelSpec] = {}
    model, base = env.get("NEBIUS_MODEL"), env.get("NEBIUS_BASE_URL")
    if model and base:
        specs[DEFAULT_ALIAS] = ModelSpec(DEFAULT_ALIAS, model, base.rstrip("/"))
    for alias, prefix in _ALIAS_ENV_PREFIX.items():
        model, base = env.get(f"{prefix}_MODEL"), env.get(f"{prefix}_BASE_URL")
        if model and base:
            specs[alias] = ModelSpec(alias, model, base.rstrip("/"))
    return specs


def resolve(alias: str, env: Mapping[str, str]) -> ModelSpec:
    specs = discover(env)
    if alias not in specs:
        valid = ", ".join(sorted(specs)) or "(none configured — set NEBIUS_* in .env)"
        raise UnknownModelError(f"Unknown model '{alias}'. Choose one of: {valid}")
    return specs[alias]
