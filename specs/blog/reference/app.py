import os
import sqlite3

from flask import Flask, jsonify, request, send_from_directory

app = Flask(__name__)
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

POST_SQL = """
SELECT p.id, p.title, p.body, (SELECT COUNT(*) FROM comments c WHERE c.post_id = p.id) AS comment_count
FROM posts p
"""


def get_db():
    con = sqlite3.connect(os.environ["DB_PATH"])
    con.row_factory = sqlite3.Row
    return con


def blank(v):
    return not isinstance(v, str) or not v.strip()


def post_dict(row):
    return {k: row[k] for k in ("id", "title", "body", "comment_count")}


def comment_dict(row):
    return {k: row[k] for k in ("id", "post_id", "author", "text")}


@app.get("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.post("/api/posts")
def create_post():
    d = request.get_json(silent=True) or {}
    if blank(d.get("title")) or blank(d.get("body")):
        return jsonify({"error": "title and body are required"}), 400
    con = get_db()
    cur = con.execute("INSERT INTO posts (title, body) VALUES (?, ?)", (d["title"].strip(), d["body"]))
    con.commit()
    row = con.execute(POST_SQL + " WHERE p.id = ?", (cur.lastrowid,)).fetchone()
    con.close()
    return jsonify(post_dict(row)), 201


@app.get("/api/posts")
def list_posts():
    con = get_db()
    rows = con.execute(POST_SQL + " ORDER BY p.id DESC").fetchall()
    con.close()
    return jsonify([post_dict(r) for r in rows])


@app.get("/api/posts/<int:post_id>")
def get_post(post_id):
    con = get_db()
    row = con.execute(POST_SQL + " WHERE p.id = ?", (post_id,)).fetchone()
    if row is None:
        con.close()
        return jsonify({"error": "not found"}), 404
    comments = con.execute("SELECT * FROM comments WHERE post_id = ? ORDER BY id", (post_id,)).fetchall()
    con.close()
    return jsonify({**post_dict(row), "comments": [comment_dict(c) for c in comments]})


@app.post("/api/posts/<int:post_id>/comments")
def add_comment(post_id):
    con = get_db()
    if con.execute("SELECT 1 FROM posts WHERE id = ?", (post_id,)).fetchone() is None:
        con.close()
        return jsonify({"error": "not found"}), 404
    d = request.get_json(silent=True) or {}
    if blank(d.get("author")) or blank(d.get("text")) or len(d["text"]) > 500:
        con.close()
        return jsonify({"error": "author and text (max 500 characters) are required"}), 400
    cur = con.execute("INSERT INTO comments (post_id, author, text) VALUES (?, ?, ?)",
                      (post_id, d["author"].strip(), d["text"]))
    con.commit()
    row = con.execute("SELECT * FROM comments WHERE id = ?", (cur.lastrowid,)).fetchone()
    con.close()
    return jsonify(comment_dict(row)), 201


@app.delete("/api/comments/<int:comment_id>")
def delete_comment(comment_id):
    con = get_db()
    cur = con.execute("DELETE FROM comments WHERE id = ?", (comment_id,))
    con.commit()
    con.close()
    if cur.rowcount == 0:
        return jsonify({"error": "not found"}), 404
    return "", 204


@app.delete("/api/posts/<int:post_id>")
def delete_post(post_id):
    con = get_db()
    if con.execute("SELECT 1 FROM posts WHERE id = ?", (post_id,)).fetchone() is None:
        con.close()
        return jsonify({"error": "not found"}), 404
    con.execute("DELETE FROM comments WHERE post_id = ?", (post_id,))
    con.execute("DELETE FROM posts WHERE id = ?", (post_id,))
    con.commit()
    con.close()
    return "", 204
