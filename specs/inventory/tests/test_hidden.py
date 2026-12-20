def product(client, name="Widget", sku="W-1", quantity=5):
    return client.post("/api/products", json={"name": name, "sku": sku, "quantity": quantity})


def adjust(client, pid, delta, reason="because"):
    return client.post(f"/api/products/{pid}/adjust", json={"delta": delta, "reason": reason})


def test_create_product(client):
    r = product(client)
    b = r.get_json()
    assert r.status_code == 201 and b["name"] == "Widget" and b["sku"] == "W-1" and b["quantity"] == 5
    assert isinstance(b["id"], int)


def test_create_trims_name_and_sku(client):
    b = product(client, name="  Gadget ", sku=" G-9 ").get_json()
    assert b["name"] == "Gadget" and b["sku"] == "G-9"


def test_create_blank_name(client):
    assert product(client, name=" ").status_code == 400


def test_create_blank_sku(client):
    assert product(client, sku="").status_code == 400


def test_create_negative_quantity(client):
    assert product(client, quantity=-1).status_code == 400


def test_create_string_quantity(client):
    assert product(client, quantity="5").status_code == 400


def test_create_boolean_quantity(client):
    assert product(client, quantity=True).status_code == 400


def test_create_zero_quantity_is_fine(client):
    assert product(client, quantity=0).status_code == 201


def test_duplicate_sku(client):
    assert product(client).status_code == 201
    assert product(client, name="Other").status_code == 409
    assert product(client, name="Other", sku="  W-1 ").status_code == 409


def test_list_ordered_by_id(client):
    a = product(client, sku="A").get_json()["id"]
    b = product(client, sku="B").get_json()["id"]
    assert [p["id"] for p in client.get("/api/products").get_json()] == [a, b]


def test_list_max_quantity_filter(client):
    product(client, sku="A", quantity=1)
    product(client, sku="B", quantity=5)
    product(client, sku="C", quantity=3)
    got = client.get("/api/products?max_quantity=3").get_json()
    assert sorted(p["sku"] for p in got) == ["A", "C"]


def test_list_max_quantity_invalid(client):
    assert client.get("/api/products?max_quantity=lots").status_code == 400


def test_get_unknown_product(client):
    assert client.get("/api/products/999").status_code == 404


def test_adjust_up_and_down(client):
    pid = product(client, quantity=5).get_json()["id"]
    assert adjust(client, pid, -2).get_json()["quantity"] == 3
    assert adjust(client, pid, 10).get_json()["quantity"] == 13
    assert client.get(f"/api/products/{pid}").get_json()["quantity"] == 13


def test_adjust_below_zero_rejected_and_unchanged(client):
    pid = product(client, quantity=2).get_json()["id"]
    assert adjust(client, pid, -3).status_code == 409
    assert client.get(f"/api/products/{pid}").get_json()["quantity"] == 2


def test_adjust_down_to_exactly_zero(client):
    pid = product(client, quantity=2).get_json()["id"]
    r = adjust(client, pid, -2)
    assert r.status_code == 200 and r.get_json()["quantity"] == 0


def test_adjust_zero_delta(client):
    pid = product(client).get_json()["id"]
    assert adjust(client, pid, 0).status_code == 400


def test_adjust_boolean_delta(client):
    pid = product(client).get_json()["id"]
    assert adjust(client, pid, True).status_code == 400


def test_adjust_blank_reason(client):
    pid = product(client).get_json()["id"]
    assert adjust(client, pid, 1, reason=" ").status_code == 400


def test_adjust_unknown_product(client):
    assert adjust(client, 999, 1).status_code == 404


def test_movements_in_order_with_balance(client):
    pid = product(client, quantity=5).get_json()["id"]
    adjust(client, pid, -2, "sold")
    adjust(client, pid, 10, "restock")
    got = client.get(f"/api/products/{pid}/movements").get_json()
    assert [(m["delta"], m["reason"], m["quantity_after"]) for m in got] == [(-2, "sold", 3), (10, "restock", 13)]


def test_rejected_adjustment_is_not_recorded(client):
    pid = product(client, quantity=1).get_json()["id"]
    adjust(client, pid, -5)
    assert client.get(f"/api/products/{pid}/movements").get_json() == []


def test_movements_unknown_product(client):
    assert client.get("/api/products/999/movements").status_code == 404
