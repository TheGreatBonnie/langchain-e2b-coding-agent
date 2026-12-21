import json
import urllib.error

import pytest

from console.connections import ProviderDiscoveryError, fetch_models


def _opener(payload, seen=None):
    def open_(url, headers, timeout):
        if seen is not None:
            seen.update(url=url, headers=headers, timeout=timeout)
        return json.dumps(payload).encode()
    return open_


def test_fetch_models_parses_openai_shape_and_sends_bearer():
    seen = {}
    ids = fetch_models("https://openrouter.ai/api/v1/", "sk-secret",
                       opener=_opener({"data": [{"id": "b"}, {"id": "a"}, {"id": "a"}]}, seen))
    assert ids == ["a", "b"]
    assert seen["url"] == "https://openrouter.ai/api/v1/models"
    assert seen["headers"]["Authorization"] == "Bearer sk-secret"


def test_fetch_models_http_error_hides_key():
    def boom(url, headers, timeout):
        raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)
    with pytest.raises(ProviderDiscoveryError) as exc:
        fetch_models("https://h/v1", "sk-secret", opener=boom)
    assert exc.value.status == 401 and "sk-secret" not in str(exc.value)


def test_fetch_models_rejects_empty_and_malformed():
    with pytest.raises(ProviderDiscoveryError):
        fetch_models("https://h/v1", "k", opener=_opener({"data": []}))
    with pytest.raises(ProviderDiscoveryError):
        fetch_models("https://h/v1", "k", opener=lambda u, h, t: b"not json")


def test_fetch_models_multi_unions_regions_and_tolerates_partial_failure():
    from console.connections import fetch_models_multi

    def by_region(url, headers, timeout):
        if "eu-south1" in url:
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)
        region = "uk-south1" if "uk-south1" in url else "us-north1"
        payload = {"uk-south1": ["shared", "uk-only"],
                   "us-north1": ["shared", "us-only"]}[region]
        return json.dumps({"data": [{"id": m} for m in payload]}).encode()

    found = fetch_models_multi(
        ["https://api.tokenfactory.uk-south1.nebius.com/v1",
         "https://api.tokenfactory.us-north1.nebius.com/v1",
         "https://api.tokenfactory.eu-south1.nebius.com/v1"],
        "k", opener=by_region)
    assert found == {
        "shared": "https://api.tokenfactory.uk-south1.nebius.com/v1",  # first wins
        "uk-only": "https://api.tokenfactory.uk-south1.nebius.com/v1",
        "us-only": "https://api.tokenfactory.us-north1.nebius.com/v1",
    }


def test_fetch_models_multi_all_fail_raises_first_error():
    from console.connections import fetch_models_multi

    def boom(url, headers, timeout):
        raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)

    with pytest.raises(ProviderDiscoveryError) as exc:
        fetch_models_multi(["https://a/v1", "https://b/v1"], "k", opener=boom)
    assert exc.value.status == 401 and "https://a/v1" in str(exc.value)
