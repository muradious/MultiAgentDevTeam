def prod(client, sku="PEN", price=1000, stock=10, **kw):
    return client.post("/api/products", json={"sku": sku, "name": "Item " + sku, "price_cents": price, "stock": stock, **kw})


def code(client, c="SAVE10", kind="percent", value=10, **kw):
    return client.post("/api/codes", json={"code": c, "kind": kind, "value": value, **kw})


def order(client, items=None, country="US", date="2027-03-01", **kw):
    body = {"items": items if items is not None else [{"sku": "PEN", "qty": 1}], "country": country, "date": date}
    body.update(kw)
    return client.post("/api/orders", json=body)


def stock(client, sku="PEN"):
    return client.get(f"/api/products/{sku}").get_json()["stock"]


def test_create_product_normalises_sku(client):
    r = prod(client, sku="  ab-1 ")
    b = r.get_json()
    assert r.status_code == 201 and b["sku"] == "AB-1" and b["taxable"] is True and b["stock"] == 10


def test_product_validation(client):
    for kw in ({"sku": "bad sku!"}, {"sku": ""}, {"sku": "X" * 21}):
        assert client.post("/api/products", json={"sku": kw["sku"], "name": "n", "price_cents": 1, "stock": 1}).status_code == 400
    assert client.post("/api/products", json={"sku": "A", "name": "  ", "price_cents": 1, "stock": 1}).status_code == 400
    assert client.post("/api/products", json={"sku": "A", "name": "n", "price_cents": -1, "stock": 1}).status_code == 400
    assert client.post("/api/products", json={"sku": "A", "name": "n", "price_cents": 1, "stock": -1}).status_code == 400


def test_product_rejects_wrong_types(client):
    assert client.post("/api/products", json={"sku": "A", "name": "n", "price_cents": True, "stock": 1}).status_code == 400
    assert client.post("/api/products", json={"sku": "A", "name": "n", "price_cents": 1, "stock": 1.5}).status_code == 400
    assert client.post("/api/products", json={"sku": "A", "name": "n", "price_cents": "5", "stock": 1}).status_code == 400
    assert client.post("/api/products", json={"sku": "A", "name": "n", "price_cents": 1, "stock": 1, "taxable": "yes"}).status_code == 400
    assert client.post("/api/products", json={"sku": 5, "name": "n", "price_cents": 1, "stock": 1}).status_code == 400


def test_duplicate_sku_after_normalising(client):
    assert prod(client, sku="pen").status_code == 201
    assert prod(client, sku=" PEN ").status_code == 409


def test_get_product_case_insensitive(client):
    prod(client, sku="Pen")
    assert client.get("/api/products/ pen").get_json()["sku"] == "PEN"
    assert client.get("/api/products/NOPE").status_code == 404


def test_list_products_ordered(client):
    prod(client, sku="B")
    prod(client, sku="A")
    assert [p["sku"] for p in client.get("/api/products").get_json()] == ["B", "A"]


def test_create_code_normalises(client):
    r = code(client, c=" save10 ")
    b = r.get_json()
    assert r.status_code == 201 and b["code"] == "SAVE10" and b["uses"] == 0 and b["max_uses"] is None and b["expires_on"] is None
    assert b["min_subtotal_cents"] == 0


def test_code_validation(client):
    assert code(client, c="ab").status_code == 400
    assert code(client, c="has space").status_code == 400
    assert code(client, kind="half").status_code == 400
    assert code(client, kind="percent", value=0).status_code == 400
    assert code(client, kind="percent", value=101).status_code == 400
    assert code(client, kind="fixed", value=0).status_code == 400
    assert code(client, c="OKAY", kind="fixed", value=500).status_code == 201
    assert code(client, c="PCT100", kind="percent", value=100).status_code == 201


def test_code_optional_field_validation(client):
    assert code(client, c="AAA", min_subtotal_cents=-1).status_code == 400
    assert code(client, c="BBB", max_uses=0).status_code == 400
    assert code(client, c="CCC", max_uses=True).status_code == 400
    assert code(client, c="DDD", expires_on="2027-02-30").status_code == 400
    assert code(client, c="EEE", expires_on="soon").status_code == 400
    assert code(client, c="FFF", value=True).status_code == 400


def test_duplicate_code(client):
    code(client)
    assert code(client, c="save10").status_code == 409


def test_order_basic_us(client):
    prod(client, price=1000)
    r = order(client, items=[{"sku": "PEN", "qty": 3}])
    b = r.get_json()
    assert r.status_code == 201 and b["status"] == "pending" and b["code"] is None
    assert (b["subtotal_cents"], b["discount_cents"], b["tax_cents"], b["shipping_cents"], b["total_cents"]) == (3000, 0, 0, 500, 3500)
    assert b["items"][0] == {"sku": "PEN", "name": "Item PEN", "qty": 3, "unit_price_cents": 1000, "line_total_cents": 3000, "returned_qty": 0}
    assert b["refunded_cents"] == 0


def test_free_shipping_threshold(client):
    prod(client, price=2500)
    assert order(client, items=[{"sku": "PEN", "qty": 2}]).get_json()["shipping_cents"] == 0
    assert order(client, items=[{"sku": "PEN", "qty": 1}]).get_json()["shipping_cents"] == 500


def test_free_shipping_uses_amount_after_discount(client):
    prod(client, price=5000)
    code(client, c="TENOFF", value=10)
    b = order(client, code="TENOFF").get_json()
    assert b["discount_cents"] == 500 and b["shipping_cents"] == 500 and b["total_cents"] == 5000


def test_tax_jordan_and_germany(client):
    prod(client, price=1000)
    jo = order(client, country="JO", items=[{"sku": "PEN", "qty": 5}]).get_json()
    assert jo["tax_cents"] == 800 and jo["total_cents"] == 5800
    de = order(client, country="DE", items=[{"sku": "PEN", "qty": 5}]).get_json()
    assert de["tax_cents"] == 950 and de["total_cents"] == 5950


def test_tax_rounds_half_up(client):
    prod(client, price=250)
    assert order(client, country="JO", items=[{"sku": "PEN", "qty": 1}]).get_json()["tax_cents"] == 40
    prod(client, sku="ODD", price=3)
    assert order(client, country="JO", items=[{"sku": "ODD", "qty": 1}]).get_json()["tax_cents"] == 0
    prod(client, sku="HALF", price=3125)
    assert order(client, country="JO", items=[{"sku": "HALF", "qty": 1}]).get_json()["tax_cents"] == 500
    prod(client, sku="R", price=50)
    assert order(client, country="JO", items=[{"sku": "R", "qty": 1}]).get_json()["tax_cents"] == 8
    assert order(client, country="DE", items=[{"sku": "R", "qty": 1}]).get_json()["tax_cents"] == 10


def test_non_taxable_items_not_taxed(client):
    prod(client, sku="FOOD", price=2000, taxable=False)
    prod(client, sku="TOY", price=3000)
    b = order(client, country="DE", items=[{"sku": "FOOD", "qty": 1}, {"sku": "TOY", "qty": 1}]).get_json()
    assert b["subtotal_cents"] == 5000 and b["tax_cents"] == 570 and b["total_cents"] == 5570


def test_percent_discount_floors(client):
    prod(client, price=999)
    code(client, c="PCT15", value=15)
    b = order(client, code="pct15").get_json()
    assert b["discount_cents"] == 149 and b["code"] == "PCT15"


def test_fixed_discount_capped_at_subtotal(client):
    prod(client, price=300)
    code(client, c="BIG", kind="fixed", value=1000)
    b = order(client, code="BIG").get_json()
    assert b["discount_cents"] == 300 and b["total_cents"] == 500


def test_discount_shared_between_taxable_and_not(client):
    prod(client, sku="FOOD", price=2000, taxable=False)
    prod(client, sku="TOY", price=3000)
    code(client, c="HALF", value=50)
    b = order(client, country="JO", code="HALF", items=[{"sku": "FOOD", "qty": 1}, {"sku": "TOY", "qty": 1}]).get_json()
    assert b["discount_cents"] == 2500 and b["tax_cents"] == 240 and b["total_cents"] == 2500 + 240 + 500


def test_discount_share_rounds_down(client):
    prod(client, sku="A", price=1001, taxable=False)
    prod(client, sku="B", price=1002)
    code(client, c="FIX101", kind="fixed", value=101)
    b = order(client, country="DE", code="FIX101", items=[{"sku": "A", "qty": 1}, {"sku": "B", "qty": 1}]).get_json()
    assert b["subtotal_cents"] == 2003 and b["discount_cents"] == 101
    assert b["tax_cents"] == (1002 - (101 * 1002 // 2003)) * 19 // 100 + (1 if ((1002 - (101 * 1002 // 2003)) * 19) % 100 >= 50 else 0)


def test_zero_priced_order(client):
    prod(client, price=0)
    code(client, c="ANY", value=10)
    b = order(client, code="ANY", country="JO").get_json()
    assert (b["subtotal_cents"], b["discount_cents"], b["tax_cents"], b["total_cents"]) == (0, 0, 0, 500)


def test_duplicate_lines_merged(client):
    prod(client, price=100, stock=5)
    b = order(client, items=[{"sku": "PEN", "qty": 2}, {"sku": "pen", "qty": 2}]).get_json()
    assert len(b["items"]) == 1 and b["items"][0]["qty"] == 4 and b["subtotal_cents"] == 400
    assert stock(client) == 1


def test_merged_quantity_checked_against_stock(client):
    prod(client, stock=3)
    r = order(client, items=[{"sku": "PEN", "qty": 2}, {"sku": "PEN", "qty": 2}])
    assert r.status_code == 409 and stock(client) == 3


def test_order_reduces_stock_and_counts_code_use(client):
    prod(client, stock=10)
    code(client)
    order(client, items=[{"sku": "PEN", "qty": 4}], code="SAVE10")
    assert stock(client) == 6
    assert client.get("/api/codes/save10").get_json()["uses"] == 1


def test_order_validation(client):
    prod(client)
    assert order(client, items=[]).status_code == 400
    assert order(client, items="PEN").status_code == 400
    assert order(client, items=[{"sku": "PEN", "qty": 0}]).status_code == 400
    assert order(client, items=[{"sku": "PEN", "qty": True}]).status_code == 400
    assert order(client, items=[{"sku": "PEN", "qty": "1"}]).status_code == 400
    assert order(client, items=[{"qty": 1}]).status_code == 400
    assert order(client, country="FR").status_code == 400
    assert order(client, date="2027-13-01").status_code == 400
    assert order(client, date="03/01/2027").status_code == 400
    assert order(client, code=5).status_code == 400


def test_order_unknown_sku_and_code(client):
    prod(client)
    assert order(client, items=[{"sku": "NOPE", "qty": 1}]).status_code == 404
    assert order(client, code="MISSING").status_code == 404


def test_check_order_shape_before_lookups(client):
    assert order(client, items=[{"sku": "NOPE", "qty": 0}]).status_code == 400
    assert order(client, items=[{"sku": "NOPE", "qty": 1}], code="MISSING").status_code == 404


def test_unknown_sku_before_unknown_code_before_stock(client):
    prod(client, stock=1)
    r = order(client, items=[{"sku": "PEN", "qty": 5}], code="MISSING")
    assert r.status_code == 404 and "code" in r.get_json()["error"].lower()


def test_insufficient_stock_changes_nothing(client):
    prod(client, stock=2)
    prod(client, sku="B", stock=9)
    code(client)
    r = order(client, items=[{"sku": "B", "qty": 1}, {"sku": "PEN", "qty": 3}], code="SAVE10")
    assert r.status_code == 409
    assert stock(client, "B") == 9 and stock(client) == 2
    assert client.get("/api/codes/SAVE10").get_json()["uses"] == 0
    assert client.get("/api/orders").get_json()["total"] == 0


def test_expired_code(client):
    prod(client)
    code(client, expires_on="2027-03-01")
    assert order(client, code="SAVE10", date="2027-03-01").status_code == 201
    r = order(client, code="SAVE10", date="2027-03-02")
    assert r.status_code == 409 and stock(client) == 9


def test_code_max_uses(client):
    prod(client)
    code(client, max_uses=2)
    assert order(client, code="SAVE10").status_code == 201
    assert order(client, code="SAVE10").status_code == 201
    assert order(client, code="SAVE10").status_code == 409
    assert stock(client) == 8


def test_code_minimum_subtotal(client):
    prod(client, price=1000)
    code(client, min_subtotal_cents=2000)
    assert order(client, code="SAVE10", items=[{"sku": "PEN", "qty": 1}]).status_code == 409
    assert order(client, code="SAVE10", items=[{"sku": "PEN", "qty": 2}]).status_code == 201


def test_code_error_precedence_expired_before_exhausted_before_minimum(client):
    prod(client, price=100)
    code(client, max_uses=1, min_subtotal_cents=5000, expires_on="2027-01-01")
    r = order(client, code="SAVE10", date="2027-06-01")
    assert r.status_code == 409 and "expired" in r.get_json()["error"].lower()


def test_stock_error_before_code_errors(client):
    prod(client, price=100, stock=1)
    code(client, expires_on="2027-01-01")
    r = order(client, code="SAVE10", date="2027-06-01", items=[{"sku": "PEN", "qty": 2}])
    assert r.status_code == 409 and "stock" in r.get_json()["error"].lower()


def test_get_order_and_unknown(client):
    prod(client)
    oid = order(client).get_json()["id"]
    assert client.get(f"/api/orders/{oid}").get_json()["id"] == oid
    assert client.get("/api/orders/999").status_code == 404


def test_lifecycle_pay_ship(client):
    prod(client)
    oid = order(client).get_json()["id"]
    assert client.post(f"/api/orders/{oid}/ship").status_code == 409
    assert client.post(f"/api/orders/{oid}/pay").get_json()["status"] == "paid"
    assert client.post(f"/api/orders/{oid}/pay").status_code == 409
    assert client.post(f"/api/orders/{oid}/ship").get_json()["status"] == "shipped"
    assert client.post(f"/api/orders/{oid}/ship").status_code == 409
    assert client.post("/api/orders/999/pay").status_code == 404


def test_cancel_pending_restocks_and_releases_code(client):
    prod(client, stock=10)
    code(client)
    oid = order(client, items=[{"sku": "PEN", "qty": 4}], code="SAVE10").get_json()["id"]
    b = client.post(f"/api/orders/{oid}/cancel").get_json()
    assert b["status"] == "cancelled" and b["refunded_cents"] == 0
    assert stock(client) == 10 and client.get("/api/codes/SAVE10").get_json()["uses"] == 0


def test_cancel_paid_refunds_in_full(client):
    prod(client)
    b = order(client).get_json()
    client.post(f"/api/orders/{b['id']}/pay")
    c = client.post(f"/api/orders/{b['id']}/cancel").get_json()
    assert c["status"] == "cancelled" and c["refunded_cents"] == b["total_cents"]


def test_cannot_cancel_shipped_or_cancelled(client):
    prod(client)
    oid = order(client).get_json()["id"]
    client.post(f"/api/orders/{oid}/cancel")
    assert client.post(f"/api/orders/{oid}/cancel").status_code == 409
    assert client.post(f"/api/orders/{oid}/pay").status_code == 409
    o2 = order(client).get_json()["id"]
    client.post(f"/api/orders/{o2}/pay")
    client.post(f"/api/orders/{o2}/ship")
    assert client.post(f"/api/orders/{o2}/cancel").status_code == 409


def shipped(client, qty=3):
    oid = order(client, items=[{"sku": "PEN", "qty": qty}]).get_json()["id"]
    client.post(f"/api/orders/{oid}/pay")
    client.post(f"/api/orders/{oid}/ship")
    return oid


def test_partial_return(client):
    prod(client, price=1000, stock=10)
    oid = shipped(client, 3)
    r = client.post(f"/api/orders/{oid}/return", json={"sku": "pen", "qty": 2})
    b = r.get_json()
    assert r.status_code == 200 and b["status"] == "shipped" and b["refunded_cents"] == 2000 and b["items"][0]["returned_qty"] == 2
    assert stock(client) == 9


def test_full_return_marks_returned(client):
    prod(client, price=1000, stock=10)
    oid = shipped(client, 3)
    client.post(f"/api/orders/{oid}/return", json={"sku": "PEN", "qty": 2})
    b = client.post(f"/api/orders/{oid}/return", json={"sku": "PEN", "qty": 1}).get_json()
    assert b["status"] == "returned" and b["refunded_cents"] == 3000 and stock(client) == 10


def test_return_more_than_remaining(client):
    prod(client, stock=10)
    oid = shipped(client, 3)
    client.post(f"/api/orders/{oid}/return", json={"sku": "PEN", "qty": 2})
    assert client.post(f"/api/orders/{oid}/return", json={"sku": "PEN", "qty": 2}).status_code == 409
    assert stock(client) == 9


def test_return_requires_shipped_and_valid_input(client):
    prod(client)
    oid = order(client).get_json()["id"]
    assert client.post(f"/api/orders/{oid}/return", json={"sku": "PEN", "qty": 1}).status_code == 409
    s = shipped(client, 2)
    assert client.post(f"/api/orders/{s}/return", json={"sku": "PEN", "qty": 0}).status_code == 400
    assert client.post(f"/api/orders/{s}/return", json={"sku": "PEN", "qty": True}).status_code == 400
    assert client.post(f"/api/orders/{s}/return", json={"sku": "ZZZ", "qty": 1}).status_code == 404
    assert client.post("/api/orders/999/return", json={"sku": "PEN", "qty": 1}).status_code == 404


def test_return_check_order_status_before_qty(client):
    prod(client)
    oid = order(client).get_json()["id"]
    assert client.post(f"/api/orders/{oid}/return", json={"sku": "PEN", "qty": 0}).status_code == 409


def test_return_with_two_lines(client):
    prod(client, sku="A", price=100, stock=5)
    prod(client, sku="B", price=200, stock=5)
    oid = order(client, items=[{"sku": "A", "qty": 1}, {"sku": "B", "qty": 2}]).get_json()["id"]
    client.post(f"/api/orders/{oid}/pay")
    client.post(f"/api/orders/{oid}/ship")
    b = client.post(f"/api/orders/{oid}/return", json={"sku": "A", "qty": 1}).get_json()
    assert b["status"] == "shipped"
    b = client.post(f"/api/orders/{oid}/return", json={"sku": "B", "qty": 2}).get_json()
    assert b["status"] == "returned" and b["refunded_cents"] == 500


def test_list_orders_newest_first_with_paging(client):
    prod(client, stock=50)
    ids = [order(client).get_json()["id"] for _ in range(5)]
    r = client.get("/api/orders?per_page=2&page=2").get_json()
    assert r["total"] == 5 and r["page"] == 2 and r["per_page"] == 2
    assert [o["id"] for o in r["items"]] == [ids[2], ids[1]]
    assert [o["id"] for o in client.get("/api/orders?per_page=2&page=3").get_json()["items"]] == [ids[0]]
    assert client.get("/api/orders?page=9").get_json()["items"] == []


def test_list_orders_status_filter(client):
    prod(client, stock=50)
    a, b = order(client).get_json()["id"], order(client).get_json()["id"]
    client.post(f"/api/orders/{a}/pay")
    r = client.get("/api/orders?status=paid").get_json()
    assert r["total"] == 1 and r["items"][0]["id"] == a
    assert client.get("/api/orders?status=pending").get_json()["items"][0]["id"] == b


def test_list_orders_validation(client):
    assert client.get("/api/orders?status=bogus").status_code == 400
    assert client.get("/api/orders?page=0").status_code == 400
    assert client.get("/api/orders?per_page=0").status_code == 400
    assert client.get("/api/orders?per_page=51").status_code == 400
    assert client.get("/api/orders?page=x").status_code == 400
    assert client.get("/api/orders?per_page=50").status_code == 200


def test_order_keeps_prices_at_time_of_order(client):
    prod(client, price=1000, stock=10)
    oid = order(client).get_json()["id"]
    assert client.get(f"/api/orders/{oid}").get_json()["items"][0]["unit_price_cents"] == 1000
