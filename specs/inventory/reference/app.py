import os
import sqlite3

from flask import Flask, jsonify, request, send_from_directory

app = Flask(__name__)
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


def get_db():
    con = sqlite3.connect(os.environ["DB_PATH"])
    con.row_factory = sqlite3.Row
    return con


def blank(v):
    return not isinstance(v, str) or not v.strip()


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def product_dict(row):
    return {k: row[k] for k in ("id", "name", "sku", "quantity")}


@app.get("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.post("/api/products")
def create_product():
    d = request.get_json(silent=True) or {}
    if blank(d.get("name")) or blank(d.get("sku")) or not is_int(d.get("quantity")) or d["quantity"] < 0:
        return jsonify({"error": "invalid product"}), 400
    sku = d["sku"].strip()
    con = get_db()
    if con.execute("SELECT 1 FROM products WHERE sku = ?", (sku,)).fetchone():
        con.close()
        return jsonify({"error": "sku already in use"}), 409
    cur = con.execute("INSERT INTO products (name, sku, quantity) VALUES (?, ?, ?)",
                      (d["name"].strip(), sku, d["quantity"]))
    con.commit()
    row = con.execute("SELECT * FROM products WHERE id = ?", (cur.lastrowid,)).fetchone()
    con.close()
    return jsonify(product_dict(row)), 201


@app.get("/api/products")
def list_products():
    raw = request.args.get("max_quantity")
    sql, args = "SELECT * FROM products", ()
    if raw is not None:
        try:
            args = (int(raw),)
        except ValueError:
            return jsonify({"error": "max_quantity must be an integer"}), 400
        sql += " WHERE quantity <= ?"
    con = get_db()
    rows = con.execute(sql + " ORDER BY id", args).fetchall()
    con.close()
    return jsonify([product_dict(r) for r in rows])


@app.get("/api/products/<int:pid>")
def get_product(pid):
    con = get_db()
    row = con.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone()
    con.close()
    if row is None:
        return jsonify({"error": "not found"}), 404
    return jsonify(product_dict(row))


@app.post("/api/products/<int:pid>/adjust")
def adjust(pid):
    con = get_db()
    row = con.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone()
    if row is None:
        con.close()
        return jsonify({"error": "not found"}), 404
    d = request.get_json(silent=True) or {}
    delta = d.get("delta")
    if not is_int(delta) or delta == 0 or blank(d.get("reason")):
        con.close()
        return jsonify({"error": "delta must be a non-zero integer and reason is required"}), 400
    new_qty = row["quantity"] + delta
    if new_qty < 0:
        con.close()
        return jsonify({"error": "not enough stock"}), 409
    con.execute("UPDATE products SET quantity = ? WHERE id = ?", (new_qty, pid))
    con.execute("INSERT INTO movements (product_id, delta, reason, quantity_after) VALUES (?, ?, ?, ?)",
                (pid, delta, d["reason"].strip(), new_qty))
    con.commit()
    row = con.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone()
    con.close()
    return jsonify(product_dict(row))


@app.get("/api/products/<int:pid>/movements")
def movements(pid):
    con = get_db()
    if con.execute("SELECT 1 FROM products WHERE id = ?", (pid,)).fetchone() is None:
        con.close()
        return jsonify({"error": "not found"}), 404
    rows = con.execute("SELECT delta, reason, quantity_after FROM movements WHERE product_id = ? ORDER BY id",
                       (pid,)).fetchall()
    con.close()
    return jsonify([dict(r) for r in rows])
