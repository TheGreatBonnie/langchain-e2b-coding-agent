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
