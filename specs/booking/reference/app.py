import datetime
import os
import re
import sqlite3

from flask import Flask, jsonify, request, send_from_directory

app = Flask(__name__)
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def get_db():
    con = sqlite3.connect(os.environ["DB_PATH"])
    con.row_factory = sqlite3.Row
    return con


def blank(v):
    return not isinstance(v, str) or not v.strip()


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def parse_date(v):
    if not isinstance(v, str) or not DATE_RE.match(v):
        return None
    try:
        return datetime.date.fromisoformat(v)
    except ValueError:
        return None


def date_range(start, end):
    s, e = parse_date(start), parse_date(end)
    return (s, e) if s and e and e > s else None


def room_dict(row):
    return {k: row[k] for k in ("id", "name", "capacity")}


def booking_dict(row):
    return {"id": row["id"], "room_id": row["room_id"], "guest": row["guest"], "start": row["start_date"],
            "end": row["end_date"], "guests": row["guests"], "status": row["status"]}


def overlaps(con, room_id, start, end):
    return con.execute("SELECT 1 FROM bookings WHERE room_id = ? AND status = 'active' AND start_date < ? AND end_date > ?",
                       (room_id, end, start)).fetchone() is not None


@app.get("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.post("/api/rooms")
def create_room():
    d = request.get_json(silent=True) or {}
    if blank(d.get("name")) or not is_int(d.get("capacity")) or d["capacity"] < 1:
        return jsonify({"error": "invalid room"}), 400
    con = get_db()
    cur = con.execute("INSERT INTO rooms (name, capacity) VALUES (?, ?)", (d["name"].strip(), d["capacity"]))
    con.commit()
    row = con.execute("SELECT * FROM rooms WHERE id = ?", (cur.lastrowid,)).fetchone()
    con.close()
    return jsonify(room_dict(row)), 201


@app.get("/api/rooms")
def list_rooms():
    con = get_db()
    rows = con.execute("SELECT * FROM rooms ORDER BY id").fetchall()
    con.close()
    return jsonify([room_dict(r) for r in rows])


@app.post("/api/bookings")
def create_booking():
    d = request.get_json(silent=True) or {}
    con = get_db()
    room = con.execute("SELECT * FROM rooms WHERE id = ?", (d.get("room_id"),)).fetchone()
    if room is None:
        con.close()
        return jsonify({"error": "unknown room"}), 404
    guests = d.get("guests")
    if blank(d.get("guest")) or not date_range(d.get("start"), d.get("end")) or not is_int(guests) \
            or guests < 1 or guests > room["capacity"]:
        con.close()
        return jsonify({"error": "invalid booking"}), 400
    if overlaps(con, room["id"], d["start"], d["end"]):
        con.close()
        return jsonify({"error": "room is already booked for these dates"}), 409
    cur = con.execute("INSERT INTO bookings (room_id, guest, start_date, end_date, guests) VALUES (?, ?, ?, ?, ?)",
                      (room["id"], d["guest"].strip(), d["start"], d["end"], guests))
    con.commit()
    row = con.execute("SELECT * FROM bookings WHERE id = ?", (cur.lastrowid,)).fetchone()
    con.close()
    return jsonify(booking_dict(row)), 201


@app.get("/api/rooms/<int:room_id>/bookings")
def room_bookings(room_id):
    con = get_db()
    if con.execute("SELECT 1 FROM rooms WHERE id = ?", (room_id,)).fetchone() is None:
        con.close()
        return jsonify({"error": "not found"}), 404
    rows = con.execute("SELECT * FROM bookings WHERE room_id = ? AND status = 'active' ORDER BY start_date, id",
                       (room_id,)).fetchall()
    con.close()
    return jsonify([booking_dict(r) for r in rows])


@app.delete("/api/bookings/<int:booking_id>")
def cancel_booking(booking_id):
    con = get_db()
    row = con.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    if row is None:
        con.close()
        return jsonify({"error": "not found"}), 404
    if row["status"] == "cancelled":
        con.close()
        return jsonify({"error": "already cancelled"}), 409
    con.execute("UPDATE bookings SET status = 'cancelled' WHERE id = ?", (booking_id,))
    con.commit()
    row = con.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    con.close()
    return jsonify(booking_dict(row))


@app.get("/api/rooms/<int:room_id>/availability")
def availability(room_id):
    con = get_db()
    if con.execute("SELECT 1 FROM rooms WHERE id = ?", (room_id,)).fetchone() is None:
        con.close()
        return jsonify({"error": "not found"}), 404
    start, end = request.args.get("start"), request.args.get("end")
    if not date_range(start, end):
        con.close()
        return jsonify({"error": "start and end must be dates with end after start"}), 400
    free = not overlaps(con, room_id, start, end)
    con.close()
    return jsonify({"available": free})
