def mk(client, title="T", h=1, deps=None):
    body = {"title": title, "estimate_hours": h}
    if deps is not None:
        body["depends_on"] = deps
    r = client.post("/api/tasks", json=body)
    assert r.status_code == 201, r.get_data(as_text=True)
    return r.get_json()["id"]


def get(client, i):
    return client.get(f"/api/tasks/{i}").get_json()


def plan(client):
    return client.get("/api/plan").get_json()


def test_create_task(client):
    r = client.post("/api/tasks", json={"title": "  Design ", "estimate_hours": 4})
    b = r.get_json()
    assert r.status_code == 201 and b["title"] == "Design" and b["depends_on"] == [] and b["dependents"] == [] and b["status"] == "ready"
    assert b["estimate_hours"] == 4


def test_task_validation(client):
    for body in ({"title": " ", "estimate_hours": 1}, {"estimate_hours": 1}, {"title": 5, "estimate_hours": 1},
                 {"title": "a", "estimate_hours": 0}, {"title": "a", "estimate_hours": 1001}, {"title": "a", "estimate_hours": True},
                 {"title": "a", "estimate_hours": "3"}, {"title": "a", "estimate_hours": 1.5}, {"title": "a"},
                 {"title": "a", "estimate_hours": 1, "depends_on": "1"}, {"title": "a", "estimate_hours": 1, "depends_on": [True]},
                 {"title": "a", "estimate_hours": 1, "depends_on": ["1"]}):
        assert client.post("/api/tasks", json=body).status_code == 400, body
    assert client.post("/api/tasks", json={"title": "a", "estimate_hours": 1000}).status_code == 201
    assert client.post("/api/tasks", json={"title": "a", "estimate_hours": 1}).status_code == 201


def test_unknown_dependency_on_create(client):
    assert client.post("/api/tasks", json={"title": "a", "estimate_hours": 1, "depends_on": [9]}).status_code == 404
    assert client.get("/api/tasks").get_json() == []


def test_validation_before_unknown_dependency(client):
    assert client.post("/api/tasks", json={"title": "a", "estimate_hours": 0, "depends_on": [9]}).status_code == 400


def test_dependencies_sorted_and_deduplicated(client):
    a, b, c = mk(client), mk(client), mk(client)
    t = get(client, mk(client, deps=[c, a, a, b]))
    assert t["depends_on"] == [a, b, c]
    assert get(client, a)["dependents"] == [t["id"]]


def test_status_blocked_ready(client):
    a = mk(client)
    b = mk(client, deps=[a])
    assert get(client, a)["status"] == "ready" and get(client, b)["status"] == "blocked"
    client.post(f"/api/tasks/{a}/complete")
    assert get(client, a)["status"] == "done" and get(client, b)["status"] == "ready"


def test_blocked_until_all_dependencies_done(client):
    a, b = mk(client), mk(client)
    c = mk(client, deps=[a, b])
    client.post(f"/api/tasks/{a}/complete")
    assert get(client, c)["status"] == "blocked"
    client.post(f"/api/tasks/{b}/complete")
    assert get(client, c)["status"] == "ready"


def test_get_unknown_task(client):
    assert client.get("/api/tasks/9").status_code == 404


def test_list_and_status_filter(client):
    a = mk(client)
    b = mk(client, deps=[a])
    c = mk(client)
    client.post(f"/api/tasks/{c}/complete")
    assert [t["id"] for t in client.get("/api/tasks").get_json()] == [a, b, c]
    assert [t["id"] for t in client.get("/api/tasks?status=ready").get_json()] == [a]
    assert [t["id"] for t in client.get("/api/tasks?status=blocked").get_json()] == [b]
    assert [t["id"] for t in client.get("/api/tasks?status=done").get_json()] == [c]
    assert client.get("/api/tasks?status=weird").status_code == 400


def test_complete_rules(client):
    a = mk(client)
    b = mk(client, deps=[a])
    assert client.post(f"/api/tasks/{b}/complete").status_code == 409
    assert client.post(f"/api/tasks/{a}/complete").get_json()["status"] == "done"
    assert client.post(f"/api/tasks/{a}/complete").status_code == 409
    assert client.post("/api/tasks/99/complete").status_code == 404
    assert get(client, b)["status"] == "ready"


def test_reopen_rules(client):
    a = mk(client)
    b = mk(client, deps=[a])
    assert client.post(f"/api/tasks/{a}/reopen").status_code == 409
    client.post(f"/api/tasks/{a}/complete")
    client.post(f"/api/tasks/{b}/complete")
    assert client.post(f"/api/tasks/{a}/reopen").status_code == 409
    assert get(client, a)["status"] == "done"
    assert client.post(f"/api/tasks/{b}/reopen").get_json()["status"] == "ready"
    assert client.post(f"/api/tasks/{a}/reopen").get_json()["status"] == "ready"
    assert client.post("/api/tasks/99/reopen").status_code == 404


def test_reopen_makes_blocked_when_dependency_open(client):
    a = mk(client)
    b = mk(client)
    c = mk(client, deps=[a, b])
    client.post(f"/api/tasks/{a}/complete")
    client.post(f"/api/tasks/{b}/complete")
    client.post(f"/api/tasks/{c}/complete")
    client.post(f"/api/tasks/{c}/reopen")
    assert get(client, c)["status"] == "ready"
    d = mk(client, deps=[a])
    client.post(f"/api/tasks/{d}/complete")
    assert client.post(f"/api/tasks/{a}/reopen").status_code == 409


def test_delete_rules(client):
    a = mk(client)
    b = mk(client, deps=[a])
    assert client.delete(f"/api/tasks/{a}").status_code == 409
    r = client.delete(f"/api/tasks/{b}")
    assert r.status_code == 204 and r.get_data() == b""
    assert get(client, a)["dependents"] == []
    assert client.delete(f"/api/tasks/{a}").status_code == 204
    assert client.delete(f"/api/tasks/{a}").status_code == 404
    assert client.get(f"/api/tasks/{a}").status_code == 404


def test_delete_blocked_even_by_done_dependent(client):
    a = mk(client)
    b = mk(client, deps=[a])
    client.post(f"/api/tasks/{a}/complete")
    client.post(f"/api/tasks/{b}/complete")
    assert client.delete(f"/api/tasks/{a}").status_code == 409


def test_set_dependencies(client):
    a, b, c = mk(client), mk(client), mk(client)
    r = client.put(f"/api/tasks/{c}/dependencies", json={"depends_on": [b, a, a]})
    assert r.status_code == 200 and r.get_json()["depends_on"] == [a, b] and r.get_json()["status"] == "blocked"
    r = client.put(f"/api/tasks/{c}/dependencies", json={"depends_on": []})
    assert r.get_json()["depends_on"] == [] and r.get_json()["status"] == "ready"
    assert get(client, a)["dependents"] == []


def test_set_dependencies_validation_order(client):
    a = mk(client)
    assert client.put("/api/tasks/99/dependencies", json={"depends_on": "x"}).status_code == 404
    assert client.put(f"/api/tasks/{a}/dependencies", json={"depends_on": "x"}).status_code == 400
    assert client.put(f"/api/tasks/{a}/dependencies", json={"depends_on": [True]}).status_code == 400
    assert client.put(f"/api/tasks/{a}/dependencies", json={}).status_code == 400
    assert client.put(f"/api/tasks/{a}/dependencies", json={"depends_on": [99]}).status_code == 404
    client.post(f"/api/tasks/{a}/complete")
    assert client.put(f"/api/tasks/{a}/dependencies", json={"depends_on": []}).status_code == 409


def test_unknown_dependency_before_done_check_before_cycle(client):
    a = mk(client)
    client.post(f"/api/tasks/{a}/complete")
    assert client.put(f"/api/tasks/{a}/dependencies", json={"depends_on": [a]}).status_code == 409
    assert client.put(f"/api/tasks/{a}/dependencies", json={"depends_on": [a, 99]}).status_code == 404


def test_self_dependency_is_a_cycle(client):
    a = mk(client)
    r = client.put(f"/api/tasks/{a}/dependencies", json={"depends_on": [a]})
    assert r.status_code == 409 and r.get_json()["cycle"] == [a, a]
    assert get(client, a)["depends_on"] == []


def test_two_task_cycle(client):
    a = mk(client)
    b = mk(client, deps=[a])
    r = client.put(f"/api/tasks/{a}/dependencies", json={"depends_on": [b]})
    assert r.status_code == 409 and r.get_json()["cycle"] == [a, b, a]
    assert get(client, a)["depends_on"] == []


def test_long_cycle_reported_in_order(client):
    a = mk(client)
    b = mk(client, deps=[a])
    c = mk(client, deps=[b])
    d = mk(client, deps=[c])
    r = client.put(f"/api/tasks/{a}/dependencies", json={"depends_on": [d]})
    assert r.status_code == 409 and r.get_json()["cycle"] == [a, d, c, b, a]


def test_cycle_search_prefers_lowest_ids(client):
    a = mk(client)
    b = mk(client, deps=[a])
    c = mk(client, deps=[a])
    d = mk(client, deps=[b, c])
    r = client.put(f"/api/tasks/{a}/dependencies", json={"depends_on": [d]})
    assert r.get_json()["cycle"] == [a, d, b, a]


def test_failed_dependency_change_changes_nothing(client):
    a = mk(client)
    b = mk(client, deps=[a])
    c = mk(client)
    client.put(f"/api/tasks/{a}/dependencies", json={"depends_on": [b, c]})
    assert get(client, a)["depends_on"] == [] and get(client, b)["depends_on"] == [a]


def test_non_cycle_diamond_allowed(client):
    a = mk(client)
    b = mk(client, deps=[a])
    c = mk(client, deps=[a])
    d = mk(client)
    assert client.put(f"/api/tasks/{d}/dependencies", json={"depends_on": [b, c]}).status_code == 200


def test_plan_empty(client):
    assert plan(client) == {"order": [], "duration_hours": 0, "critical_path": []}


def test_plan_single_task(client):
    a = mk(client, h=5)
    p = plan(client)
    assert p["duration_hours"] == 5 and p["critical_path"] == [a]
    assert p["order"] == [{"id": a, "title": "T", "estimate_hours": 5, "earliest_start": 0, "earliest_finish": 5}]


def test_plan_chain(client):
    a = mk(client, h=4)
    b = mk(client, h=10, deps=[a])
    c = mk(client, h=2, deps=[b])
    p = plan(client)
    assert [(o["id"], o["earliest_start"], o["earliest_finish"]) for o in p["order"]] == [(a, 0, 4), (b, 4, 14), (c, 14, 16)]
    assert p["duration_hours"] == 16 and p["critical_path"] == [a, b, c]


def test_plan_parallel_start_uses_longest_predecessor(client):
    a = mk(client, h=3)
    b = mk(client, h=8)
    c = mk(client, h=2, deps=[a, b])
    p = {o["id"]: o for o in plan(client)["order"]}
    assert p[c]["earliest_start"] == 8 and p[c]["earliest_finish"] == 10
    assert plan(client)["critical_path"] == [b, c]


def test_plan_order_takes_lowest_available_id(client):
    a = mk(client, h=1)
    b = mk(client, h=1, deps=[a])
    c = mk(client, h=1)
    d = mk(client, h=1, deps=[c])
    assert [o["id"] for o in plan(client)["order"]] == [a, b, c, d]


def test_plan_order_when_low_id_depends_on_high_id(client):
    a = mk(client)
    b = mk(client)
    client.put(f"/api/tasks/{a}/dependencies", json={"depends_on": [b]})
    c = mk(client)
    assert [o["id"] for o in plan(client)["order"]] == [b, a, c]


def test_plan_ignores_done_tasks(client):
    a = mk(client, h=100)
    b = mk(client, h=3, deps=[a])
    c = mk(client, h=4, deps=[b])
    client.post(f"/api/tasks/{a}/complete")
    p = plan(client)
    assert [o["id"] for o in p["order"]] == [b, c]
    assert p["order"][0]["earliest_start"] == 0 and p["duration_hours"] == 7 and p["critical_path"] == [b, c]


def test_plan_critical_path_tie_breaks(client):
    a = mk(client, h=5)
    b = mk(client, h=5)
    c = mk(client, h=1, deps=[a, b])
    d = mk(client, h=1, deps=[a, b])
    p = plan(client)
    assert p["duration_hours"] == 6 and p["critical_path"] == [a, c]


def test_plan_ties_for_last_task_use_lowest_id(client):
    a = mk(client, h=7)
    b = mk(client, h=7)
    assert plan(client)["critical_path"] == [a]


def test_plan_critical_path_follows_matching_predecessor(client):
    a = mk(client, h=2)
    b = mk(client, h=6, deps=[a])
    c = mk(client, h=1, deps=[a])
    d = mk(client, h=1, deps=[c])
    e = mk(client, h=3, deps=[b, d])
    p = plan(client)
    assert p["duration_hours"] == 11 and p["critical_path"] == [a, b, e]


def test_plan_after_everything_done(client):
    a = mk(client)
    client.post(f"/api/tasks/{a}/complete")
    assert plan(client) == {"order": [], "duration_hours": 0, "critical_path": []}


def test_plan_reflects_reopen_and_delete(client):
    a = mk(client, h=2)
    b = mk(client, h=3, deps=[a])
    client.post(f"/api/tasks/{a}/complete")
    assert plan(client)["duration_hours"] == 3
    client.post(f"/api/tasks/{a}/reopen")
    assert plan(client)["duration_hours"] == 5
    client.delete(f"/api/tasks/{b}")
    assert plan(client)["duration_hours"] == 2


def test_dependent_lists_update(client):
    a = mk(client)
    b = mk(client, deps=[a])
    c = mk(client, deps=[a])
    assert get(client, a)["dependents"] == [b, c]
    client.delete(f"/api/tasks/{b}")
    assert get(client, a)["dependents"] == [c]
