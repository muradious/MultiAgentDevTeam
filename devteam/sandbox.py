"""Workspace + execution. Generated code only ever runs in a subprocess with a timeout.

Two separate checks:
  * smoke_check(): contract-derived, its report IS fed back to the agents (build/integration feedback)
  * hidden_tests(): spec-specific acceptance tests, NEVER shown to any agent, used only for scoring
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).parent
REQUIRED = ("db/schema.sql", "app.py", "static/index.html")


class Workspace:
    def __init__(self, root: Path | None = None):
        # absolute path: subprocesses change directory, so relative roots would break
        self.root = Path(root or tempfile.mkdtemp(prefix="devteam_ws_")).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def write(self, files: dict[str, str]):
        # Never let a stale .pyc (same size, same mtime second) shadow freshly written code.
        shutil.rmtree(self.root / "__pycache__", ignore_errors=True)
        for rel, content in files.items():
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)

    def read_all(self) -> dict[str, str]:
        out = {}
        for rel in REQUIRED:
            p = self.root / rel
            if p.exists():
                out[rel] = p.read_text()
        return out

    def missing(self) -> list[str]:
        return [r for r in REQUIRED if not (self.root / r).exists()]


def _run(cmd, cwd, env=None, timeout=60):
    e = dict(os.environ)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    e.update(env or {})
    try:
        p = subprocess.run(cmd, cwd=cwd, env=e, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return -9, "", f"timeout after {timeout}s"


def smoke_check(ws: Workspace, contract: dict, examples: list[dict] | None = None,
                frontend_check: bool = False) -> dict:
    """Build check (schema, import, every contract endpoint answers) + replay of the spec's example session.

    Returns basic_ok (build + routes), examples_ok (None when no examples) and ok (both).
    """
    empty = {"ok": False, "basic_ok": False, "examples_ok": None, "endpoints": [], "examples": None}
    missing = ws.missing()
    if missing:
        return {**empty, "errors": [f"missing files: {missing}"]}
    cpath = ws.root / ".payload.json"
    cpath.write_text(json.dumps({"endpoints": contract.get("endpoints", []), "examples": examples or [],
                                  "frontend_check": frontend_check}))
    code, out, err = _run([sys.executable, str(HERE / "smoke_runner.py"), str(ws.root), str(cpath)], ws.root)
    try:
        rep = json.loads(out.strip().splitlines()[-1])
    except Exception:
        return {**empty, "errors": [f"smoke runner crashed: {err[-400:] or out[-400:]}"]}
    bad = [e for e in rep["endpoints"] if e["note"]]
    front_bad = bool(frontend_check and rep.get("frontend", {}).get("problems"))
    rep["frontend_ok"] = (not front_bad) if frontend_check else None
    rep["basic_ok"] = bool(rep["schema_ok"] and rep["import_ok"] and rep["index_ok"] and not bad and not rep["errors"]
                           and not front_bad)
    if examples:
        rep["examples_ok"] = bool(rep.get("examples")) and all(s["ok"] for s in rep["examples"])
    else:
        rep["examples_ok"] = None
    rep["ok"] = rep["basic_ok"] and rep["examples_ok"] is not False
    return rep


def format_report(rep: dict) -> str:
    lines = [f"schema applies: {rep.get('schema_ok')}", f"app imports: {rep.get('import_ok')}",
             f"GET / serves page: {rep.get('index_ok')}"]
    for e in rep.get("endpoints", []):
        lines.append(f"{e['method']} {e['path']} -> {e['status']} {e['note']}".rstrip())
    lines += [f"ERROR: {x}" for x in rep.get("errors", [])]
    if rep.get("examples"):
        lines.append("EXAMPLE SESSION REPLAY:")
        for s in rep["examples"]:
            lines.append(f"  step {s['n']} {s['method']} {s['path']} -> {s['status']}: "
                         + ("ok" if s["ok"] else f"FAILED - {s['note']}"))
    fe = rep.get("frontend")
    if fe is not None:
        lines.append("FRONTEND CHECK (API paths used by static/index.html must exist in app.py):")
        lines += [f"  PROBLEM: {x}" for x in fe.get("problems", [])] or ["  ok"]
        if fe.get("problems"):
            lines.append("  routes in app.py: " + ", ".join(fe.get("routes", [])))
    lines.append("RESULT: " + ("ALL CHECKS PASSED" if rep.get("ok") else "PROBLEMS FOUND"))
    return "\n".join(lines)


def hidden_tests(ws: Workspace, spec_dir: Path, n_expected: int | None = None) -> dict:
    """Run the held-out acceptance tests; returns {"passed", "total", "score", "failed": [...]}."""
    tests_dir = Path(spec_dir) / "tests"
    junit = Path(tempfile.mkdtemp()) / "out.xml"
    code, out, err = _run(
        [sys.executable, "-m", "pytest", "-q", "--tb=no", "-p", "no:cacheprovider",
         f"--junitxml={junit}", str(tests_dir)],
        cwd=tests_dir, env={"APP_DIR": str(ws.root)}, timeout=180)
    total = passed = 0
    failed = []
    if junit.exists():
        for tc in ET.parse(junit).getroot().iter("testcase"):
            total += 1
            if tc.find("failure") is None and tc.find("error") is None and tc.find("skipped") is None:
                passed += 1
            else:
                failed.append(tc.get("name"))
    total = max(total, n_expected or 0)
    return {"passed": passed, "total": total, "score": (passed / total) if total else 0.0,
            "failed": failed, "runner_exit": code}
