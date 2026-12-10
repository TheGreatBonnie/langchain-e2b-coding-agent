"""Environment/sandbox readiness checks for the welcome screen."""
from __future__ import annotations
from collections.abc import Mapping
from dataclasses import dataclass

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
