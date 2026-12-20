import os
import sqlite3

from flask import Flask, jsonify, request, send_from_directory, Response

app = Flask(__name__)
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


def get_db():
    con = sqlite3.connect(os.environ["DB_PATH"])
    con.row_factory = sqlite3.Row
    return con


def err(status, msg, **extra):
    return jsonify({"error": msg, **extra}), status


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def load(con):
    tasks = {r["id"]: dict(r) for r in con.execute("SELECT * FROM tasks ORDER BY id")}
    deps = {i: [] for i in tasks}
    rev = {i: [] for i in tasks}
    for r in con.execute("SELECT task_id, dep_id FROM deps ORDER BY dep_id"):
        deps[r["task_id"]].append(r["dep_id"])
        rev[r["dep_id"]].append(r["task_id"])
    for i in rev:
        rev[i].sort()
    return tasks, deps, rev


def status_of(tasks, deps, tid):
    if tasks[tid]["done"]:
        return "done"
    return "blocked" if any(not tasks[d]["done"] for d in deps[tid]) else "ready"


def task_dict(tasks, deps, rev, tid):
    t = tasks[tid]
    return {"id": tid, "title": t["title"], "estimate_hours": t["estimate_hours"], "depends_on": sorted(deps[tid]),
            "dependents": rev[tid], "status": status_of(tasks, deps, tid)}


def one(con, tid):
    tasks, deps, rev = load(con)
    return jsonify(task_dict(tasks, deps, rev, tid))


def int_list(v):
    return isinstance(v, list) and all(is_int(x) for x in v)


@app.get("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.post("/api/tasks")
def create_task():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        return err(400, "JSON object required")
    if not isinstance(d.get("title"), str) or not d["title"].strip():
        return err(400, "invalid title")
    h = d.get("estimate_hours")
    if not is_int(h) or not 1 <= h <= 1000:
        return err(400, "invalid estimate_hours")
    dep = d.get("depends_on", [])
    if not int_list(dep):
        return err(400, "invalid depends_on")
    con = get_db()
    try:
        ids = {r[0] for r in con.execute("SELECT id FROM tasks")}
        if any(x not in ids for x in dep):
            return err(404, "unknown dependency")
        cur = con.execute("INSERT INTO tasks (title, estimate_hours) VALUES (?,?)", (d["title"].strip(), h))
        for x in set(dep):
            con.execute("INSERT INTO deps (task_id, dep_id) VALUES (?,?)", (cur.lastrowid, x))
        con.commit()
        resp = one(con, cur.lastrowid)
        return resp, 201
    finally:
        con.close()


@app.get("/api/tasks")
def list_tasks():
    st = request.args.get("status")
    if st is not None and st not in ("ready", "blocked", "done"):
        return err(400, "invalid status")
    con = get_db()
    try:
        tasks, deps, rev = load(con)
        out = [task_dict(tasks, deps, rev, i) for i in tasks]
        if st:
            out = [t for t in out if t["status"] == st]
        return jsonify(out)
    finally:
        con.close()


@app.get("/api/tasks/<int:tid>")
def get_task(tid):
    con = get_db()
    try:
        tasks, deps, rev = load(con)
        if tid not in tasks:
            return err(404, "unknown task")
        return jsonify(task_dict(tasks, deps, rev, tid))
    finally:
        con.close()


def find_cycle(deps, tid, new):
    def dfs(node, path, seen):
        if node == tid:
            return path + [node]
        if node in seen:
            return None
        seen.add(node)
        for nxt in sorted(deps.get(node, [])):
            r = dfs(nxt, path + [node], seen)
            if r:
                return r
        return None
    for d in sorted(new):
        if d == tid:
            return [tid, tid]
        r = dfs(d, [], set())
        if r:
            return [tid] + r
    return None


@app.put("/api/tasks/<int:tid>/dependencies")
def set_deps(tid):
    d = request.get_json(silent=True)
    con = get_db()
    try:
        tasks, deps, rev = load(con)
        if tid not in tasks:
            return err(404, "unknown task")
        if not isinstance(d, dict) or not int_list(d.get("depends_on")):
            return err(400, "invalid depends_on")
        new = set(d["depends_on"])
        if any(x not in tasks for x in new):
            return err(404, "unknown dependency")
        if tasks[tid]["done"]:
            return err(409, "task is done")
        cyc = find_cycle(deps, tid, new)
        if cyc:
            return err(409, "dependency cycle", cycle=cyc)
        con.execute("DELETE FROM deps WHERE task_id=?", (tid,))
        for x in new:
            con.execute("INSERT INTO deps (task_id, dep_id) VALUES (?,?)", (tid, x))
        con.commit()
        return one(con, tid)
    finally:
        con.close()


@app.post("/api/tasks/<int:tid>/complete")
def complete(tid):
    con = get_db()
    try:
        tasks, deps, rev = load(con)
        if tid not in tasks:
            return err(404, "unknown task")
        st = status_of(tasks, deps, tid)
        if st != "ready":
            return err(409, f"task is {st}")
        con.execute("UPDATE tasks SET done=1 WHERE id=?", (tid,))
        con.commit()
        return one(con, tid)
    finally:
        con.close()


@app.post("/api/tasks/<int:tid>/reopen")
def reopen(tid):
    con = get_db()
    try:
        tasks, deps, rev = load(con)
        if tid not in tasks:
            return err(404, "unknown task")
        if not tasks[tid]["done"]:
            return err(409, "task is not done")
        if any(tasks[x]["done"] for x in rev[tid]):
            return err(409, "a dependent task is done")
        con.execute("UPDATE tasks SET done=0 WHERE id=?", (tid,))
        con.commit()
        return one(con, tid)
    finally:
        con.close()


@app.delete("/api/tasks/<int:tid>")
def delete(tid):
    con = get_db()
    try:
        tasks, deps, rev = load(con)
        if tid not in tasks:
            return err(404, "unknown task")
        if rev[tid]:
            return err(409, "other tasks depend on this one")
        con.execute("DELETE FROM deps WHERE task_id=?", (tid,))
        con.execute("DELETE FROM tasks WHERE id=?", (tid,))
        con.commit()
        return Response(status=204)
    finally:
        con.close()


@app.get("/api/plan")
def plan():
    con = get_db()
    try:
        tasks, deps, rev = load(con)
        open_ids = [i for i in tasks if not tasks[i]["done"]]
        odeps = {i: sorted(d for d in deps[i] if not tasks[d]["done"]) for i in open_ids}
        placed, order, start, finish = set(), [], {}, {}
        remaining = set(open_ids)
        while remaining:
            avail = sorted(i for i in remaining if all(d in placed for d in odeps[i]))
            i = avail[0]
            start[i] = max((finish[d] for d in odeps[i]), default=0)
            finish[i] = start[i] + tasks[i]["estimate_hours"]
            placed.add(i)
            remaining.discard(i)
            order.append(i)
        crit = []
        if order:
            cur = min(order, key=lambda i: (-finish[i], i))
            crit = [cur]
            while start[cur] != 0:
                cur = min(d for d in odeps[cur] if finish[d] == start[cur])
                crit.append(cur)
            crit.reverse()
        return jsonify({"order": [{"id": i, "title": tasks[i]["title"], "estimate_hours": tasks[i]["estimate_hours"],
                                   "earliest_start": start[i], "earliest_finish": finish[i]} for i in order],
                        "duration_hours": max(finish.values(), default=0), "critical_path": crit})
    finally:
        con.close()
