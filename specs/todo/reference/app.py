import os
import sqlite3

from flask import Flask, jsonify, request, send_from_directory

app = Flask(__name__)
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


def get_db():
    con = sqlite3.connect(os.environ["DB_PATH"])
    con.row_factory = sqlite3.Row
    return con


def row_to_todo(row):
    return {"id": row["id"], "title": row["title"], "done": bool(row["done"])}


@app.get("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.get("/api/todos")
def list_todos():
    con = get_db()
    rows = con.execute("SELECT * FROM todos ORDER BY id ASC").fetchall()
    con.close()
    return jsonify([row_to_todo(r) for r in rows])


@app.post("/api/todos")
def create_todo():
    data = request.get_json(silent=True) or {}
    title = data.get("title")
    if not isinstance(title, str) or not title.strip():
        return jsonify({"error": "title is required"}), 400
    con = get_db()
    cur = con.execute("INSERT INTO todos (title, done) VALUES (?, 0)", (title.strip(),))
    con.commit()
    row = con.execute("SELECT * FROM todos WHERE id = ?", (cur.lastrowid,)).fetchone()
    con.close()
    return jsonify(row_to_todo(row)), 201


@app.patch("/api/todos/<int:todo_id>")
def update_todo(todo_id):
    data = request.get_json(silent=True) or {}
    done = data.get("done")
    if not isinstance(done, bool):
        return jsonify({"error": "done must be a boolean"}), 400
    con = get_db()
    cur = con.execute("UPDATE todos SET done = ? WHERE id = ?", (int(done), todo_id))
    con.commit()
    if cur.rowcount == 0:
        con.close()
        return jsonify({"error": "not found"}), 404
    row = con.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
    con.close()
    return jsonify(row_to_todo(row))


@app.delete("/api/todos/<int:todo_id>")
def delete_todo(todo_id):
    con = get_db()
    cur = con.execute("DELETE FROM todos WHERE id = ?", (todo_id,))
    con.commit()
    con.close()
    if cur.rowcount == 0:
        return jsonify({"error": "not found"}), 404
    return "", 204
