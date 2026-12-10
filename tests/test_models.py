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


def test_discover_includes_default_and_aliases_and_strips_slash():
    specs = discover(ENV)
    assert set(specs) == {"deepseek-pro", "deepseek-flash"}
    assert specs[DEFAULT_ALIAS].model == "deepseek-ai/DeepSeek-V4-Pro-0813"
    assert specs["deepseek-flash"].base_url == "https://api.tokenfactory.us-north1.nebius.com/v1"
    assert specs["deepseek-flash"].api_key_env == "NEBIUS_API_KEY"


def test_discover_skips_incomplete_pairs():
    assert discover({"NEBIUS_MODEL": "m"}) == {}


def test_resolve_unknown_lists_valid_aliases():
    with pytest.raises(UnknownModelError) as exc:
        resolve("nope", ENV)
    assert "deepseek-pro" in str(exc.value) and "deepseek-flash" in str(exc.value)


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
