#!/usr/bin/env python3
"""Run experiments: for each (spec, mode) build the app, score it with the hidden tests, save JSON.

Examples
  python evaluate.py --provider mock --mode all                       # offline self-test
  python evaluate.py --provider gemini --mode team --spec all         # real run (needs GEMINI_API_KEY)
  python evaluate.py --provider ollama --model qwen2.5-coder:7b --mode single_review --budget 10

Modes
  team            TL + DB + backend + frontend + coordinator
  team_no_coord   same, without the coordinator          (ablation, RQ2)
  team_fullstack  TL + DB + one full-stack dev + coord   (ablation: 2 devs vs 1)
  single          one agent, one call
  single_review   one agent, fixes its own work with the build report until clean / budget spent
Results are appended to <out>/results.jsonl and finished (spec, mode, seed) runs are skipped,
so an interrupted run (Colab disconnect, rate limit) simply resumes.
"""
import argparse
import json
import sys
import time
from pathlib import Path

from devteam.baselines import run_single
from devteam import llm as llm_module
from devteam.llm import LLM
from devteam.mock import MockLLM
from devteam.sandbox import Workspace, hidden_tests, smoke_check
from devteam.scoring import decomposition_score
from devteam.team import Trace, TeamConfig, run_team

ROOT = Path(__file__).parent
SPECS = ROOT / "specs"
MODES = ["team", "team_no_coord", "team_fullstack", "single", "single_review"]   # experiment 1 and 2 (the default grid)
# Experiment 3 (coordinator): the same team, a controlled frontend fault injected after the frontend is written.
#   team_fault_blind     fault, coordinator on, build report CANNOT see the fault (control)
#   team_fault_ic        fault, coordinator on, report has the frontend check
#   team_fault_ic_nocoord  fault, no coordinator, report has the frontend check
FAULT_MODES = {
    "team_fault_blind": dict(use_coordinator=True, integration_check=False, inject_fault=True),
    "team_fault_ic": dict(use_coordinator=True, integration_check=True, inject_fault=True),
    "team_fault_ic_nocoord": dict(use_coordinator=False, integration_check=True, inject_fault=True),
}
EXPERIMENTS = {"grid": MODES, "coordinator": list(FAULT_MODES)}


def load_specs(which):
    ids = sorted(p.name for p in SPECS.iterdir() if (p / "spec.json").exists())
    if which != "all":
        ids = [i for i in which.split(",") if i in ids]
    return [json.loads((SPECS / i / "spec.json").read_text()) for i in ids]


def make_llm(a):
    if a.provider.startswith("mock"):
        return MockLLM(a.provider.split(":", 1)[1] if ":" in a.provider else "perfect")
    llm = LLM.from_preset(a.provider, a.model, temperature=a.temperature, cache_dir=Path(a.cache),
                          timeout=a.timeout, backoff=a.backoff, min_interval=a.min_interval)
    if a.base_url:
        llm.base_url = a.base_url
    llm.send_seed = a.provider != "gemini"   # Gemini's OpenAI-compat endpoint: don't send `seed` (repeats then rely on natural sampling)
    return llm


def collect_meta(a, llm):
    """What you must report in the paper: exact model build, versions, settings. Appended per invocation."""
    import datetime
    import platform
    import urllib.request
    m = {"started_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
         "provider": a.provider, "model": getattr(llm, "model", None), "base_url": getattr(llm, "base_url", None),
         "temperature": a.temperature, "budget": a.budget, "max_rounds": a.max_rounds, "seeds": a.seeds,
         "modes": a.mode, "specs": a.spec, "python": platform.python_version(), "platform": platform.platform()}
    try:
        import flask
        from importlib.metadata import version
        m["flask"] = version("flask")
    except Exception:
        pass
    if a.provider == "ollama":
        root = llm.base_url.rsplit("/v1", 1)[0]
        try:
            m["ollama_version"] = json.load(urllib.request.urlopen(root + "/api/version", timeout=10)).get("version")
            for t in json.load(urllib.request.urlopen(root + "/api/tags", timeout=10)).get("models", []):
                if t.get("name") == llm.model or t.get("model") == llm.model:
                    m["model_digest"] = t.get("digest")
                    m["model_details"] = t.get("details")
        except Exception as e:
            m["ollama_meta_error"] = repr(e)[:120]
    return m


def done_keys(results_file):
    if not results_file.exists():
        return set()
    return {(r["spec"], r["mode"], r["seed"]) for r in map(json.loads, results_file.read_text().splitlines()) if r.get("finished")}


def run_one(base_llm, spec, mode, seed, budget, max_rounds, out):
    run_id = f"{spec['id']}__{mode}__s{seed}"
    run_dir = out / "runs" / run_id
    llm = base_llm.fresh(max_calls=budget, log_path=run_dir / "log.jsonl")
    if not isinstance(llm, MockLLM):
        llm.seed = 1000 + seed   # repeats differ by sampling seed at fixed temperature (also part of the cache key)
    ws = Workspace(run_dir / "workspace")
    trace = Trace()
    t0 = time.time()
    if mode.startswith("team"):   # team, team_*, team_fault_*
        if mode in FAULT_MODES:
            cfg = TeamConfig(max_rounds=max_rounds, **FAULT_MODES[mode])
        else:
            cfg = TeamConfig(use_coordinator=(mode != "team_no_coord"), fullstack=(mode == "team_fullstack"),
                             max_rounds=max_rounds)
        info = run_team(llm, spec, ws, cfg, trace)
    else:
        info = run_single(llm, spec, ws, review=(mode == "single_review"))
    plan = info.pop("plan", None)
    hidden = hidden_tests(ws, SPECS / spec["id"], spec["n_tests"])
    # Same yardstick for every mode: smoke-check the endpoints the SPEC requires (not the TL's own contract).
    required = {"endpoints": [{"method": m, "path": p} for m, p in (e.split(" ", 1) for e in spec["required_endpoints"])]}
    rep = smoke_check(ws, required, spec.get("examples")) if not ws.missing() else None
    final = smoke_check(ws, required, None, frontend_check=True) if not ws.missing() else None
    frontend_ok = final["frontend_ok"] if final else None    # does the page only use routes the backend has? (all modes)
    smoke_ok = bool(rep and rep["basic_ok"])            # builds and every required route answers
    examples_ok = bool(rep and rep["examples_ok"])      # the public happy-path example session replays cleanly
    (run_dir / "trace.json").write_text(json.dumps({"plan": plan, "events": trace.events}, indent=1))
    return {"spec": spec["id"], "difficulty": spec["difficulty"], "mode": mode, "seed": seed,
            "model": llm.model, "finished": True, "seconds": round(time.time() - t0, 1),
            "hidden_passed": hidden["passed"], "hidden_total": hidden["total"], "hidden_score": hidden["score"],
            "all_hidden_pass": hidden["passed"] == hidden["total"], "failed_tests": hidden["failed"],
            "builds_and_runs": smoke_ok, "examples_pass": examples_ok, "frontend_ok": frontend_ok,
            "usage": llm.usage.as_dict(),
            "decomposition": decomposition_score(plan, spec["required_endpoints"]) if plan else None,
            **info}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", default="mock", help="gemini | groq | openrouter | ollama | mock | mock:flaky")
    ap.add_argument("--model", default=None)
    ap.add_argument("--base-url", default=None, help="override the preset's endpoint (OpenAI-compatible, ending in /v1)")
    ap.add_argument("--mode", default="all", help="comma list, 'all' (= the 5-mode grid) or 'coordinator' (= the 3 fault modes); modes: "
                    + ",".join(MODES + list(FAULT_MODES)))
    ap.add_argument("--spec", default="all")
    ap.add_argument("--seeds", type=int, default=1, help="repeat each run this many times")
    ap.add_argument("--budget", type=int, default=15, help="max LLM calls per run (same for every mode)")
    ap.add_argument("--max-rounds", type=int, default=3)
    ap.add_argument("--temperature", type=float, default=0.2)
    ap.add_argument("--timeout", type=int, default=180, help="seconds per LLM request (use 600+ for local 14B models)")
    ap.add_argument("--backoff", type=float, default=4.0, help="first retry delay in seconds")
    ap.add_argument("--min-interval", type=float, default=0.0, help="minimum seconds between API requests (pace a free tier, e.g. 13 for 5 requests/minute)")
    ap.add_argument("--max-requests", type=int, default=None, help="stop cleanly after this many API requests (e.g. 18 for a 20-requests-per-day free tier); run the same command again next day, cached replies cost nothing")
    ap.add_argument("--cache", default=".cache/llm")
    ap.add_argument("--out", default="results")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    results_file = out / "results.jsonl"
    modes = MODES if a.mode == "all" else EXPERIMENTS.get(a.mode) or a.mode.split(",")
    llm_module.MAX_REQUESTS[0] = a.max_requests
    base = make_llm(a)
    if not isinstance(base, MockLLM):   # fail fast on a wrong model name / key instead of recording 36 empty runs
        try:
            base.fresh(max_calls=1).chat([{"role": "user", "content": "Reply with the single word OK."}], role="preflight")
        except Exception as e:
            sys.exit(f"PREFLIGHT FAILED: the model endpoint did not answer a test request.\n{e}\n"
                     "Nothing was run and nothing was saved. Check --model and the API key.")
    meta_file = out / "meta.json"
    sessions = json.loads(meta_file.read_text()) if meta_file.exists() else []
    sessions.append(collect_meta(a, base))
    meta_file.write_text(json.dumps(sessions, indent=1))
    finished = done_keys(results_file)
    for spec in load_specs(a.spec):
        for mode in modes:
            for seed in range(a.seeds):
                if (spec["id"], mode, seed) in finished:
                    print(f"skip   {spec['id']:8} {mode:15} seed {seed} (already done)")
                    continue
                r = run_one(base, spec, mode, seed, a.budget, a.max_rounds, out)
                err = r.get("error") or ""
                if err.startswith(("RuntimeError('HTTP ", "RuntimeError('LLM request failed", "RuntimeError('REQUEST CAP")):
                    # An API or network failure is not a result about the agents: do not save it as a finished run.
                    # Re-run the same command later; finished runs are skipped and cached replies are reused.
                    sys.exit(f"STOPPED: the API failed during {spec['id']}/{mode}/s{seed}; this run was NOT saved "
                             f"({len(finished)} earlier runs are kept).\n{err}")
                with open(results_file, "a") as f:
                    f.write(json.dumps(r) + "\n")
                print(f"done   {spec['id']:8} {mode:15} seed {seed}  hidden {r['hidden_passed']}/{r['hidden_total']}"
                      f"  calls {r['usage']['calls']}  rounds {r['rounds']}  {r['seconds']}s"
                      + (f"  ERROR {r['error']}" if r.get("error") else ""))


if __name__ == "__main__":
    main()
