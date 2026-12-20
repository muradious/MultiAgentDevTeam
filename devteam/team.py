"""TL-coordinated multi-agent dev team.

Flow:  TL plan -> DB dev -> backend dev + frontend dev (or one full-stack dev)
       -> [coordinator integrates] -> real build/smoke run -> TL review -> revise (capped rounds)
The hidden acceptance tests are never part of this loop; they only score the final result.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from . import prompts as P
from .examples import render_examples
from .llm import LLM, BudgetExceeded
from .parsing import parse_files, parse_json, render_files
from .sandbox import Workspace, format_report, smoke_check


@dataclass
class TeamConfig:
    use_coordinator: bool = True
    fullstack: bool = False      # one full-stack dev instead of backend + frontend
    max_rounds: int = 3          # cap on TL-review/revise rounds (prevents infinite loops)
    json_retries: int = 2
    # Coordinator experiment (opt-in; the original grid leaves both False so its prompts and results are unchanged):
    integration_check: bool = False   # the build report also checks that the frontend only uses routes the backend has
    inject_fault: bool = False        # after the frontend is written, break one API path (a controlled integration fault)


@dataclass
class Trace:
    events: list = field(default_factory=list)

    def add(self, kind, **kw):
        self.events.append({"kind": kind, **kw})


_FAULT = re.compile(r"""(['"`])/api/""")


def inject_frontend_fault(files: dict) -> bool:
    """Deterministic integration fault: the first '/api/...' string in the page becomes '/api/v2/...'."""
    html = files.get("static/index.html", "")
    broken, n = _FAULT.subn(lambda m: m.group(1) + "/api/v2/", html, count=1)
    if n:
        files["static/index.html"] = broken
    return bool(n)


def spec_header(spec: dict) -> str:
    ex = ("\n" + render_examples(spec["examples"]) + "\n") if spec.get("examples") else ""
    return f"SPEC_ID: {spec['id']}\n\nPROJECT DESCRIPTION:\n{spec['description']}\n{ex}"


def ask(llm: LLM, system: str, user: str, role: str) -> str:
    return llm.chat([{"role": "system", "content": system}, {"role": "user", "content": user}], role=role)


def ask_json(llm, system, user, role, validate, retries):
    err = ""
    for _ in range(retries + 1):
        text = ask(llm, system, user + (f"\n\nYour previous reply was invalid ({err}). Reply with ONE valid JSON object only." if err else ""), role)
        try:
            obj = parse_json(text)
            validate(obj)
            return obj
        except Exception as e:  # malformed JSON / wrong shape: retry (small models need this)
            err = str(e)[:120]
    raise ValueError(f"{role}: no valid JSON after {retries + 1} attempts ({err})")


def _validate_plan(o):
    assert isinstance(o["contract"]["endpoints"], list) and o["contract"]["endpoints"], "contract.endpoints empty"
    assert isinstance(o["contract"].get("tables", []), list)
    assert isinstance(o["tasks"], list) and o["tasks"], "tasks empty"


def _validate_review(o):
    assert o["decision"] in ("accept", "revise")
    assert isinstance(o.get("feedback", {}), dict)


def _fb_text(v):
    """Feedback values should be strings, but small models sometimes send lists or dicts: flatten them."""
    if isinstance(v, str) or v is None:
        return v
    if isinstance(v, (list, tuple)):
        return "\n".join(_fb_text(x) or "" for x in v).strip()
    if isinstance(v, dict):
        return "\n".join(f"{k}: {_fb_text(x)}" for k, x in v.items()).strip()
    return str(v)


def get_files(llm, system, user, role, want, retries=1):
    """Ask for files; retry once if the expected ones are missing."""
    got = {}
    for i in range(retries + 1):
        extra = "" if i == 0 else f"\n\nYour previous reply did not contain these files in the required format: {want}. Output them now."
        got = parse_files(ask(llm, system, user + extra, role))
        if all(w in got for w in want):
            break
    return got


def run_team(llm: LLM, spec: dict, ws: Workspace, cfg: TeamConfig, trace: Trace) -> dict:
    """Returns run info; files are left in `ws`. Never raises on model failure: records it."""
    info = {"rounds": 0, "plan": None, "rubber_stamp_overrides": 0, "unsupported_revisions": 0,
            "budget_exhausted": False, "fault_injected": False,
            "error": None, "accepted": False}
    head = spec_header(spec)
    ex = spec.get("examples")
    try:
        plan = ask_json(llm, P.TL, head, "tl", _validate_plan, cfg.json_retries)
        info["plan"] = plan
        contract = plan["contract"]
        trace.add("plan", plan=plan)
        ctext = json.dumps(contract, indent=1)
        base = f"{head}\nCONTRACT:\n{ctext}\n\nTASKS:\n{json.dumps(plan['tasks'], indent=1)}\n"

        files: dict[str, str] = {}
        files.update(get_files(llm, P.DB, base, "db", ["db/schema.sql"]))
        ctx = base + f"\nCURRENT db/schema.sql:\n{files.get('db/schema.sql', '(missing)')}\n"
        if cfg.fullstack:
            files.update(get_files(llm, P.FULLSTACK, ctx, "fullstack", ["app.py", "static/index.html"]))
        else:
            files.update(get_files(llm, P.BACKEND, ctx, "backend", ["app.py"]))
            files.update(get_files(llm, P.FRONTEND, ctx, "frontend", ["static/index.html"]))

        if cfg.inject_fault:
            info["fault_injected"] = inject_frontend_fault(files)
            trace.add("fault", injected=info["fault_injected"])

        for rnd in range(1, cfg.max_rounds + 1):
            info["rounds"] = rnd
            ws.write(files)
            rep = smoke_check(ws, contract, ex, cfg.integration_check)
            trace.add("build", round=rnd, ok=rep["ok"], report=format_report(rep))

            if cfg.use_coordinator:
                coord_user = (f"{base}\nCURRENT FILES:\n{render_files(files)}\n\nBUILD REPORT:\n{format_report(rep)}\n")
                reply = ask(llm, P.COORDINATOR, coord_user, "coordinator")
                if "NO CHANGES" not in reply:
                    changed = parse_files(reply)
                    if changed:
                        files.update(changed)
                        ws.write(files)
                        rep = smoke_check(ws, contract, ex, cfg.integration_check)  # rebuild is free (no LLM call)
                        trace.add("coordinated", round=rnd, changed=sorted(changed), ok=rep["ok"],
                                  report=format_report(rep))

            review_user = f"CONTRACT:\n{ctext}\n\nBUILD REPORT:\n{format_report(rep)}\n"
            review = ask_json(llm, P.TL_REVIEW, review_user, "tl_review", _validate_review, cfg.json_retries)
            decision, fb = review["decision"], review.get("feedback", {})
            fb = {k: _fb_text(v) for k, v in fb.items()}
            trace.add("review", round=rnd, decision=decision, feedback=fb, smoke_ok=rep["ok"])

            if decision == "accept" and rep["ok"]:
                info["accepted"] = True
                break
            if decision == "revise" and rep["ok"]:
                info["unsupported_revisions"] += 1       # TL asked for changes although the build report is clean
            if decision == "accept" and not rep["ok"]:
                info["rubber_stamp_overrides"] += 1      # TL approved a broken build: logged for failure analysis
                fb = {"backend": "Build report shows problems:\n" + format_report(rep)}
            if rnd == cfg.max_rounds:
                break

            report_txt = format_report(rep)
            cur = f"{base}\nCURRENT FILES:\n{render_files(files)}\n"
            if not any(fb.get(k) for k in ("db", "backend", "frontend")):
                fb = {"backend": "Fix the problems in this build report:\n" + report_txt}
            if fb.get("db"):
                files.update(get_files(llm, P.DB, cur + f"\nREVISION FEEDBACK:\n{fb['db']}\n", "db", ["db/schema.sql"]))
            cur = f"{base}\nCURRENT FILES:\n{render_files(files)}\n"
            if cfg.fullstack:
                msg = "\n".join(x for x in (fb.get("backend"), fb.get("frontend")) if x)
                if msg:
                    files.update(get_files(llm, P.FULLSTACK, cur + f"\nREVISION FEEDBACK:\n{msg}\n", "fullstack", ["app.py", "static/index.html"]))
            else:
                if fb.get("backend"):
                    files.update(get_files(llm, P.BACKEND, cur + f"\nREVISION FEEDBACK:\n{fb['backend']}\n", "backend", ["app.py"]))
                if fb.get("frontend"):
                    files.update(get_files(llm, P.FRONTEND, cur + f"\nREVISION FEEDBACK:\n{fb['frontend']}\n", "frontend", ["static/index.html"]))
        ws.write(files)
    except BudgetExceeded:
        info["budget_exhausted"] = True
        ws.write(files)
    except Exception as e:  # keep the run result; failures are data, not crashes
        info["error"] = repr(e)[:300]
        try:
            ws.write(files)
        except Exception:
            pass
    return info
