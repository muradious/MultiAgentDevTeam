"""Framework tests (no network): run with `pytest tests/`."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from devteam.llm import BudgetExceeded
from devteam.mock import MockLLM
from devteam.parsing import parse_files, parse_json, render_files
from devteam.sandbox import Workspace, format_report, hidden_tests, smoke_check
from devteam.scoring import decomposition_score
from devteam.team import TeamConfig, Trace, run_team

ROOT = Path(__file__).resolve().parent.parent


def spec(i):
    return json.loads((ROOT / "specs" / i / "spec.json").read_text())


def test_parse_files_roundtrip_and_safety():
    text = "chatter\n=== FILE: app.py ===\n```python\nprint(1)\n```\n=== END FILE ===\n=== FILE: ../evil.py ===\nx\n=== END FILE ==="
    files = parse_files(text)
    assert files == {"app.py": "print(1)\n"}          # fences stripped, path traversal dropped
    assert parse_files(render_files(files)) == files


def test_parse_json_with_fence_and_chatter():
    assert parse_json('Sure!\n```json\n{"a": 1}\n```\nthanks') == {"a": 1}
    with pytest.raises(ValueError):
        parse_json("no json here")


def test_budget_is_enforced():
    llm = MockLLM("perfect", max_calls=2)
    msgs = [{"role": "system", "content": "ROLE: db"}, {"role": "user", "content": "SPEC_ID: todo"}]
    llm.chat(msgs)
    llm.chat(msgs)
    with pytest.raises(BudgetExceeded):
        llm.chat(msgs)


@pytest.mark.parametrize("spec_id", ["todo", "library", "blog", "inventory", "booking", "shop", "ledger", "scheduler"])
def test_reference_solutions_pass_hidden_tests(spec_id):
    s = spec(spec_id)
    ws = Workspace()
    root = ROOT / "specs" / spec_id / "reference"
    ws.write({str(p.relative_to(root)): p.read_text() for p in root.rglob("*")
              if p.is_file() and p.suffix in (".py", ".sql", ".html") and "__pycache__" not in p.parts})
    res = hidden_tests(ws, ROOT / "specs" / spec_id, s["n_tests"])
    assert res["passed"] == res["total"] == s["n_tests"]


def test_broken_app_scores_zero_and_smoke_detects_it():
    ws = Workspace()
    ws.write({"db/schema.sql": "CREATE TABLE t(id INTEGER);", "static/index.html": "<html></html>",
              "app.py": "from flask import Flask\napp = Flask(__name__)\n@app.get('/api/todos')\ndef x():\n    return undefined_name\n"})
    rep = smoke_check(ws, {"endpoints": [{"method": "GET", "path": "/api/todos"}]})
    assert not rep["ok"] and not rep["basic_ok"]
    note = rep["endpoints"][0]["note"]
    assert "NameError" in note and "app.py line 5" in note and "undefined_name" in note   # developer-log style detail
    assert hidden_tests(ws, ROOT / "specs" / "todo", 13)["passed"] < 13


def test_team_repairs_flaky_bug_within_rounds():
    llm = MockLLM("flaky", max_calls=20)
    ws, trace = Workspace(), Trace()
    info = run_team(llm, spec("todo"), ws, TeamConfig(max_rounds=3), trace)
    assert info["accepted"] and info["rounds"] == 2
    assert [e["decision"] for e in trace.events if e["kind"] == "review"] == ["revise", "accept"]


def test_team_stops_at_round_cap():
    class AlwaysBroken(MockLLM):      # never fixes anything -> loop must be capped, not infinite
        def _answer(self, role, spec_id, ref, revised, failing):
            return super()._answer(role, spec_id, ref, False, failing)
    llm = AlwaysBroken("flaky", max_calls=50)
    info = run_team(llm, spec("todo"), Workspace(), TeamConfig(max_rounds=2), Trace())
    assert not info["accepted"] and info["rounds"] == 2


def test_team_respects_call_budget():
    llm = MockLLM("perfect", max_calls=3)
    info = run_team(llm, spec("todo"), Workspace(), TeamConfig(), Trace())
    assert info["budget_exhausted"] and llm.usage.calls == 3


def test_decomposition_score():
    plan = json.loads((ROOT / "specs/todo/reference_plan.json").read_text())
    full = decomposition_score(plan, spec("todo")["required_endpoints"])
    assert full["endpoint_coverage"] == 1.0 and full["owners_covered"] == 1.0
    plan["contract"]["endpoints"].pop()                      # TL forgot DELETE
    assert decomposition_score(plan, spec("todo")["required_endpoints"])["endpoint_coverage"] == 0.75


def test_evaluate_cli_and_resume(tmp_path):
    cmd = [sys.executable, str(ROOT / "evaluate.py"), "--provider", "mock", "--mode", "single",
           "--spec", "todo", "--out", str(tmp_path)]
    first = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT).stdout
    second = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT).stdout
    assert "done" in first and "13/13" in first
    assert "skip" in second                                   # finished runs are not repeated
    assert len((tmp_path / "results.jsonl").read_text().splitlines()) == 1


# ---- example-session replay (the fix for the weak feedback signal seen in the first real Colab run) ----

FIXTURE = ROOT / "tests" / "fixtures" / "colab_todo_single"


def load_fixture():
    ws = Workspace()
    ws.write({str(p.relative_to(FIXTURE)): p.read_text() for p in FIXTURE.rglob("*")
              if p.is_file() and "__pycache__" not in p.parts})
    return ws


def test_real_colab_failure_old_check_passed_new_check_fails():
    """The actual app qwen2.5-coder:14b wrote on Colab: valid POST crashes (conn.lastrowid)."""
    s = spec("todo")
    ws = load_fixture()
    required = {"endpoints": [{"method": m, "path": p} for m, p in (e.split(" ", 1) for e in s["required_endpoints"])]}
    old_style = smoke_check(ws, required)                      # no examples = the old, weak check
    assert old_style["ok"], "the weak check misses this bug (that is the point of the regression test)"
    new = smoke_check(ws, required, s["examples"])
    assert new["basic_ok"] and new["examples_ok"] is False and not new["ok"]
    report = format_report(new)
    assert "lastrowid" in report and "app.py line 32" in report and "step 1 POST /api/todos" in report
    assert "skipped" in report                                  # later steps depend on the failed create
    assert hidden_tests(ws, ROOT / "specs" / "todo", 13)["passed"] == 7   # matches what was measured on Colab


@pytest.mark.parametrize("spec_id", ["todo", "library", "blog", "inventory", "booking", "shop", "ledger", "scheduler"])
def test_reference_solutions_pass_example_session(spec_id):
    s = spec(spec_id)
    ws = Workspace()
    root = ROOT / "specs" / spec_id / "reference"
    ws.write({str(p.relative_to(root)): p.read_text() for p in root.rglob("*")
              if p.is_file() and p.suffix in (".py", ".sql", ".html") and "__pycache__" not in p.parts})
    plan = json.loads((ROOT / "specs" / spec_id / "reference_plan.json").read_text())
    rep = smoke_check(ws, plan["contract"], s["examples"])
    assert rep["ok"] and rep["examples_ok"] is True, format_report(rep)


def test_team_repairs_subtle_bug_that_only_the_replay_can_see():
    llm = MockLLM("subtle", max_calls=20)
    trace = Trace()
    info = run_team(llm, spec("todo"), Workspace(), TeamConfig(max_rounds=3), trace)
    assert info["accepted"] and info["rounds"] == 2 and info["unsupported_revisions"] == 0
    builds = [e for e in trace.events if e["kind"] == "build"]
    assert "lastrowid" in builds[0]["report"] and "FAILED" in builds[0]["report"] and not builds[0]["ok"]
    assert builds[1]["ok"]


def test_single_review_repairs_subtle_bug():
    from devteam.baselines import run_single
    info = run_single(MockLLM("subtle", max_calls=10), spec("todo"), Workspace(), review=True)
    assert info["accepted"] and info["rounds"] == 2


def test_unsupported_revisions_are_counted():
    class OverEager(MockLLM):          # a TL that always asks for changes, whatever the report says
        def _answer(self, role, spec_id, ref, revised, failing):
            if role == "tl_review":
                return json.dumps({"decision": "revise", "feedback": {"backend": "make it better"}})
            return super()._answer(role, spec_id, ref, revised, failing)
    info = run_team(OverEager("perfect", max_calls=40), spec("todo"), Workspace(), TeamConfig(max_rounds=2), Trace())
    assert info["unsupported_revisions"] == 2 and not info["accepted"]


def test_examples_are_shown_to_agents_but_hidden_tests_never_leak(tmp_path):
    from devteam.team import spec_header
    assert "EXAMPLE SESSION" in spec_header(spec("todo")) and "POST /api/todos" in spec_header(spec("todo"))
    log = tmp_path / "log.jsonl"
    run_team(MockLLM("subtle", max_calls=20, log_path=log), spec("todo"), Workspace(), TeamConfig(), Trace())
    text = log.read_text()
    import re
    names = re.findall(r"def (test_\w+)", (ROOT / "specs/todo/tests/test_hidden.py").read_text())
    assert names and not [n for n in names if n in text], "a hidden test name appeared in an agent prompt"
    assert "test_hidden" not in text


def test_rewriting_code_in_same_second_is_not_shadowed_by_stale_bytecode():
    ws = Workspace()
    base = {"db/schema.sql": "CREATE TABLE t(id INTEGER);", "static/index.html": "<html></html>"}
    app = "from flask import Flask\napp = Flask(__name__)\n@app.get('/api/x')\ndef x():\n    return {'v': %d}\n"
    ep = {"endpoints": [{"method": "GET", "path": "/api/x"}]}
    ex = [{"method": "GET", "path": "/api/x", "expect_status": 200, "expect_json": {"v": 2}}]
    ws.write({**base, "app.py": app % 1})
    assert smoke_check(ws, ep, ex)["examples_ok"] is False           # v=1 is wrong
    ws.write({**base, "app.py": app % 2})                              # same size, rewritten immediately
    assert smoke_check(ws, ep, ex)["examples_ok"] is True


def test_non_string_tl_feedback_does_not_crash_fullstack():
    """Real Colab run: TL sent feedback as a list of dicts -> TypeError in the fullstack join (4 of 30 runs)."""
    class ListFeedback(MockLLM):
        def _answer(self, role, spec_id, ref, revised, failing):
            if role == "tl_review" and not revised and failing:
                return json.dumps({"decision": "revise", "feedback": {
                    "backend": [{"issue": "fix lastrowid", "file": "app.py"}], "frontend": ["ok"], "db": ""}})
            return super()._answer(role, spec_id, ref, revised, failing)
    info = run_team(ListFeedback("subtle", max_calls=30), spec("todo"), Workspace(), TeamConfig(fullstack=True, max_rounds=3), Trace())
    assert info["error"] is None


def test_unclosed_code_fence_is_stripped():
    """Real Qwen replies: ```python opened, never closed -> SyntaxError on line 1 and a 0/N score."""
    text = "=== FILE: app.py ===\n```python\nprint(1)\n=== END FILE ==="
    assert parse_files(text) == {"app.py": "print(1)\n"}
    text2 = "=== FILE: app.py ===\nprint(1)\n```\n=== END FILE ==="
    assert parse_files(text2) == {"app.py": "print(1)\n"}
    assert parse_files("=== FILE: app.py ===\nx = '```'\n=== END FILE ===") == {"app.py": "x = '```'\n"}


# ---- experiment 3: coordinator, controlled frontend fault + integration check ----

def test_frontend_check_flags_a_path_the_backend_does_not_have():
    from devteam.team import inject_frontend_fault
    root = ROOT / "specs" / "library" / "reference"
    files = {str(p.relative_to(root)): p.read_text() for p in root.rglob("*")
             if p.is_file() and p.suffix in (".py", ".sql", ".html") and "__pycache__" not in p.parts}
    s = spec("library")
    required = {"endpoints": [{"method": m, "path": p} for m, p in (e.split(" ", 1) for e in s["required_endpoints"])]}
    ws = Workspace()
    ws.write(files)
    clean = smoke_check(ws, required, s["examples"], frontend_check=True)
    assert clean["ok"] and clean["frontend_ok"] is True, format_report(clean)   # concatenated paths like '/api/loans/' + id are fine
    assert inject_frontend_fault(files)
    ws.write(files)
    broken = smoke_check(ws, required, s["examples"], frontend_check=True)
    assert broken["frontend_ok"] is False and not broken["ok"]
    assert "PROBLEM: static/index.html refers to /api/v2/books" in format_report(broken)
    # the original check (flag off) cannot see it: the report is unchanged for the first experiment
    assert smoke_check(ws, required, s["examples"])["ok"] and "FRONTEND CHECK" not in format_report(smoke_check(ws, required, s["examples"]))


def test_coordinator_experiment_modes_with_mock(tmp_path):
    cmd = [sys.executable, str(ROOT / "evaluate.py"), "--provider", "mock", "--mode", "coordinator",
           "--spec", "todo", "--out", str(tmp_path)]
    out = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    rows = {json.loads(l)["mode"]: json.loads(l) for l in (tmp_path / "results.jsonl").read_text().splitlines()}
    blind, ic, nocoord = rows["team_fault_blind"], rows["team_fault_ic"], rows["team_fault_ic_nocoord"]
    assert all(r["fault_injected"] for r in rows.values())
    assert blind["frontend_ok"] is False                         # the report cannot see the fault, so nobody fixes it
    assert ic["frontend_ok"] is True and ic["rounds"] == 1       # the coordinator repairs it inside the first round
    assert nocoord["frontend_ok"] is True and nocoord["rounds"] == 2   # without it: a TL review round plus a frontend dev call
    assert ic["usage"]["calls"] < nocoord["usage"]["calls"]


def test_original_grid_prompts_are_unchanged_by_the_new_options():
    """Experiment 1 must stay comparable: with the new flags off, the build report has no new section."""
    cfg = TeamConfig()
    assert cfg.integration_check is False and cfg.inject_fault is False


def test_empty_body_404_is_not_reported_as_missing_route():
    """Regression (blog single_review): `return '', 404` for an unknown id is a valid app-level
    answer; only Flask's own HTML error page means the route is missing."""
    ref = ROOT / "specs" / "blog" / "reference"
    files = {p: (ref / p).read_text() for p in ("app.py", "db/schema.sql", "static/index.html")}
    files["app.py"] = files["app.py"].replace(
        "return jsonify({\"error\": \"not found\"}), 404", "return '', 404", 1)
    ws = Workspace()
    ws.write(files)
    s = spec("blog")
    plan = json.loads((ROOT / "specs/blog/reference_plan.json").read_text())
    res = smoke_check(ws, plan["contract"], s["examples"])
    assert res["ok"], format_report(res)
    assert "HTML error page" not in format_report(res)
    # and a genuinely missing route is still caught
    files["app.py"] = files["app.py"].replace("/api/comments/<int:comment_id>", "/api/comment/<int:comment_id>")
    ws2 = Workspace()
    ws2.write(files)
    res2 = smoke_check(ws2, plan["contract"], s["examples"])
    assert not res2["basic_ok"] and "HTML error page" in format_report(res2)
