def post(client, title="Hello", body="World"):
    return client.post("/api/posts", json={"title": title, "body": body})


def comment(client, pid, author="Ann", text="Nice"):
    return client.post(f"/api/posts/{pid}/comments", json={"author": author, "text": text})


def test_create_post(client):
    r = post(client)
    b = r.get_json()
    assert r.status_code == 201 and b["title"] == "Hello" and b["body"] == "World" and b["comment_count"] == 0
    assert isinstance(b["id"], int)


def test_create_post_trims_title(client):
    assert post(client, title="  Padded  ").get_json()["title"] == "Padded"


def test_create_post_blank_title(client):
    assert post(client, title="   ").status_code == 400


def test_create_post_blank_body(client):
    assert post(client, body="").status_code == 400


def test_create_post_non_string_title(client):
    assert post(client, title=123).status_code == 400


def test_list_newest_first(client):
    a = post(client, "A").get_json()["id"]
    b = post(client, "B").get_json()["id"]
    assert [p["id"] for p in client.get("/api/posts").get_json()] == [b, a]


def test_list_has_comment_counts(client):
    pid = post(client).get_json()["id"]
    comment(client, pid)
    comment(client, pid)
    assert client.get("/api/posts").get_json()[0]["comment_count"] == 2


def test_get_post_comments_oldest_first(client):
    pid = post(client).get_json()["id"]
    c1 = comment(client, pid, text="first").get_json()["id"]
    c2 = comment(client, pid, text="second").get_json()["id"]
    body = client.get(f"/api/posts/{pid}").get_json()
    assert body["title"] == "Hello" and [c["id"] for c in body["comments"]] == [c1, c2]
    assert set(body["comments"][0]) >= {"id", "post_id", "author", "text"}


def test_get_unknown_post(client):
    assert client.get("/api/posts/999").status_code == 404


def test_add_comment(client):
    pid = post(client).get_json()["id"]
    r = comment(client, pid)
    b = r.get_json()
    assert r.status_code == 201 and b["post_id"] == pid and b["author"] == "Ann" and b["text"] == "Nice"


def test_add_comment_unknown_post(client):
    assert comment(client, 999).status_code == 404


def test_add_comment_blank_author(client):
    pid = post(client).get_json()["id"]
    assert comment(client, pid, author=" ").status_code == 400


def test_add_comment_blank_text(client):
    pid = post(client).get_json()["id"]
    assert comment(client, pid, text="").status_code == 400


def test_add_comment_length_limit(client):
    pid = post(client).get_json()["id"]
    assert comment(client, pid, text="x" * 500).status_code == 201
    assert comment(client, pid, text="x" * 501).status_code == 400


def test_delete_comment_updates_count(client):
    pid = post(client).get_json()["id"]
    cid = comment(client, pid).get_json()["id"]
    assert client.delete(f"/api/comments/{cid}").status_code == 204
    assert client.get(f"/api/posts/{pid}").get_json()["comments"] == []
    assert client.get("/api/posts").get_json()[0]["comment_count"] == 0


def test_delete_unknown_comment(client):
    assert client.delete("/api/comments/999").status_code == 404


def test_delete_post_removes_its_comments(client):
    pid = post(client).get_json()["id"]
    cid = comment(client, pid).get_json()["id"]
    assert client.delete(f"/api/posts/{pid}").status_code == 204
    assert client.get(f"/api/posts/{pid}").status_code == 404
    assert client.delete(f"/api/comments/{cid}").status_code == 404


def test_delete_unknown_post(client):
    assert client.delete("/api/posts/999").status_code == 404
