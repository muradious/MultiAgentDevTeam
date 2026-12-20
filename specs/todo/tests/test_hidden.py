def mk(client, title="Buy milk"):
    return client.post("/api/todos", json={"title": title})


def test_list_empty(client):
    r = client.get("/api/todos")
    assert r.status_code == 200 and r.get_json() == []


def test_create(client):
    r = mk(client)
    assert r.status_code == 201
    body = r.get_json()
    assert body["title"] == "Buy milk" and body["done"] is False and isinstance(body["id"], int)


def test_create_trims_title(client):
    assert mk(client, "  spaced  ").get_json()["title"] == "spaced"


def test_create_missing_title(client):
    r = client.post("/api/todos", json={})
    assert r.status_code == 400 and "error" in r.get_json()


def test_create_blank_title(client):
    assert mk(client, "   ").status_code == 400


def test_create_non_string_title(client):
    assert client.post("/api/todos", json={"title": 5}).status_code == 400


def test_list_ordered_by_id(client):
    a = mk(client, "a").get_json()["id"]
    b = mk(client, "b").get_json()["id"]
    ids = [t["id"] for t in client.get("/api/todos").get_json()]
    assert ids == [a, b]


def test_patch_toggle_persists(client):
    tid = mk(client).get_json()["id"]
    r = client.patch(f"/api/todos/{tid}", json={"done": True})
    assert r.status_code == 200 and r.get_json()["done"] is True
    assert client.get("/api/todos").get_json()[0]["done"] is True


def test_patch_unknown_id(client):
    assert client.patch("/api/todos/999", json={"done": True}).status_code == 404


def test_patch_invalid_done(client):
    tid = mk(client).get_json()["id"]
    assert client.patch(f"/api/todos/{tid}", json={"done": "yes"}).status_code == 400


def test_delete(client):
    tid = mk(client).get_json()["id"]
    r = client.delete(f"/api/todos/{tid}")
    assert r.status_code == 204 and r.data == b""
    assert client.get("/api/todos").get_json() == []


def test_delete_unknown_id(client):
    assert client.delete("/api/todos/999").status_code == 404


def test_index_page(client):
    r = client.get("/")
    assert r.status_code == 200 and b"<html" in r.data.lower()
