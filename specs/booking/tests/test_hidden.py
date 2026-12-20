def room(client, name="Blue", capacity=2):
    return client.post("/api/rooms", json={"name": name, "capacity": capacity})


def book(client, rid, start="2027-01-10", end="2027-01-12", guest="Ann", guests=1):
    return client.post("/api/bookings", json={"room_id": rid, "guest": guest, "start": start, "end": end, "guests": guests})


def rid_of(client, **kw):
    return room(client, **kw).get_json()["id"]


def test_create_room(client):
    r = room(client)
    b = r.get_json()
    assert r.status_code == 201 and b["name"] == "Blue" and b["capacity"] == 2 and isinstance(b["id"], int)


def test_create_room_blank_name(client):
    assert room(client, name="  ").status_code == 400


def test_create_room_zero_capacity(client):
    assert room(client, capacity=0).status_code == 400


def test_create_room_string_capacity(client):
    assert room(client, capacity="2").status_code == 400


def test_list_rooms_ordered(client):
    a, b = rid_of(client, name="A"), rid_of(client, name="B")
    assert [r["id"] for r in client.get("/api/rooms").get_json()] == [a, b]


def test_book_room(client):
    rid = rid_of(client)
    r = book(client, rid, guests=2)
    b = r.get_json()
    assert r.status_code == 201 and b["room_id"] == rid and b["status"] == "active" and b["guests"] == 2
    assert b["start"] == "2027-01-10" and b["end"] == "2027-01-12" and b["guest"] == "Ann"


def test_book_unknown_room(client):
    assert book(client, 999).status_code == 404


def test_book_blank_guest(client):
    assert book(client, rid_of(client), guest=" ").status_code == 400


def test_book_invalid_dates(client):
    rid = rid_of(client)
    assert book(client, rid, start="2027-13-40").status_code == 400
    assert book(client, rid, start="tomorrow").status_code == 400
    assert book(client, rid, end="2027-02-30").status_code == 400


def test_book_end_before_start(client):
    assert book(client, rid_of(client), start="2027-01-12", end="2027-01-10").status_code == 400


def test_book_end_equals_start(client):
    assert book(client, rid_of(client), start="2027-01-10", end="2027-01-10").status_code == 400


def test_book_too_many_guests(client):
    assert book(client, rid_of(client, capacity=2), guests=3).status_code == 400


def test_book_zero_guests(client):
    assert book(client, rid_of(client), guests=0).status_code == 400


def test_overlap_same_dates(client):
    rid = rid_of(client)
    assert book(client, rid).status_code == 201
    assert book(client, rid).status_code == 409


def test_overlap_partial(client):
    rid = rid_of(client)
    book(client, rid, "2027-01-10", "2027-01-15")
    assert book(client, rid, "2027-01-14", "2027-01-18").status_code == 409
    assert book(client, rid, "2027-01-08", "2027-01-11").status_code == 409


def test_overlap_contained_and_containing(client):
    rid = rid_of(client)
    book(client, rid, "2027-01-10", "2027-01-20")
    assert book(client, rid, "2027-01-12", "2027-01-14").status_code == 409
    assert book(client, rid, "2027-01-05", "2027-01-25").status_code == 409


def test_touching_bookings_do_not_overlap(client):
    rid = rid_of(client)
    assert book(client, rid, "2027-01-10", "2027-01-12").status_code == 201
    assert book(client, rid, "2027-01-12", "2027-01-14").status_code == 201
    assert book(client, rid, "2027-01-08", "2027-01-10").status_code == 201


def test_other_room_is_independent(client):
    a, b = rid_of(client, name="A"), rid_of(client, name="B")
    assert book(client, a).status_code == 201
    assert book(client, b).status_code == 201


def test_cancelled_booking_does_not_block(client):
    rid = rid_of(client)
    bid = book(client, rid).get_json()["id"]
    assert client.delete(f"/api/bookings/{bid}").status_code == 200
    assert book(client, rid).status_code == 201


def test_list_room_bookings_active_only_ordered_by_start(client):
    rid = rid_of(client)
    late = book(client, rid, "2027-03-01", "2027-03-03").get_json()["id"]
    early = book(client, rid, "2027-02-01", "2027-02-03").get_json()["id"]
    gone = book(client, rid, "2027-04-01", "2027-04-03").get_json()["id"]
    client.delete(f"/api/bookings/{gone}")
    assert [b["id"] for b in client.get(f"/api/rooms/{rid}/bookings").get_json()] == [early, late]


def test_list_bookings_unknown_room(client):
    assert client.get("/api/rooms/999/bookings").status_code == 404


def test_cancel_booking(client):
    rid = rid_of(client)
    bid = book(client, rid).get_json()["id"]
    r = client.delete(f"/api/bookings/{bid}")
    assert r.status_code == 200 and r.get_json()["status"] == "cancelled" and r.get_json()["id"] == bid


def test_cancel_twice(client):
    rid = rid_of(client)
    bid = book(client, rid).get_json()["id"]
    client.delete(f"/api/bookings/{bid}")
    assert client.delete(f"/api/bookings/{bid}").status_code == 409


def test_cancel_unknown(client):
    assert client.delete("/api/bookings/999").status_code == 404


def test_availability(client):
    rid = rid_of(client)
    book(client, rid, "2027-01-10", "2027-01-15")
    base = f"/api/rooms/{rid}/availability"
    assert client.get(f"{base}?start=2027-01-12&end=2027-01-13").get_json() == {"available": False}
    assert client.get(f"{base}?start=2027-01-15&end=2027-01-17").get_json() == {"available": True}
    assert client.get(f"{base}?start=2027-01-05&end=2027-01-10").get_json() == {"available": True}


def test_availability_bad_parameters(client):
    rid = rid_of(client)
    base = f"/api/rooms/{rid}/availability"
    assert client.get(base).status_code == 400
    assert client.get(f"{base}?start=2027-01-10").status_code == 400
    assert client.get(f"{base}?start=nope&end=2027-01-12").status_code == 400
    assert client.get(f"{base}?start=2027-01-12&end=2027-01-10").status_code == 400


def test_availability_unknown_room(client):
    assert client.get("/api/rooms/999/availability?start=2027-01-10&end=2027-01-12").status_code == 404
