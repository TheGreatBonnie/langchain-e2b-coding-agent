import pytest
from console.models import (
    DEFAULT_ALIAS, ModelSelection, ModelSpec, UnknownModelError, discover, region_of, resolve,
)

ENV = {
    "NEBIUS_API_KEY": "k",
    "NEBIUS_MODEL": "deepseek-ai/DeepSeek-V4-Pro-0813",
    "NEBIUS_BASE_URL": "https://api.tokenfactory.uk-south1.nebius.com/v1",
    "NEBIUS_DEEPSEEK_FLASH_MODEL": "deepseek-ai/DeepSeek-V4.1-Flash-1017",
    "NEBIUS_DEEPSEEK_FLASH_BASE_URL": "https://api.tokenfactory.us-north1.nebius.com/v1/",
}


def test_discover_env_pairs_and_key_alone_list_nothing():
    # Live-only listing: .env model/base pairs never produce rows by
    # themselves — Nebius models appear only after a /provider connect
    # populates the discovered cache.
    assert discover(ENV) == {}
    env_no_key = {k: v for k, v in ENV.items() if k != "NEBIUS_API_KEY"}
    assert discover(env_no_key) == {}


def test_discover_skips_incomplete_pairs():
    assert discover({"NEBIUS_MODEL": "m"}) == {}


def test_saved_connection_without_discovered_cache_lists_nothing():
    from console.models import ConnectionRecord
    conn = ConnectionRecord("nebius", "Nebius Token Factory", "builtin",
                            "https://api.tokenfactory.uk-south1.nebius.com/v1", "sk-saved")
    assert discover(ENV, connections=[conn]) == {}


def test_resolve_unknown_lists_valid_aliases():
    from console.models import ConnectionRecord
    conn = ConnectionRecord("openrouter", "OpenRouter", "builtin",
                            "https://openrouter.ai/api/v1", "k")
    with pytest.raises(UnknownModelError) as exc:
        resolve("nope", {}, connections=[conn],
                discovered={"openrouter": {"anthropic/claude-x": "https://openrouter.ai/api/v1"}})
    assert "openrouter/anthropic/claude-x" in str(exc.value)


def test_region_of_parses_tokenfactory_host():
    assert region_of("https://api.tokenfactory.eu-south1.nebius.com/v1") == "eu-south1"
    assert region_of("https://example.com/v1") == "custom"


def test_selection_holder_is_mutable():
    sel = ModelSelection("deepseek-pro")
    sel.set("glm-flash")
    assert sel.alias == "glm-flash"


def test_build_chat_model_uses_spec_without_network():
    from console.runner import build_chat_model
    spec = ModelSpec(alias="deepseek-pro", model="m-1", base_url="https://api.tokenfactory.uk-south1.nebius.com/v1")
    model = build_chat_model(spec, {"NEBIUS_API_KEY": "k"})
    assert model.model_name == "m-1"


def test_build_chat_model_rejects_missing_key():
    from console.runner import build_chat_model
    spec = ModelSpec(alias="x", model="m", base_url="https://h/v1")
    with pytest.raises(ValueError, match="NEBIUS_API_KEY"):
        build_chat_model(spec, {})


def test_discover_keys_are_refs():
    from console.models import ConnectionRecord
    conn = ConnectionRecord("nebius", "Nebius Token Factory", "builtin",
                            "https://api.tokenfactory.uk-south1.nebius.com/v1", "k")
    specs = discover({}, connections=[conn], discovered={"nebius": {
        "deepseek-ai/DeepSeek-V4.1-Flash-1017": "https://api.tokenfactory.us-north1.nebius.com/v1"}})
    assert set(specs) == {"nebius/deepseek-ai/DeepSeek-V4.1-Flash-1017"}
    assert specs["nebius/deepseek-ai/DeepSeek-V4.1-Flash-1017"].provider_id == "nebius"


def test_discover_merges_connections_and_discovered():
    from console.models import ConnectionRecord
    conn = ConnectionRecord("openrouter", "OpenRouter", "builtin",
                            "https://openrouter.ai/api/v1", "sk-or")
    specs = discover(ENV, connections=[conn],
                     discovered={"openrouter": {"anthropic/claude-x": "https://openrouter.ai/api/v1",
                                                "deepseek/deepseek-chat": "https://openrouter.ai/api/v1"}})
    assert specs["openrouter/anthropic/claude-x"].model == "anthropic/claude-x"
    assert specs["openrouter/anthropic/claude-x"].api_key == "sk-or"
    assert specs["openrouter/deepseek/deepseek-chat"].base_url == "https://openrouter.ai/api/v1"


def test_discovered_nebius_models_keep_their_region_base():
    from console.models import ConnectionRecord
    conn = ConnectionRecord("nebius", "Nebius Token Factory", "builtin",
                            "https://api.tokenfactory.uk-south1.nebius.com/v1", "k")
    specs = discover({}, connections=[conn], discovered={"nebius": {
        "deepseek-ai/DeepSeek-V4.1-Flash-1017": "https://api.tokenfactory.us-north1.nebius.com/v1",
        "zai-org/GLM-5.3-Flash": "https://api.tokenfactory.eu-south1.nebius.com/v1"}})
    assert specs["nebius/deepseek-ai/DeepSeek-V4.1-Flash-1017"].base_url.endswith("us-north1.nebius.com/v1")
    assert specs["nebius/zai-org/GLM-5.3-Flash"].base_url.endswith("eu-south1.nebius.com/v1")


def test_provider_endpoints_put_env_override_first():
    from console.models import PROVIDERS, provider_endpoints
    assert provider_endpoints("nebius", {}) == PROVIDERS["nebius"].endpoints
    eps = provider_endpoints("nebius", {"NEBIUS_BASE_URL": "https://custom.example/v1/"})
    assert eps[0] == "https://custom.example/v1" and len(eps) == 4


def test_resolve_accepts_discovered_ref_only():
    from console.models import ConnectionRecord
    conn = ConnectionRecord("nebius", "Nebius Token Factory", "builtin",
                            "https://api.tokenfactory.uk-south1.nebius.com/v1", "k")
    discovered = {"nebius": {
        "deepseek-ai/DeepSeek-V4-Pro-0813": "https://api.tokenfactory.uk-south1.nebius.com/v1"}}
    ref = "nebius/deepseek-ai/DeepSeek-V4-Pro-0813"
    assert resolve(ref, {}, connections=[conn], discovered=discovered).model \
        == "deepseek-ai/DeepSeek-V4-Pro-0813"
    with pytest.raises(UnknownModelError):
        resolve("deepseek-pro", {}, connections=[conn], discovered=discovered)


def test_build_chat_model_prefers_spec_key_over_env():
    from console.runner import build_chat_model
    spec = ModelSpec(alias="openrouter/x", model="x", base_url="https://h/v1",
                     api_key_env="OPENROUTER_API_KEY", provider_id="openrouter", api_key="sk-spec")
    model = build_chat_model(spec, {"OPENROUTER_API_KEY": "sk-env"})
    assert model.openai_api_key.get_secret_value() == "sk-spec"
