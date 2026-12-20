import datetime
import os
import re
import sqlite3

from flask import Flask, jsonify, request, send_from_directory

app = Flask(__name__)
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SKU_RE = re.compile(r"^[A-Z0-9-]{1,20}$")
CODE_RE = re.compile(r"^[A-Z0-9]{3,20}$")
RATES = {"JO": 16, "DE": 19, "US": 0}
STATUSES = ("pending", "paid", "shipped", "cancelled", "returned")


def get_db():
    con = sqlite3.connect(os.environ["DB_PATH"])
    con.row_factory = sqlite3.Row
    return con


def err(status, msg):
    return jsonify({"error": msg}), status


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def valid_date(v):
    if not isinstance(v, str) or not DATE_RE.match(v):
        return False
    try:
        datetime.date.fromisoformat(v)
        return True
    except ValueError:
        return False


def norm(v):
    return v.strip().upper()


def product_dict(r):
    return {"id": r["id"], "sku": r["sku"], "name": r["name"], "price_cents": r["price_cents"],
            "stock": r["stock"], "taxable": bool(r["taxable"])}


def code_dict(r):
    return {"code": r["code"], "kind": r["kind"], "value": r["value"], "min_subtotal_cents": r["min_subtotal_cents"],
            "max_uses": r["max_uses"], "expires_on": r["expires_on"], "uses": r["uses"]}


def order_dict(con, r):
    items = con.execute("SELECT * FROM order_items WHERE order_id=? ORDER BY id", (r["id"],)).fetchall()
    return {"id": r["id"], "status": r["status"], "country": r["country"], "date": r["order_date"], "code": r["code"],
            "items": [{"sku": i["sku"], "name": i["name"], "qty": i["qty"], "unit_price_cents": i["unit_price_cents"],
                       "line_total_cents": i["line_total_cents"], "returned_qty": i["returned_qty"]} for i in items],
            "subtotal_cents": r["subtotal_cents"], "discount_cents": r["discount_cents"], "tax_cents": r["tax_cents"],
            "shipping_cents": r["shipping_cents"], "total_cents": r["total_cents"], "refunded_cents": r["refunded_cents"]}


@app.get("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.post("/api/products")
def create_product():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        return err(400, "JSON object required")
    sku, name = d.get("sku"), d.get("name")
    if not isinstance(sku, str) or not SKU_RE.match(norm(sku)):
        return err(400, "invalid sku")
    if not isinstance(name, str) or not name.strip():
        return err(400, "invalid name")
    if not is_int(d.get("price_cents")) or d["price_cents"] < 0:
        return err(400, "invalid price_cents")
    if not is_int(d.get("stock")) or d["stock"] < 0:
        return err(400, "invalid stock")
    taxable = d.get("taxable", True)
    if not isinstance(taxable, bool):
        return err(400, "invalid taxable")
    con = get_db()
    try:
        if con.execute("SELECT 1 FROM products WHERE sku=?", (norm(sku),)).fetchone():
            return err(409, "sku exists")
        cur = con.execute("INSERT INTO products (sku,name,price_cents,stock,taxable) VALUES (?,?,?,?,?)",
                          (norm(sku), name.strip(), d["price_cents"], d["stock"], int(taxable)))
        con.commit()
        row = con.execute("SELECT * FROM products WHERE id=?", (cur.lastrowid,)).fetchone()
        return jsonify(product_dict(row)), 201
    finally:
        con.close()


@app.get("/api/products")
def list_products():
    con = get_db()
    try:
        return jsonify([product_dict(r) for r in con.execute("SELECT * FROM products ORDER BY id")])
    finally:
        con.close()


@app.get("/api/products/<sku>")
def get_product(sku):
    con = get_db()
    try:
        r = con.execute("SELECT * FROM products WHERE sku=?", (norm(sku),)).fetchone()
        return jsonify(product_dict(r)) if r else err(404, "unknown product")
    finally:
        con.close()


@app.post("/api/codes")
def create_code():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        return err(400, "JSON object required")
    code, kind, value = d.get("code"), d.get("kind"), d.get("value")
    if not isinstance(code, str) or not CODE_RE.match(norm(code)):
        return err(400, "invalid code")
    if kind not in ("percent", "fixed"):
        return err(400, "invalid kind")
    if not is_int(value) or value < 1 or (kind == "percent" and value > 100):
        return err(400, "invalid value")
    mins = d.get("min_subtotal_cents", 0)
    if not is_int(mins) or mins < 0:
        return err(400, "invalid min_subtotal_cents")
    max_uses = d.get("max_uses")
    if max_uses is not None and (not is_int(max_uses) or max_uses < 1):
        return err(400, "invalid max_uses")
    exp = d.get("expires_on")
    if exp is not None and not valid_date(exp):
        return err(400, "invalid expires_on")
    con = get_db()
    try:
        if con.execute("SELECT 1 FROM codes WHERE code=?", (norm(code),)).fetchone():
            return err(409, "code exists")
        con.execute("INSERT INTO codes (code,kind,value,min_subtotal_cents,max_uses,expires_on) VALUES (?,?,?,?,?,?)",
                    (norm(code), kind, value, mins, max_uses, exp))
        con.commit()
        return jsonify(code_dict(con.execute("SELECT * FROM codes WHERE code=?", (norm(code),)).fetchone())), 201
    finally:
        con.close()


@app.get("/api/codes/<code>")
def get_code(code):
    con = get_db()
    try:
        r = con.execute("SELECT * FROM codes WHERE code=?", (norm(code),)).fetchone()
        return jsonify(code_dict(r)) if r else err(404, "unknown code")
    finally:
        con.close()


@app.post("/api/orders")
def create_order():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        return err(400, "JSON object required")
    items = d.get("items")
    if not isinstance(items, list) or not items:
        return err(400, "items must be a non-empty list")
    lines = []
    for it in items:
        if not isinstance(it, dict) or not isinstance(it.get("sku"), str) or not is_int(it.get("qty")) or it["qty"] < 1:
            return err(400, "invalid item")
        sku = norm(it["sku"])
        for ln in lines:
            if ln[0] == sku:
                ln[1] += it["qty"]
                break
        else:
            lines.append([sku, it["qty"]])
    country = d.get("country")
    if country not in RATES:
        return err(400, "invalid country")
    if not valid_date(d.get("date")):
        return err(400, "invalid date")
    code = d.get("code")
    if code is not None and not isinstance(code, str):
        return err(400, "invalid code")
    con = get_db()
    try:
        prods = {}
        for sku, _ in lines:
            p = con.execute("SELECT * FROM products WHERE sku=?", (sku,)).fetchone()
            if not p:
                return err(404, f"unknown sku {sku}")
            prods[sku] = p
        crow = None
        if code is not None:
            crow = con.execute("SELECT * FROM codes WHERE code=?", (norm(code),)).fetchone()
            if not crow:
                return err(404, "unknown code")
        for sku, qty in lines:
            if prods[sku]["stock"] < qty:
                return err(409, f"not enough stock for {sku}")
        subtotal = sum(prods[s]["price_cents"] * q for s, q in lines)
        if crow:
            if crow["expires_on"] is not None and d["date"] > crow["expires_on"]:
                return err(409, "code expired")
            if crow["max_uses"] is not None and crow["uses"] >= crow["max_uses"]:
                return err(409, "code exhausted")
            if subtotal < crow["min_subtotal_cents"]:
                return err(409, "subtotal below code minimum")
        discount = 0
        if crow:
            discount = subtotal * crow["value"] // 100 if crow["kind"] == "percent" else min(crow["value"], subtotal)
        taxable_sub = sum(prods[s]["price_cents"] * q for s, q in lines if prods[s]["taxable"])
        taxable_after = taxable_sub - (discount * taxable_sub // subtotal if subtotal else 0)
        tax = (taxable_after * RATES[country] + 50) // 100
        shipping = 0 if subtotal - discount >= 5000 else 500
        total = subtotal - discount + tax + shipping
        cur = con.execute("INSERT INTO orders (status,country,order_date,code,subtotal_cents,discount_cents,tax_cents,shipping_cents,total_cents) "
                          "VALUES ('pending',?,?,?,?,?,?,?,?)",
                          (country, d["date"], crow["code"] if crow else None, subtotal, discount, tax, shipping, total))
        oid = cur.lastrowid
        for sku, qty in lines:
            p = prods[sku]
            con.execute("INSERT INTO order_items (order_id,sku,name,qty,unit_price_cents,line_total_cents) VALUES (?,?,?,?,?,?)",
                        (oid, sku, p["name"], qty, p["price_cents"], p["price_cents"] * qty))
            con.execute("UPDATE products SET stock=stock-? WHERE sku=?", (qty, sku))
        if crow:
            con.execute("UPDATE codes SET uses=uses+1 WHERE code=?", (crow["code"],))
        con.commit()
        return jsonify(order_dict(con, con.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone())), 201
    finally:
        con.close()


@app.get("/api/orders")
def list_orders():
    status = request.args.get("status")
    if status is not None and status not in STATUSES:
        return err(400, "invalid status")
    try:
        page = int(request.args.get("page", 1))
        per_page = int(request.args.get("per_page", 10))
    except ValueError:
        return err(400, "invalid paging")
    if page < 1 or not 1 <= per_page <= 50:
        return err(400, "invalid paging")
    con = get_db()
    try:
        where, args = ("WHERE status=?", (status,)) if status else ("", ())
        total = con.execute(f"SELECT COUNT(*) FROM orders {where}", args).fetchone()[0]
        rows = con.execute(f"SELECT * FROM orders {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                           args + (per_page, (page - 1) * per_page)).fetchall()
        return jsonify({"items": [order_dict(con, r) for r in rows], "total": total, "page": page, "per_page": per_page})
    finally:
        con.close()


@app.get("/api/orders/<int:oid>")
def get_order(oid):
    con = get_db()
    try:
        r = con.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        return jsonify(order_dict(con, r)) if r else err(404, "unknown order")
    finally:
        con.close()


def transition(oid, frm, to):
    con = get_db()
    try:
        r = con.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        if not r:
            return err(404, "unknown order")
        if r["status"] != frm:
            return err(409, f"order is {r['status']}")
        con.execute("UPDATE orders SET status=? WHERE id=?", (to, oid))
        con.commit()
        return jsonify(order_dict(con, con.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()))
    finally:
        con.close()


@app.post("/api/orders/<int:oid>/pay")
def pay(oid):
    return transition(oid, "pending", "paid")


@app.post("/api/orders/<int:oid>/ship")
def ship(oid):
    return transition(oid, "paid", "shipped")


@app.post("/api/orders/<int:oid>/cancel")
def cancel(oid):
    con = get_db()
    try:
        r = con.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        if not r:
            return err(404, "unknown order")
        if r["status"] not in ("pending", "paid"):
            return err(409, f"order is {r['status']}")
        for i in con.execute("SELECT * FROM order_items WHERE order_id=?", (oid,)).fetchall():
            con.execute("UPDATE products SET stock=stock+? WHERE sku=?", (i["qty"], i["sku"]))
        if r["code"]:
            con.execute("UPDATE codes SET uses=MAX(uses-1,0) WHERE code=?", (r["code"],))
        refund = r["total_cents"] if r["status"] == "paid" else 0
        con.execute("UPDATE orders SET status='cancelled', refunded_cents=? WHERE id=?", (refund, oid))
        con.commit()
        return jsonify(order_dict(con, con.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()))
    finally:
        con.close()


@app.post("/api/orders/<int:oid>/return")
def return_item(oid):
    d = request.get_json(silent=True)
    con = get_db()
    try:
        r = con.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        if not r:
            return err(404, "unknown order")
        if r["status"] != "shipped":
            return err(409, f"order is {r['status']}")
        if not isinstance(d, dict) or not is_int(d.get("qty")) or d["qty"] < 1:
            return err(400, "invalid qty")
        if not isinstance(d.get("sku"), str):
            return err(400, "invalid sku")
        line = con.execute("SELECT * FROM order_items WHERE order_id=? AND sku=?", (oid, norm(d["sku"]))).fetchone()
        if not line:
            return err(404, "sku not in order")
        if d["qty"] > line["qty"] - line["returned_qty"]:
            return err(409, "quantity exceeds what can be returned")
        con.execute("UPDATE order_items SET returned_qty=returned_qty+? WHERE id=?", (d["qty"], line["id"]))
        con.execute("UPDATE products SET stock=stock+? WHERE sku=?", (d["qty"], line["sku"]))
        con.execute("UPDATE orders SET refunded_cents=refunded_cents+? WHERE id=?", (line["unit_price_cents"] * d["qty"], oid))
        left = con.execute("SELECT COUNT(*) FROM order_items WHERE order_id=? AND returned_qty<qty", (oid,)).fetchone()[0]
        if left == 0:
            con.execute("UPDATE orders SET status='returned' WHERE id=?", (oid,))
        con.commit()
        return jsonify(order_dict(con, con.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()))
    finally:
        con.close()
