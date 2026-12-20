def book(client, title="Dune", author="Herbert", copies=1):
    return client.post("/api/books", json={"title": title, "author": author, "copies": copies})


def member(client, name="Ann"):
    return client.post("/api/members", json={"name": name}).get_json()["id"]


def borrow(client, book_id, member_id):
    return client.post("/api/loans", json={"book_id": book_id, "member_id": member_id})


def test_add_book(client):
    r = book(client, copies=3)
    b = r.get_json()
    assert r.status_code == 201 and b["copies"] == 3 and b["available"] == 3 and b["title"] == "Dune"


def test_add_book_blank_title(client):
    assert book(client, title=" ").status_code == 400


def test_add_book_blank_author(client):
    assert book(client, author="").status_code == 400


def test_add_book_zero_copies(client):
    assert book(client, copies=0).status_code == 400


def test_add_book_string_copies(client):
    assert book(client, copies="2").status_code == 400


def test_list_books_ordered(client):
    a = book(client, "A").get_json()["id"]
    b = book(client, "B").get_json()["id"]
    assert [x["id"] for x in client.get("/api/books").get_json()] == [a, b]


def test_get_book(client):
    bid = book(client).get_json()["id"]
    r = client.get(f"/api/books/{bid}")
    assert r.status_code == 200 and r.get_json()["id"] == bid


def test_get_book_unknown(client):
    assert client.get("/api/books/999").status_code == 404


def test_add_member(client):
    r = client.post("/api/members", json={"name": "Ann"})
    assert r.status_code == 201 and r.get_json()["name"] == "Ann"


def test_add_member_blank(client):
    assert client.post("/api/members", json={"name": " "}).status_code == 400


def test_borrow_decrements_available(client):
    bid = book(client, copies=2).get_json()["id"]
    r = borrow(client, bid, member(client))
    loan = r.get_json()
    assert r.status_code == 201 and loan["returned"] is False and loan["book_id"] == bid
    assert client.get(f"/api/books/{bid}").get_json()["available"] == 1


def test_borrow_unknown_book(client):
    assert borrow(client, 999, member(client)).status_code == 404


def test_borrow_unknown_member(client):
    bid = book(client).get_json()["id"]
    assert borrow(client, bid, 999).status_code == 404


def test_borrow_no_copies_left(client):
    bid = book(client, copies=1).get_json()["id"]
    assert borrow(client, bid, member(client, "A")).status_code == 201
    assert borrow(client, bid, member(client, "B")).status_code == 409


def test_borrow_same_book_twice_by_member(client):
    bid = book(client, copies=2).get_json()["id"]
    m = member(client)
    assert borrow(client, bid, m).status_code == 201
    assert borrow(client, bid, m).status_code == 409


def test_return_restores_availability(client):
    bid = book(client, copies=1).get_json()["id"]
    m = member(client)
    lid = borrow(client, bid, m).get_json()["id"]
    r = client.post(f"/api/loans/{lid}/return")
    assert r.status_code == 200 and r.get_json()["returned"] is True
    assert client.get(f"/api/books/{bid}").get_json()["available"] == 1
    assert borrow(client, bid, m).status_code == 201  # can borrow again after returning


def test_return_unknown_loan(client):
    assert client.post("/api/loans/999/return").status_code == 404


def test_return_twice(client):
    bid = book(client).get_json()["id"]
    lid = borrow(client, bid, member(client)).get_json()["id"]
    client.post(f"/api/loans/{lid}/return")
    assert client.post(f"/api/loans/{lid}/return").status_code == 409


def test_index_page(client):
    r = client.get("/")
    assert r.status_code == 200 and b"<html" in r.data.lower()
