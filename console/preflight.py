"""Environment/sandbox readiness checks for the welcome screen."""
from __future__ import annotations
from collections.abc import Mapping
from dataclasses import dataclass

from console.models import discover

REQUIRED = ["REQUESTY_API_KEY", "REQUESTY_BASE_URL", "E2B_API_KEY"]


@dataclass(frozen=True)
class Check:
    label: str
    ok: bool
    detail: str


def check_env(env: Mapping[str, str]) -> list[Check]:
    checks: list[Check] = []
    for key in REQUIRED:
        ok = bool(env.get(key))
        detail = "present" if ok else f"missing — set {key} in .env (see .env.example)"
        checks.append(Check(label=key, ok=ok, detail=detail))
    return checks


def missing(checks: list[Check]) -> list[str]:
    return [c.label for c in checks if not c.ok]


def check_models(env: Mapping[str, str]) -> list[Check]:
    """Validate Nebius credentials and that at least one model pair is configured."""
    checks: list[Check] = []
    key_ok = bool(env.get("NEBIUS_API_KEY"))
    checks.append(Check("NEBIUS_API_KEY", key_ok,
                        "present" if key_ok else "missing — set NEBIUS_API_KEY in .env"))
    specs = discover(env)
    detail = (f"{len(specs)} model(s): {', '.join(sorted(specs))}"
              if specs else "no NEBIUS_*_MODEL/_BASE_URL pairs found")
    checks.append(Check("model catalog", bool(specs), detail))
    return checks
