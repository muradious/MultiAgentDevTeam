import os
import sqlite3

from flask import Flask, jsonify, request, send_from_directory

app = Flask(__name__)
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

BOOK_SQL = """
SELECT b.id, b.title, b.author, b.copies,
       b.copies - (SELECT COUNT(*) FROM loans l WHERE l.book_id = b.id AND l.returned = 0) AS available
FROM books b
"""


def get_db():
    con = sqlite3.connect(os.environ["DB_PATH"])
    con.row_factory = sqlite3.Row
    return con


def book_dict(row):
    return {k: row[k] for k in ("id", "title", "author", "copies", "available")}


def loan_dict(row):
    return {"id": row["id"], "book_id": row["book_id"], "member_id": row["member_id"],
            "returned": bool(row["returned"])}


def blank(v):
    return not isinstance(v, str) or not v.strip()


@app.get("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.post("/api/books")
def add_book():
    d = request.get_json(silent=True) or {}
    copies = d.get("copies")
    if blank(d.get("title")) or blank(d.get("author")) or isinstance(copies, bool) \
            or not isinstance(copies, int) or copies < 1:
        return jsonify({"error": "invalid book"}), 400
    con = get_db()
    cur = con.execute("INSERT INTO books (title, author, copies) VALUES (?, ?, ?)",
                      (d["title"].strip(), d["author"].strip(), copies))
    con.commit()
    row = con.execute(BOOK_SQL + " WHERE b.id = ?", (cur.lastrowid,)).fetchone()
    con.close()
    return jsonify(book_dict(row)), 201


@app.get("/api/books")
def list_books():
    con = get_db()
    rows = con.execute(BOOK_SQL + " ORDER BY b.id").fetchall()
    con.close()
    return jsonify([book_dict(r) for r in rows])


@app.get("/api/books/<int:book_id>")
def get_book(book_id):
    con = get_db()
    row = con.execute(BOOK_SQL + " WHERE b.id = ?", (book_id,)).fetchone()
    con.close()
    if row is None:
        return jsonify({"error": "not found"}), 404
    return jsonify(book_dict(row))


@app.post("/api/members")
def add_member():
    d = request.get_json(silent=True) or {}
    if blank(d.get("name")):
        return jsonify({"error": "name is required"}), 400
    con = get_db()
    cur = con.execute("INSERT INTO members (name) VALUES (?)", (d["name"].strip(),))
    con.commit()
    con.close()
    return jsonify({"id": cur.lastrowid, "name": d["name"].strip()}), 201


@app.post("/api/loans")
def borrow():
    d = request.get_json(silent=True) or {}
    con = get_db()
    book = con.execute(BOOK_SQL + " WHERE b.id = ?", (d.get("book_id"),)).fetchone()
    member = con.execute("SELECT id FROM members WHERE id = ?", (d.get("member_id"),)).fetchone()
    if book is None or member is None:
        con.close()
        return jsonify({"error": "unknown book or member"}), 404
    if book["available"] < 1:
        con.close()
        return jsonify({"error": "no copies available"}), 409
    dup = con.execute("SELECT 1 FROM loans WHERE book_id = ? AND member_id = ? AND returned = 0",
                      (book["id"], member["id"])).fetchone()
    if dup:
        con.close()
        return jsonify({"error": "member already has this book"}), 409
    cur = con.execute("INSERT INTO loans (book_id, member_id) VALUES (?, ?)", (book["id"], member["id"]))
    con.commit()
    row = con.execute("SELECT * FROM loans WHERE id = ?", (cur.lastrowid,)).fetchone()
    con.close()
    return jsonify(loan_dict(row)), 201


@app.post("/api/loans/<int:loan_id>/return")
def give_back(loan_id):
    con = get_db()
    row = con.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
    if row is None:
        con.close()
        return jsonify({"error": "not found"}), 404
    if row["returned"]:
        con.close()
        return jsonify({"error": "already returned"}), 409
    con.execute("UPDATE loans SET returned = 1 WHERE id = ?", (loan_id,))
    con.commit()
    row = con.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
    con.close()
    return jsonify(loan_dict(row))
