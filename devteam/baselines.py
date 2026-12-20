"""Single-agent baselines, run with the SAME model and (optionally) the same call budget.

single         : one call builds everything.
single_review  : one agent builds, then repeatedly fixes its own work using the same build
                 report the team gets, until the build is clean or the call budget runs out.
Using the full budget is what makes the team-vs-single comparison fair (RQ1).
"""
from __future__ import annotations

from . import prompts as P
from .llm import LLM, BudgetExceeded
from .parsing import render_files
from .sandbox import Workspace, format_report, smoke_check
from .team import ask, get_files, spec_header

ALL = ["db/schema.sql", "app.py", "static/index.html"]


def run_single(llm: LLM, spec: dict, ws: Workspace, review: bool, contract: dict | None = None) -> dict:
    info = {"rounds": 0, "plan": None, "budget_exhausted": False, "error": None, "accepted": False,
            "rubber_stamp_overrides": 0, "unsupported_revisions": 0}
    head = spec_header(spec)
    files: dict[str, str] = {}
    try:
        files.update(get_files(llm, P.SINGLE, head, "single", ALL))
        ws.write(files)
        if review:
            # No TL contract exists for a single agent; derive minimal endpoints from the spec for the smoke check.
            contract = contract or {"endpoints": [
                {"method": m, "path": p} for m, p in (e.split(" ", 1) for e in spec["required_endpoints"])]}
            while True:
                info["rounds"] += 1
                rep = smoke_check(ws, contract, spec.get("examples"))
                if rep["ok"]:
                    info["accepted"] = True
                    break
                user = (f"{head}\nCURRENT FILES:\n{render_files(files)}\n\nBUILD REPORT:\n{format_report(rep)}\n"
                        "REVISION FEEDBACK: fix everything the build report shows.\n")
                files.update(get_files(llm, P.SINGLE_FIX, user, "single_fix", ALL, retries=0))
                ws.write(files)
    except BudgetExceeded:
        info["budget_exhausted"] = True
    except Exception as e:
        info["error"] = repr(e)[:300]
    ws.write(files)
    return info
