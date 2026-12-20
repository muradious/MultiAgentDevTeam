"""Scripted stand-in for an LLM, so the whole pipeline can be tested offline and for free.

It answers every role from the reference solution in specs/<id>/. Modes:
  perfect : always returns the correct reference output
  flaky   : first backend/fullstack/single output crashes on every request; a prompt carrying REVISION FEEDBACK
            (or a failing BUILD REPORT for single_fix) returns the fix.
  subtle  : the first output only crashes on the success path of create endpoints (like the real Colab run);
            invisible to a check that sends empty bodies, visible to the example-session replay.
The TL review accepts only when the build report says ALL CHECKS PASSED, like a sensible reviewer would.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .llm import LLM, Usage
from .parsing import render_files

SPECS = Path(__file__).resolve().parent.parent / "specs"
BUGS = {
    "flaky": ("jsonify(", "jsonifyy("),          # NameError on every request: even the basic build check sees it
    "subtle": ("cur.lastrowid", "con.lastrowid"),  # only the SUCCESS path of create endpoints crashes (the real Colab failure)
}


def _ref(spec_id):
    root = SPECS / spec_id / "reference"
    return {str(p.relative_to(root)): p.read_text() for p in root.rglob("*")
            if p.is_file() and p.suffix in (".py", ".sql", ".html") and "__pycache__" not in p.parts}


class MockLLM(LLM):
    def __init__(self, mode: str = "perfect", **kw):
        super().__init__(base_url="mock://", model=f"mock-{mode}", cache_dir=None, **kw)
        self.mode = mode
        self._last_user = ""

    def fresh(self, **kw):
        m = MockLLM(self.mode, max_calls=kw.get("max_calls", self.max_calls), log_path=kw.get("log_path"))
        return m

    def _request(self, messages, temp):
        system, user = messages[0]["content"], messages[-1]["content"]
        role = re.match(r"ROLE: (\w+)", system).group(1)
        m = re.search(r"SPEC_ID: (\w+)", user)   # review prompts carry only contract + report
        spec_id = m.group(1) if m else None
        ref = _ref(spec_id) if spec_id else {}
        self._last_user = user
        revised = "REVISION FEEDBACK" in user
        failing = "PROBLEMS FOUND" in user
        text = self._answer(role, spec_id, ref, revised, failing)
        return text, {"prompt_tokens": len(system + user) // 4, "completion_tokens": len(text) // 4}

    def _answer(self, role, spec_id, ref, revised, failing):
        bug = self.mode in BUGS and not revised
        if role == "tl":
            return "Here is the plan:\n```json\n" + (SPECS / spec_id / "reference_plan.json").read_text() + "\n```"
        if role == "db":
            return render_files({"db/schema.sql": ref["db/schema.sql"]})
        if role in ("backend", "fullstack", "single", "single_fix"):
            app = ref["app.py"]
            if role == "single_fix":
                bug = False
            if bug:
                app = app.replace(*BUGS[self.mode])
            files = {"app.py": app}
            if role != "backend":
                files["static/index.html"] = ref["static/index.html"]
            if role in ("single", "single_fix"):
                files["db/schema.sql"] = ref["db/schema.sql"]
            return render_files(files)
        if role == "frontend":
            return render_files({"static/index.html": ref["static/index.html"]})
        if role == "coordinator":
            # Mock coordinator only notices problems when the build report shows them AND it can fix them.
            if failing and self.mode == "flaky_coord":
                return render_files({"app.py": ref["app.py"]})
            if failing and "PROBLEM: static/index.html refers to" in self._last_user:
                return render_files({"static/index.html": ref["static/index.html"]})   # the one thing a coordinator can fix
            return "NO CHANGES"
        if role == "tl_review":
            if failing and "PROBLEM: static/index.html refers to" in self._last_user:
                return json.dumps({"decision": "revise", "feedback": {
                    "db": "", "backend": "", "frontend": "static/index.html uses an API path the backend does not have. Fix the path."}})
            if failing:
                return json.dumps({"decision": "revise", "feedback": {
                    "db": "", "backend": "The build report shows failures (500 errors / import errors). Fix app.py.", "frontend": ""}})
            return json.dumps({"decision": "accept", "feedback": {"db": "", "backend": "", "frontend": ""}})
        raise ValueError(role)
