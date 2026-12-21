"""Validate a provider connection + discover its models (OpenAI-compatible GET /models)."""
from __future__ import annotations

import json
import urllib.error
import urllib.request


class ProviderDiscoveryError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _default_opener(url, headers, timeout):
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - user-configured provider URL
        return resp.read()


def fetch_models(base_url, api_key, *, timeout=10.0, opener=None):
    url = base_url.rstrip("/") + "/models"
    headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
    open_ = opener or _default_opener
    try:
        raw = open_(url, headers, timeout)
    except urllib.error.HTTPError as exc:
        raise ProviderDiscoveryError(
            f"provider rejected the key (HTTP {exc.code}) at {url}", status=exc.code) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderDiscoveryError(f"could not reach {url}: {exc}") from exc
    try:
        payload = json.loads(raw.decode("utf-8", "replace"))
        ids = sorted({str(d["id"]) for d in payload["data"]})
    except Exception as exc:  # noqa: BLE001 - malformed upstream payload
        raise ProviderDiscoveryError(f"unexpected /models response from {url}") from exc
    if not ids:
        raise ProviderDiscoveryError(f"provider at {url} returned no models")
    return ids


def fetch_models_multi(endpoints, api_key, *, timeout=10.0, opener=None):
    """Try each endpoint; union model_id -> serving base (first wins).

    Raises the first endpoint's error only when every endpoint fails."""
    found: dict[str, str] = {}
    first_error: ProviderDiscoveryError | None = None
    for base in endpoints:
        try:
            ids = fetch_models(base, api_key, timeout=timeout, opener=opener)
        except ProviderDiscoveryError as exc:
            if first_error is None:
                first_error = exc
            continue
        for model_id in ids:
            found.setdefault(model_id, base.rstrip("/"))
    if not found:
        raise first_error or ProviderDiscoveryError("no endpoints configured")
    return found
