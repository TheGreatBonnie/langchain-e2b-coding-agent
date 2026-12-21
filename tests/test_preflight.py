from console.preflight import check_env, missing


def test_present_keys_pass():
    checks = check_env({"REQUESTY_API_KEY": "k", "REQUESTY_BASE_URL": "u", "E2B_API_KEY": "e"})
    assert all(c.ok for c in checks) and missing(checks) == []


def test_missing_key_flagged_with_remediation():
    checks = check_env({"REQUESTY_API_KEY": "k"})
    miss = missing(checks)
    assert "REQUESTY_BASE_URL" in miss and "E2B_API_KEY" in miss
    e2b = next(c for c in checks if c.label == "E2B_API_KEY")
    assert not e2b.ok and ".env" in e2b.detail


from console.preflight import check_models


def test_check_models_reports_catalog_and_key():
    # env key alone: key present, but catalog is live-only — pairs list nothing
    checks = check_models({"NEBIUS_API_KEY": "k", "NEBIUS_MODEL": "m", "NEBIUS_BASE_URL": "https://x/v1"})
    assert next(c for c in checks if c.label == "NEBIUS_API_KEY").ok
    assert not next(c for c in checks if c.label == "model catalog").ok
    # after a /provider connect (saved connection + discovered cache): catalog ok
    from console.models import ConnectionRecord
    conn = ConnectionRecord("nebius", "Nebius Token Factory", "builtin", "https://x/v1", "k")
    checks = check_models({}, connections=[conn],
                          discovered={"nebius": {"deepseek-pro": "https://x/v1"}})
    assert all(c.ok for c in checks)
    assert next(c for c in checks if c.label == "model catalog").detail.startswith("1 model")


def test_check_models_flags_empty_catalog_and_missing_key():
    checks = check_models({})
    assert set(missing(checks)) == {"NEBIUS_API_KEY", "model catalog"}
