"""Runs INSIDE the sandbox subprocess: build check + example-session replay (NOT the hidden tests).

usage: python smoke_runner.py <workdir> <payload.json>
payload = {"endpoints": [{method, path}, ...], "examples": [step, ...]}
Prints one JSON report on stdout.

Example step: {"method", "path", "json"?, "expect_status", "expect_json"?, "save"?: {var: response_field}}
`{var}` in a path or a whole-string JSON value is replaced by a value saved from an earlier response.
"""
import importlib.util
import json
import os
import re
import sqlite3
import sys
import tempfile
import traceback

sys.dont_write_bytecode = True   # generated code is rewritten often; never trust cached bytecode
WORKDIR = ""



def _is_framework_error_page(resp):
    """True only for Flask's own HTML 404/405 page (unknown route or wrong method).

    An application-level "not found" is legitimate with a JSON body *or* an empty
    body (``return '', 404``), so those must not be reported as a missing route.
    """
    body = resp.get_data(as_text=True).strip().lower()
    return "<title>" in body or body.startswith("<!doctype")

def describe_exc(e):
    """Short developer-log style description: error, file, line, source line."""
    frames = [f for f in traceback.extract_tb(e.__traceback__) if f.filename.startswith(WORKDIR)]
    where = ""
    if frames:
        f = frames[-1]
        where = f" (at {os.path.relpath(f.filename, WORKDIR)} line {f.lineno} in {f.name}: `{(f.line or '').strip()}`)"
    return f"{type(e).__name__}: {e}{where}"


def sub(v, saved):
    if isinstance(v, str):
        m = re.fullmatch(r"\{(\w+)\}", v)
        if m and m.group(1) in saved:
            return saved[m.group(1)]
        return re.sub(r"\{(\w+)\}", lambda mm: str(saved.get(mm.group(1), mm.group(0))), v)
    if isinstance(v, dict):
        return {k: sub(x, saved) for k, x in v.items()}
    if isinstance(v, list):
        return [sub(x, saved) for x in v]
    return v


def fresh_db(schema_sql):
    path = os.path.join(tempfile.mkdtemp(), "smoke.db")
    con = sqlite3.connect(path)
    con.executescript(schema_sql)
    con.commit()
    con.close()
    return path


def replay(client, examples, schema_sql):
    os.environ["DB_PATH"] = fresh_db(schema_sql)   # independent of the endpoint probe above
    saved, steps = {}, []
    for i, st in enumerate(examples, 1):
        method = st["method"].upper()
        path = sub(st["path"], saved)
        body = sub(st.get("json"), saved) if "json" in st else None
        step = {"n": i, "method": method, "path": st["path"], "status": None, "ok": False, "note": ""}
        unresolved = re.search(r"\{\w+\}", path) or (body is not None and re.search(r"\{\w+\}", json.dumps(body)))
        if unresolved:
            step["note"] = "skipped: needs a value saved from an earlier step that failed"
            steps.append(step)
            continue
        try:
            resp = client.open(path, method=method, **({"json": body} if body is not None else {}))
            step["status"] = resp.status_code
            data = resp.get_json(silent=True)
            problems = []
            want = st.get("expect_status", 200)
            if resp.status_code != want:
                problems.append(f"expected status {want}, got {resp.status_code}"
                                + (f" with body {resp.get_data(as_text=True)[:120]!r}" if resp.status_code >= 400 else ""))
            for k, v in st.get("expect_json", {}).items():
                got = data.get(k) if isinstance(data, dict) else None
                if not isinstance(data, dict) or got != v or type(got) is not type(v):
                    problems.append(f"response field {k!r} should be {v!r}, got {got!r}")
            for var, field in st.get("save", {}).items():
                if isinstance(data, dict) and field in data:
                    saved[var] = data[field]
                else:
                    problems.append(f"response has no field {field!r} to continue the session")
            step["note"] = "; ".join(problems)
            step["ok"] = not problems
        except Exception as e:
            step["note"] = describe_exc(e)
        steps.append(step)
    return steps


API_LITERAL = re.compile(r"([`'\"])(/api/(?:(?!\1).)*)\1")


def frontend_paths(html):
    """API paths the page refers to: ('/api/todos/1', complete) or ('/api/loans/', prefix of a longer path)."""
    found = []
    for m in API_LITERAL.finditer(html):
        p = re.sub(r"\$\{[^}]*\}", "1", m.group(2)).split("?")[0].split("#")[0]
        found.append((p, p.endswith("/")))      # 'api/x/' + id: only a prefix of the real path is visible
    seen, out = set(), []
    for p in found:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def check_frontend(workdir, flask_app):
    """Static check: every /api/... path the frontend mentions must exist on the backend (any method)."""
    from werkzeug.exceptions import MethodNotAllowed, NotFound
    from werkzeug.routing import RequestRedirect
    try:
        html = open(os.path.join(workdir, "static/index.html")).read()
    except OSError:
        return {"routes": [], "problems": ["static/index.html cannot be read"]}
    rules = sorted(r.rule for r in flask_app.url_map.iter_rules() if r.rule.startswith("/api"))
    adapter = flask_app.url_map.bind("localhost")
    problems = []
    for path, prefix in frontend_paths(html):
        if prefix:
            ok = any(r.startswith(path) for r in rules)
        else:
            ok = False
            for meth in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                try:
                    adapter.match(path, method=meth)
                    ok = True
                except (MethodNotAllowed, RequestRedirect):
                    ok = True
                except NotFound:
                    pass
                if ok:
                    break
        if not ok:
            problems.append(f"static/index.html refers to {path}{'...' if prefix else ''}, but the backend has no such route")
    return {"routes": rules, "problems": problems}


def main(workdir, payload_path):
    global WORKDIR
    WORKDIR = workdir
    payload = json.load(open(payload_path))
    report = {"schema_ok": False, "import_ok": False, "index_ok": False, "endpoints": [], "errors": [],
              "examples": None}
    schema_sql = ""
    db_path = os.path.join(tempfile.mkdtemp(), "smoke.db")
    os.environ["DB_PATH"] = db_path
    try:
        schema_sql = open(os.path.join(workdir, "db/schema.sql")).read()
        con = sqlite3.connect(db_path)
        con.executescript(schema_sql)
        con.commit()
        con.close()
        report["schema_ok"] = True
    except Exception as e:
        report["errors"].append(f"schema.sql failed: {e!r}")
    try:
        sys.path.insert(0, workdir)
        os.chdir(workdir)
        spec = importlib.util.spec_from_file_location("app_under_test", os.path.join(workdir, "app.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.app.testing = True          # let exceptions surface with their real message instead of a bare 500
        client = mod.app.test_client()
        report["import_ok"] = True
    except Exception as e:
        report["errors"].append("app.py failed to import: " + describe_exc(e))
        print(json.dumps(report))
        return
    try:
        r = client.get("/")
        report["index_ok"] = r.status_code == 200
        if r.status_code != 200:
            report["errors"].append(f"GET / returned {r.status_code}")
    except Exception as e:
        report["errors"].append("GET / crashed: " + describe_exc(e))
    for ep in payload.get("endpoints", []):
        method = str(ep.get("method", "GET")).upper()
        path = re.sub(r"<[^>]+>|\{[^}]+\}|:[A-Za-z_]+", "1", str(ep.get("path", "/")))
        entry = {"method": method, "path": ep.get("path"), "status": None, "note": ""}
        try:
            kw = {"json": {}} if method in ("POST", "PUT", "PATCH") else {}
            resp = client.open(path, method=method, **kw)
            entry["status"] = resp.status_code
            if resp.status_code >= 500:
                entry["note"] = "server error (500)"
            elif resp.status_code in (404, 405) and _is_framework_error_page(resp):
                # Flask's own 404/405 for an unknown route / wrong method is HTML;
                # an application-level "not found" answers with JSON, which is fine here.
                entry["note"] = "route not found or method not allowed (HTML error page)"
        except Exception as e:
            entry["note"] = "crashed: " + describe_exc(e)
        report["endpoints"].append(entry)
    if payload.get("examples") and report["schema_ok"]:
        report["examples"] = replay(client, payload["examples"], schema_sql)
    if payload.get("frontend_check"):
        try:
            report["frontend"] = check_frontend(workdir, mod.app)
        except Exception as e:
            report["frontend"] = {"routes": [], "problems": ["frontend check crashed: " + describe_exc(e)]}
    print(json.dumps(report))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
