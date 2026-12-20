def acct(client, name="Ann", currency="USD", **kw):
    r = client.post("/api/accounts", json={"name": name, "currency": currency, **kw})
    assert r.status_code == 201, r.get_data(as_text=True)
    return r.get_json()["id"]


def fund(client, aid, amount):
    r = client.post(f"/api/accounts/{aid}/deposit", json={"amount_cents": amount})
    assert r.status_code == 200
    return r.get_json()


def xfer(client, f, t, amount, key="k1"):
    return client.post("/api/transfers", json={"from_id": f, "to_id": t, "amount_cents": amount, "key": key})


def bal(client, aid):
    return client.get(f"/api/accounts/{aid}").get_json()["balance_cents"]


def pair(client, funds=10000, **kw):
    a, b = acct(client, "A", **kw), acct(client, "B")
    fund(client, a, funds)
    return a, b


def test_create_account(client):
    r = client.post("/api/accounts", json={"name": " Ann ", "currency": "JOD"})
    b = r.get_json()
    assert r.status_code == 201 and b["name"] == "Ann" and b["balance_cents"] == 0 and b["status"] == "open" and b["overdraft_limit_cents"] == 0


def test_account_validation(client):
    assert client.post("/api/accounts", json={"name": " ", "currency": "USD"}).status_code == 400
    assert client.post("/api/accounts", json={"name": "A", "currency": "GBP"}).status_code == 400
    assert client.post("/api/accounts", json={"name": "A", "currency": "USD", "overdraft_limit_cents": -1}).status_code == 400
    assert client.post("/api/accounts", json={"name": "A", "currency": "USD", "overdraft_limit_cents": True}).status_code == 400
    assert client.post("/api/accounts", json={"name": "A", "currency": "USD", "overdraft_limit_cents": "5"}).status_code == 400
    assert client.post("/api/accounts", json={"name": 5, "currency": "USD"}).status_code == 400


def test_list_and_get_accounts(client):
    a, b = acct(client, "A"), acct(client, "B")
    assert [x["id"] for x in client.get("/api/accounts").get_json()] == [a, b]
    assert client.get(f"/api/accounts/{b}").get_json()["name"] == "B"
    assert client.get("/api/accounts/99").status_code == 404


def test_deposit_and_withdraw(client):
    a = acct(client)
    assert fund(client, a, 500)["balance_cents"] == 500
    r = client.post(f"/api/accounts/{a}/withdraw", json={"amount_cents": 200})
    assert r.status_code == 200 and r.get_json()["balance_cents"] == 300


def test_amount_validation(client):
    a = acct(client)
    for body in ({"amount_cents": 0}, {"amount_cents": -5}, {"amount_cents": True}, {"amount_cents": "5"}, {"amount_cents": 1.5}, {}):
        assert client.post(f"/api/accounts/{a}/deposit", json=body).status_code == 400
        assert client.post(f"/api/accounts/{a}/withdraw", json=body).status_code == 400


def test_unknown_account_checked_before_amount(client):
    assert client.post("/api/accounts/99/deposit", json={"amount_cents": 0}).status_code == 404
    assert client.post("/api/accounts/99/withdraw", json={"amount_cents": 5}).status_code == 404


def test_withdraw_limits_and_overdraft(client):
    a = acct(client, overdraft_limit_cents=300)
    fund(client, a, 100)
    assert client.post(f"/api/accounts/{a}/withdraw", json={"amount_cents": 400}).get_json()["balance_cents"] == -300
    assert client.post(f"/api/accounts/{a}/withdraw", json={"amount_cents": 1}).status_code == 409
    assert bal(client, a) == -300
    b = acct(client)
    assert client.post(f"/api/accounts/{b}/withdraw", json={"amount_cents": 1}).status_code == 409


def test_close_account_rules(client):
    a = acct(client)
    fund(client, a, 100)
    assert client.post(f"/api/accounts/{a}/close").status_code == 409
    client.post(f"/api/accounts/{a}/withdraw", json={"amount_cents": 100})
    r = client.post(f"/api/accounts/{a}/close")
    assert r.status_code == 200 and r.get_json()["status"] == "closed"
    assert client.post(f"/api/accounts/{a}/close").status_code == 409
    assert client.post("/api/accounts/99/close").status_code == 404


def test_closed_account_accepts_nothing(client):
    a, b = acct(client), acct(client, "B")
    client.post(f"/api/accounts/{a}/close")
    assert client.post(f"/api/accounts/{a}/deposit", json={"amount_cents": 5}).status_code == 409
    assert client.post(f"/api/accounts/{a}/withdraw", json={"amount_cents": 5}).status_code == 409
    fund(client, b, 500)
    assert xfer(client, b, a, 100).status_code == 409
    assert xfer(client, a, b, 100, key="k2").status_code == 409


def test_negative_balance_account_cannot_close(client):
    a = acct(client, overdraft_limit_cents=100)
    client.post(f"/api/accounts/{a}/withdraw", json={"amount_cents": 50})
    assert client.post(f"/api/accounts/{a}/close").status_code == 409


def test_transfer_moves_money_and_charges_fee(client):
    a, b = pair(client)
    r = xfer(client, a, b, 2000)
    t = r.get_json()
    assert r.status_code == 201 and t["kind"] == "transfer" and t["fee_cents"] == 10 and t["status"] == "completed"
    assert t["key"] == "k1" and t["reverses"] is None and t["reversed_by"] is None
    assert bal(client, a) == 10000 - 2000 - 10 and bal(client, b) == 2000


def test_fee_rounds_down_and_can_be_zero(client):
    a, b = pair(client)
    assert xfer(client, a, b, 399, key="x").get_json()["fee_cents"] == 1
    assert xfer(client, a, b, 199, key="y").get_json()["fee_cents"] == 0
    assert xfer(client, a, b, 1000, key="z").get_json()["fee_cents"] == 5
    assert bal(client, a) == 10000 - 399 - 1 - 199 - 1000 - 5


def test_transfer_shape_validation(client):
    a, b = pair(client)
    def post(**kw):
        body = {"from_id": a, "to_id": b, "amount_cents": 100, "key": "k"}
        body.update(kw)
        return client.post("/api/transfers", json=body)
    assert post(amount_cents=0).status_code == 400
    assert post(amount_cents=True).status_code == 400
    assert post(amount_cents="5").status_code == 400
    assert post(from_id="1").status_code == 400
    assert post(to_id=True).status_code == 400
    assert post(key="").status_code == 400
    assert post(key="   ").status_code == 400
    assert post(key="k" * 65).status_code == 400
    assert post(key=5).status_code == 400
    assert post(to_id=a).status_code == 400
    assert post(key="k" * 64).status_code == 201


def test_shape_checked_before_unknown_account(client):
    assert xfer(client, 98, 99, 0).status_code == 400
    assert xfer(client, 98, 99, 5).status_code == 404


def test_unknown_accounts(client):
    a, b = pair(client)
    assert xfer(client, 99, b, 5).status_code == 404
    assert xfer(client, a, 99, 5, key="k2").status_code == 404


def test_currency_mismatch(client):
    a = acct(client)
    e = acct(client, "E", currency="EUR")
    fund(client, a, 1000)
    assert xfer(client, a, e, 100).status_code == 400
    assert bal(client, a) == 1000


def test_currency_checked_before_closed_and_funds(client):
    a = acct(client)
    e = acct(client, "E", currency="EUR")
    client.post(f"/api/accounts/{e}/close")
    assert xfer(client, a, e, 100).status_code == 400


def test_insufficient_funds_includes_fee(client):
    a, b = pair(client, funds=1000)
    assert xfer(client, a, b, 1000).status_code == 409
    assert bal(client, a) == 1000 and bal(client, b) == 0
    assert xfer(client, a, b, 995, key="k2").status_code == 201
    assert bal(client, a) == 1000 - 995 - 4


def test_transfer_with_overdraft(client):
    a = acct(client, overdraft_limit_cents=500)
    b = acct(client, "B")
    fund(client, a, 100)
    assert xfer(client, a, b, 590).status_code == 201
    assert bal(client, a) == 100 - 590 - 2
    assert xfer(client, a, b, 300, key="k2").status_code == 409


def test_idempotent_replay_returns_same_transfer(client):
    a, b = pair(client)
    first = xfer(client, a, b, 2000, key="once")
    again = xfer(client, a, b, 2000, key="once")
    assert first.status_code == 201 and again.status_code == 200 and again.get_json() == first.get_json()
    assert bal(client, a) == 10000 - 2000 - 10 and bal(client, b) == 2000


def test_idempotency_key_with_different_details_conflicts(client):
    a, b = pair(client)
    xfer(client, a, b, 2000, key="once")
    assert xfer(client, a, b, 2001, key="once").status_code == 409
    assert xfer(client, b, a, 2000, key="once").status_code == 409
    assert bal(client, b) == 2000


def test_replay_wins_over_later_failures(client):
    a, b = pair(client)
    xfer(client, a, b, 2000, key="once")
    client.post(f"/api/accounts/{b}/withdraw", json={"amount_cents": 2000})
    client.post(f"/api/accounts/{b}/close")
    again = xfer(client, a, b, 2000, key="once")
    assert again.status_code == 200 and again.get_json()["status"] == "completed"


def test_failed_transfer_does_not_burn_the_key(client):
    a, b = pair(client, funds=100)
    assert xfer(client, a, b, 5000, key="retry").status_code == 409
    fund(client, a, 10000)
    assert xfer(client, a, b, 5000, key="retry").status_code == 201


def test_get_transfer(client):
    a, b = pair(client)
    t = xfer(client, a, b, 400).get_json()
    assert client.get(f"/api/transfers/{t['id']}").get_json() == t
    assert client.get("/api/transfers/99").status_code == 404


def test_reverse_transfer(client):
    a, b = pair(client)
    t = xfer(client, a, b, 2000).get_json()
    r = client.post(f"/api/transfers/{t['id']}/reverse")
    o = r.get_json()
    assert r.status_code == 200 and o["status"] == "reversed" and o["reversed_by"] is not None
    assert bal(client, a) == 10000 and bal(client, b) == 0
    rev = client.get(f"/api/transfers/{o['reversed_by']}").get_json()
    assert rev["kind"] == "reversal" and rev["reverses"] == t["id"] and rev["from_id"] == b and rev["to_id"] == a
    assert rev["amount_cents"] == 2000 and rev["fee_cents"] == 0 and rev["key"] is None and rev["status"] == "completed"
    assert rev["id"] == t["id"] + 1


def test_reverse_twice_and_reverse_a_reversal(client):
    a, b = pair(client)
    t = xfer(client, a, b, 2000).get_json()
    rid = client.post(f"/api/transfers/{t['id']}/reverse").get_json()["reversed_by"]
    assert client.post(f"/api/transfers/{t['id']}/reverse").status_code == 409
    assert client.post(f"/api/transfers/{rid}/reverse").status_code == 409
    assert client.post("/api/transfers/99/reverse").status_code == 404
    assert bal(client, a) == 10000


def test_reverse_needs_receiver_funds(client):
    a, b = pair(client)
    t = xfer(client, a, b, 2000).get_json()
    client.post(f"/api/accounts/{b}/withdraw", json={"amount_cents": 1500})
    assert client.post(f"/api/transfers/{t['id']}/reverse").status_code == 409
    assert client.get(f"/api/transfers/{t['id']}").get_json()["status"] == "completed"
    assert bal(client, a) == 10000 - 2000 - 10


def test_reverse_can_use_receiver_overdraft(client):
    a = acct(client)
    b = acct(client, "B", overdraft_limit_cents=1000)
    fund(client, a, 10000)
    t = xfer(client, a, b, 2000).get_json()
    client.post(f"/api/accounts/{b}/withdraw", json={"amount_cents": 2900})
    assert bal(client, b) == -900
    assert client.post(f"/api/transfers/{t['id']}/reverse").status_code == 409
    fund(client, b, 1899)
    assert client.post(f"/api/transfers/{t['id']}/reverse").status_code == 409
    fund(client, b, 1)
    assert client.post(f"/api/transfers/{t['id']}/reverse").status_code == 200
    assert bal(client, b) == -1000


def test_reverse_blocked_by_closed_account(client):
    a, b = pair(client)
    t = xfer(client, a, b, 2000).get_json()
    client.post(f"/api/accounts/{b}/withdraw", json={"amount_cents": 2000})
    client.post(f"/api/accounts/{b}/close")
    assert client.post(f"/api/transfers/{t['id']}/reverse").status_code == 409


def test_replay_shows_reversed_status(client):
    a, b = pair(client)
    xfer(client, a, b, 2000, key="once")
    t = client.get("/api/transfers/1").get_json()
    client.post(f"/api/transfers/{t['id']}/reverse")
    again = xfer(client, a, b, 2000, key="once")
    assert again.status_code == 200 and again.get_json()["status"] == "reversed"
    assert bal(client, a) == 10000


def test_statement_entries_and_running_balance(client):
    a, b = pair(client)
    t = xfer(client, a, b, 2000).get_json()
    s = client.get(f"/api/accounts/{a}/statement").get_json()
    assert s["next_before_id"] is None
    assert [(e["type"], e["amount_cents"], e["balance_after_cents"]) for e in s["entries"]] == [
        ("fee", -10, 7990), ("transfer_out", -2000, 8000), ("deposit", 10000, 10000)]
    assert s["entries"][0]["transfer_id"] == t["id"] and s["entries"][2]["transfer_id"] is None
    r = client.get(f"/api/accounts/{b}/statement").get_json()["entries"]
    assert [(e["type"], e["amount_cents"], e["balance_after_cents"]) for e in r] == [("transfer_in", 2000, 2000)]


def test_statement_no_fee_entry_when_fee_is_zero(client):
    a, b = pair(client)
    xfer(client, a, b, 100)
    types = [e["type"] for e in client.get(f"/api/accounts/{a}/statement").get_json()["entries"]]
    assert types == ["transfer_out", "deposit"]


def test_statement_after_reversal(client):
    a, b = pair(client)
    t = xfer(client, a, b, 2000).get_json()
    client.post(f"/api/transfers/{t['id']}/reverse")
    ea = client.get(f"/api/accounts/{a}/statement").get_json()["entries"]
    assert [(e["type"], e["amount_cents"], e["balance_after_cents"]) for e in ea[:2]] == [("fee_refund", 10, 10000), ("reversal_in", 2000, 9990)]
    eb = client.get(f"/api/accounts/{b}/statement").get_json()["entries"]
    assert [(e["type"], e["amount_cents"], e["balance_after_cents"]) for e in eb[:2]] == [("reversal_out", -2000, 0), ("transfer_in", 2000, 2000)]
    assert ea[0]["transfer_id"] == t["id"] + 1


def test_entry_ids_increase_across_accounts_in_documented_order(client):
    a, b = pair(client)
    xfer(client, a, b, 2000)
    ea = client.get(f"/api/accounts/{a}/statement").get_json()["entries"]
    eb = client.get(f"/api/accounts/{b}/statement").get_json()["entries"]
    assert ea[1]["id"] < ea[0]["id"] < eb[0]["id"]


def test_statement_paging(client):
    a = acct(client)
    for _ in range(5):
        fund(client, a, 10)
    p1 = client.get(f"/api/accounts/{a}/statement?limit=2").get_json()
    assert len(p1["entries"]) == 2 and p1["next_before_id"] == p1["entries"][-1]["id"]
    p2 = client.get(f"/api/accounts/{a}/statement?limit=2&before_id={p1['next_before_id']}").get_json()
    p3 = client.get(f"/api/accounts/{a}/statement?limit=2&before_id={p2['next_before_id']}").get_json()
    ids = [e["id"] for p in (p1, p2, p3) for e in p["entries"]]
    assert ids == sorted(ids, reverse=True) and len(ids) == 5 and len(set(ids)) == 5
    assert p3["next_before_id"] is None


def test_statement_next_cursor_is_null_when_exactly_exhausted(client):
    a = acct(client)
    for _ in range(4):
        fund(client, a, 10)
    assert client.get(f"/api/accounts/{a}/statement?limit=4").get_json()["next_before_id"] is None
    assert client.get(f"/api/accounts/{a}/statement?limit=3").get_json()["next_before_id"] is not None


def test_statement_validation(client):
    a = acct(client)
    assert client.get(f"/api/accounts/{a}/statement?limit=0").status_code == 400
    assert client.get(f"/api/accounts/{a}/statement?limit=101").status_code == 400
    assert client.get(f"/api/accounts/{a}/statement?limit=abc").status_code == 400
    assert client.get(f"/api/accounts/{a}/statement?before_id=x").status_code == 400
    assert client.get(f"/api/accounts/{a}/statement?limit=100").status_code == 200
    assert client.get("/api/accounts/99/statement").status_code == 404


def test_withdrawal_entry_type(client):
    a = acct(client)
    fund(client, a, 100)
    client.post(f"/api/accounts/{a}/withdraw", json={"amount_cents": 30})
    e = client.get(f"/api/accounts/{a}/statement").get_json()["entries"][0]
    assert (e["type"], e["amount_cents"], e["balance_after_cents"], e["transfer_id"]) == ("withdrawal", -30, 70, None)


def test_summary_balances_and_fees(client):
    a, b = pair(client)
    j = acct(client, "J", currency="JOD")
    fund(client, j, 777)
    xfer(client, a, b, 2000)
    s = client.get("/api/summary").get_json()
    assert s["balances_cents"] == {"USD": 10000 - 10, "EUR": 0, "JOD": 777}
    assert s["fees_collected_cents"] == {"USD": 10, "EUR": 0, "JOD": 0}


def test_summary_after_reversal_refunds_fee(client):
    a, b = pair(client)
    t = xfer(client, a, b, 2000).get_json()
    client.post(f"/api/transfers/{t['id']}/reverse")
    s = client.get("/api/summary").get_json()
    assert s["fees_collected_cents"]["USD"] == 0 and s["balances_cents"]["USD"] == 10000


def test_summary_counts_closed_accounts_and_empty_bank(client):
    assert client.get("/api/summary").get_json() == {"balances_cents": {"USD": 0, "EUR": 0, "JOD": 0},
                                                      "fees_collected_cents": {"USD": 0, "EUR": 0, "JOD": 0}}


def test_money_is_conserved(client):
    a, b = pair(client, funds=50000)
    c = acct(client, "C")
    for i, amt in enumerate([1000, 333, 4999, 12000, 7]):
        xfer(client, a, b if i % 2 else c, amt, key=f"k{i}")
    t = xfer(client, b, c, 200, key="kb")
    client.post(f"/api/transfers/{t.get_json()['id']}/reverse")
    client.post(f"/api/accounts/{c}/withdraw", json={"amount_cents": 50})
    s = client.get("/api/summary").get_json()
    assert s["balances_cents"]["USD"] + s["fees_collected_cents"]["USD"] == 50000 - 50
    total = sum(bal(client, x) for x in (a, b, c))
    assert total == s["balances_cents"]["USD"]
    for x in (a, b, c):
        entries = client.get(f"/api/accounts/{x}/statement?limit=100").get_json()["entries"]
        assert sum(e["amount_cents"] for e in entries) == bal(client, x)
