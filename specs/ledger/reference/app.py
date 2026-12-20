import os
import sqlite3

from flask import Flask, jsonify, request, send_from_directory

app = Flask(__name__)
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
CURRENCIES = ("USD", "EUR", "JOD")


def get_db():
    con = sqlite3.connect(os.environ["DB_PATH"])
    con.row_factory = sqlite3.Row
    return con


def err(status, msg):
    return jsonify({"error": msg}), status


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def acct(r):
    return {"id": r["id"], "name": r["name"], "currency": r["currency"], "balance_cents": r["balance_cents"],
            "overdraft_limit_cents": r["overdraft_limit_cents"], "status": r["status"]}


def transfer(r):
    return {"id": r["id"], "kind": r["kind"], "from_id": r["from_id"], "to_id": r["to_id"], "amount_cents": r["amount_cents"],
            "fee_cents": r["fee_cents"], "key": r["idem_key"], "status": r["status"], "reverses": r["reverses"],
            "reversed_by": r["reversed_by"]}


def post_entry(con, account_id, typ, amount, transfer_id=None):
    con.execute("UPDATE accounts SET balance_cents = balance_cents + ? WHERE id=?", (amount, account_id))
    bal = con.execute("SELECT balance_cents FROM accounts WHERE id=?", (account_id,)).fetchone()[0]
    con.execute("INSERT INTO entries (account_id,type,amount_cents,balance_after_cents,transfer_id) VALUES (?,?,?,?,?)",
                (account_id, typ, amount, bal, transfer_id))


def get_account(con, aid):
    return con.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()


@app.get("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.post("/api/accounts")
def create_account():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        return err(400, "JSON object required")
    if not isinstance(d.get("name"), str) or not d["name"].strip():
        return err(400, "invalid name")
    if d.get("currency") not in CURRENCIES:
        return err(400, "invalid currency")
    od = d.get("overdraft_limit_cents", 0)
    if not is_int(od) or od < 0:
        return err(400, "invalid overdraft_limit_cents")
    con = get_db()
    try:
        cur = con.execute("INSERT INTO accounts (name,currency,overdraft_limit_cents) VALUES (?,?,?)",
                          (d["name"].strip(), d["currency"], od))
        con.commit()
        return jsonify(acct(get_account(con, cur.lastrowid))), 201
    finally:
        con.close()


@app.get("/api/accounts")
def list_accounts():
    con = get_db()
    try:
        return jsonify([acct(r) for r in con.execute("SELECT * FROM accounts ORDER BY id")])
    finally:
        con.close()


@app.get("/api/accounts/<int:aid>")
def get_one(aid):
    con = get_db()
    try:
        r = get_account(con, aid)
        return jsonify(acct(r)) if r else err(404, "unknown account")
    finally:
        con.close()


def money_op(aid, sign, typ):
    d = request.get_json(silent=True)
    con = get_db()
    try:
        a = get_account(con, aid)
        if not a:
            return err(404, "unknown account")
        if not isinstance(d, dict) or not is_int(d.get("amount_cents")) or d["amount_cents"] < 1:
            return err(400, "invalid amount_cents")
        if a["status"] != "open":
            return err(409, "account closed")
        amt = d["amount_cents"]
        if sign < 0 and a["balance_cents"] - amt < -a["overdraft_limit_cents"]:
            return err(409, "insufficient funds")
        post_entry(con, aid, typ, sign * amt)
        con.commit()
        return jsonify(acct(get_account(con, aid)))
    finally:
        con.close()


@app.post("/api/accounts/<int:aid>/deposit")
def deposit(aid):
    return money_op(aid, 1, "deposit")


@app.post("/api/accounts/<int:aid>/withdraw")
def withdraw(aid):
    return money_op(aid, -1, "withdrawal")


@app.post("/api/accounts/<int:aid>/close")
def close(aid):
    con = get_db()
    try:
        a = get_account(con, aid)
        if not a:
            return err(404, "unknown account")
        if a["status"] == "closed":
            return err(409, "already closed")
        if a["balance_cents"] != 0:
            return err(409, "balance must be 0")
        con.execute("UPDATE accounts SET status='closed' WHERE id=?", (aid,))
        con.commit()
        return jsonify(acct(get_account(con, aid)))
    finally:
        con.close()


@app.post("/api/transfers")
def create_transfer():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        return err(400, "JSON object required")
    f, t, amt, key = d.get("from_id"), d.get("to_id"), d.get("amount_cents"), d.get("key")
    if not (is_int(f) and is_int(t) and is_int(amt)) or amt < 1:
        return err(400, "invalid ids or amount")
    if not isinstance(key, str) or not key.strip() or len(key) > 64:
        return err(400, "invalid key")
    if f == t:
        return err(400, "same account")
    con = get_db()
    try:
        prev = con.execute("SELECT * FROM transfers WHERE idem_key=?", (key,)).fetchone()
        if prev:
            if (prev["from_id"], prev["to_id"], prev["amount_cents"]) == (f, t, amt):
                return jsonify(transfer(prev)), 200
            return err(409, "idempotency key reused with different details")
        a, b = get_account(con, f), get_account(con, t)
        if not a or not b:
            return err(404, "unknown account")
        if a["currency"] != b["currency"]:
            return err(400, "currency mismatch")
        if a["status"] != "open" or b["status"] != "open":
            return err(409, "account closed")
        fee = amt // 200
        if a["balance_cents"] - amt - fee < -a["overdraft_limit_cents"]:
            return err(409, "insufficient funds")
        cur = con.execute("INSERT INTO transfers (kind,from_id,to_id,amount_cents,fee_cents,idem_key) VALUES ('transfer',?,?,?,?,?)",
                          (f, t, amt, fee, key))
        tid = cur.lastrowid
        post_entry(con, f, "transfer_out", -amt, tid)
        if fee:
            post_entry(con, f, "fee", -fee, tid)
        post_entry(con, t, "transfer_in", amt, tid)
        con.commit()
        return jsonify(transfer(con.execute("SELECT * FROM transfers WHERE id=?", (tid,)).fetchone())), 201
    finally:
        con.close()


@app.get("/api/transfers/<int:tid>")
def get_transfer(tid):
    con = get_db()
    try:
        r = con.execute("SELECT * FROM transfers WHERE id=?", (tid,)).fetchone()
        return jsonify(transfer(r)) if r else err(404, "unknown transfer")
    finally:
        con.close()


@app.post("/api/transfers/<int:tid>/reverse")
def reverse(tid):
    con = get_db()
    try:
        r = con.execute("SELECT * FROM transfers WHERE id=?", (tid,)).fetchone()
        if not r:
            return err(404, "unknown transfer")
        if r["status"] == "reversed" or r["kind"] == "reversal":
            return err(409, "cannot reverse")
        sender, receiver = get_account(con, r["from_id"]), get_account(con, r["to_id"])
        if sender["status"] != "open" or receiver["status"] != "open":
            return err(409, "account closed")
        if receiver["balance_cents"] - r["amount_cents"] < -receiver["overdraft_limit_cents"]:
            return err(409, "receiver cannot return the funds")
        cur = con.execute("INSERT INTO transfers (kind,from_id,to_id,amount_cents,fee_cents,reverses) VALUES ('reversal',?,?,?,0,?)",
                          (r["to_id"], r["from_id"], r["amount_cents"], tid))
        rid = cur.lastrowid
        post_entry(con, r["to_id"], "reversal_out", -r["amount_cents"], rid)
        post_entry(con, r["from_id"], "reversal_in", r["amount_cents"], rid)
        if r["fee_cents"]:
            post_entry(con, r["from_id"], "fee_refund", r["fee_cents"], rid)
        con.execute("UPDATE transfers SET status='reversed', reversed_by=? WHERE id=?", (rid, tid))
        con.commit()
        return jsonify(transfer(con.execute("SELECT * FROM transfers WHERE id=?", (tid,)).fetchone()))
    finally:
        con.close()


@app.get("/api/accounts/<int:aid>/statement")
def statement(aid):
    try:
        limit = int(request.args.get("limit", 20))
        before = request.args.get("before_id")
        before = int(before) if before is not None else None
    except ValueError:
        return err(400, "invalid parameters")
    if not 1 <= limit <= 100:
        return err(400, "invalid limit")
    con = get_db()
    try:
        if not get_account(con, aid):
            return err(404, "unknown account")
        q, args = "SELECT * FROM entries WHERE account_id=?", [aid]
        if before is not None:
            q += " AND id<?"
            args.append(before)
        rows = con.execute(q + " ORDER BY id DESC LIMIT ?", args + [limit + 1]).fetchall()
        more = len(rows) > limit
        rows = rows[:limit]
        out = [{"id": e["id"], "type": e["type"], "amount_cents": e["amount_cents"],
                "balance_after_cents": e["balance_after_cents"], "transfer_id": e["transfer_id"]} for e in rows]
        return jsonify({"entries": out, "next_before_id": rows[-1]["id"] if more else None})
    finally:
        con.close()


@app.get("/api/summary")
def summary():
    con = get_db()
    try:
        bal = {c: 0 for c in CURRENCIES}
        fees = {c: 0 for c in CURRENCIES}
        for r in con.execute("SELECT currency, SUM(balance_cents) s FROM accounts GROUP BY currency"):
            bal[r["currency"]] = r["s"]
        for r in con.execute("SELECT a.currency c, SUM(-e.amount_cents) s FROM entries e JOIN accounts a ON a.id=e.account_id "
                             "WHERE e.type IN ('fee','fee_refund') GROUP BY a.currency"):
            fees[r["c"]] = r["s"]
        return jsonify({"balances_cents": bal, "fees_collected_cents": fees})
    finally:
        con.close()
