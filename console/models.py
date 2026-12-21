"""Nebius model catalog: alias -> (model id, region-bound base URL).

Dependency-free by design so the TUI layer can import it without pulling in
langchain. The only LangChain construction point is runner.build_chat_model.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

DEFAULT_ALIAS = "nebius/deepseek-pro"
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
    provider_id: str = "nebius"
    api_key: str | None = None


@dataclass(frozen=True)
class ConnectionRecord:
    provider_id: str
    display_name: str
    kind: str            # "builtin" | "custom"
    base_url: str
    api_key: str


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    name: str
    endpoints: tuple[str, ...]   # primary first; discovery tries in order
    env_keys: tuple[str, ...]


PROVIDERS: dict[str, ProviderSpec] = {
    "nebius": ProviderSpec("nebius", "Nebius Token Factory", (
        "https://api.tokenfactory.uk-south1.nebius.com/v1",
        "https://api.tokenfactory.us-north1.nebius.com/v1",
        "https://api.tokenfactory.eu-south1.nebius.com/v1",
    ), ("NEBIUS_API_KEY",)),
    "openrouter": ProviderSpec("openrouter", "OpenRouter",
                               ("https://openrouter.ai/api/v1",),
                               ("OPENROUTER_API_KEY",)),
    "openai": ProviderSpec("openai", "OpenAI",
                           ("https://api.openai.com/v1",),
                           ("OPENAI_API_KEY",)),
}


def provider_endpoints(provider_id: str, env) -> tuple[str, ...]:
    eps = PROVIDERS[provider_id].endpoints
    if provider_id == "nebius":
        override = (env.get("NEBIUS_BASE_URL") or "").strip().rstrip("/")
        if override and override not in eps:
            return (override, *eps)
    return eps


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


def discover(env: Mapping[str, str], connections=(), discovered=None) -> dict[str, ModelSpec]:
    specs: dict[str, ModelSpec] = {}
    # No key, no Nebius rows: curated env aliases are only available when a
    # Nebius credential exists — the env key or a saved /provider connection.
    saved_nebius_key = next(
        (c.api_key for c in connections if c.provider_id == "nebius" and c.api_key), None)
    has_nebius_key = bool(env.get("NEBIUS_API_KEY")) or saved_nebius_key is not None
    if has_nebius_key:
        model, base = env.get("NEBIUS_MODEL"), env.get("NEBIUS_BASE_URL")
        if model and base:
            specs[DEFAULT_ALIAS] = ModelSpec(DEFAULT_ALIAS, model, base.rstrip("/"),
                                             api_key=saved_nebius_key)
        for alias, prefix in _ALIAS_ENV_PREFIX.items():
            model, base = env.get(f"{prefix}_MODEL"), env.get(f"{prefix}_BASE_URL")
            if model and base:
                ref = f"nebius/{alias}"
                specs[ref] = ModelSpec(ref, model, base.rstrip("/"),
                                       api_key=saved_nebius_key)
    discovered = discovered or {}
    for conn in connections:
        builtin = PROVIDERS.get(conn.provider_id)
        env_key = builtin.env_keys[0] if builtin else ""
        for model_id, base_url in discovered.get(conn.provider_id, {}).items():
            ref = f"{conn.provider_id}/{model_id}"
            if ref in specs:  # curated wins (Nebius region bases)
                continue
            specs[ref] = ModelSpec(ref, model_id, base_url.rstrip("/"),
                                   api_key_env=env_key, provider_id=conn.provider_id,
                                   api_key=conn.api_key)
    return specs


def resolve(alias: str, env: Mapping[str, str], connections=(), discovered=None) -> ModelSpec:
    specs = discover(env, connections, discovered)
    ref = alias if "/" in alias else f"nebius/{alias}"
    if ref not in specs:
        valid = ", ".join(sorted(specs)) or "(none configured — set NEBIUS_* in .env or run /provider)"
        raise UnknownModelError(f"Unknown model '{alias}'. Choose one of: {valid}")
    return specs[ref]
