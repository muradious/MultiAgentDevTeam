"""Scores the TL's decomposition: does the plan cover everything the spec requires?"""
from __future__ import annotations

import re


def _norm(method: str, path: str) -> str:
    path = re.sub(r"<[^>]+>|\{[^}]+\}|:[A-Za-z_]+", "{}", path.strip())
    return f"{method.upper().strip()} {path.rstrip('/') or '/'}"


def decomposition_score(plan: dict | None, required: list[str]) -> dict:
    if not plan:
        return {"endpoint_coverage": 0.0, "owners_covered": 0.0, "n_tasks": 0}
    have = {_norm(e.get("method", ""), e.get("path", "")) for e in plan["contract"].get("endpoints", [])}
    want = {_norm(*r.split(" ", 1)) for r in required}
    owners = {t.get("owner") for t in plan.get("tasks", [])}
    return {
        "endpoint_coverage": len(want & have) / len(want) if want else 1.0,
        "owners_covered": len(owners & {"db", "backend", "frontend"}) / 3,
        "n_tasks": len(plan.get("tasks", [])),
    }
