def test_login_wrong_password(client):
    r = client.post("/auth/login", json={"email": "priya@example.com", "password": "nope"})
    assert r.status_code == 401


def test_orders_require_auth(client):
    assert client.get("/orders").status_code == 401
    assert client.get("/orders/ORD1001").status_code == 401
    assert client.post("/chat", json={"message": "hi"}).status_code == 401


def test_bad_token_rejected(client):
    r = client.get("/orders", headers={"Authorization": "Bearer not-a-real-token"})
    assert r.status_code == 401


def test_list_own_orders_only(client, login):
    orders = client.get("/orders", headers=login("priya@example.com")).json()
    assert {o["order_id"] for o in orders} == {"ORD1001", "ORD1002", "ORD1003", "ORD1004"}
    rahul = client.get("/orders", headers=login("rahul@example.com")).json()
    assert {o["order_id"] for o in rahul} == {"ORD1005", "ORD1006"}


def test_cannot_read_another_customers_order(client, login):
    h = login("rahul@example.com")
    for path in ("", "/tracking", "/payment", "/delivery-estimate"):
        r = client.get(f"/orders/ORD1001{path}", headers=h)
        assert r.status_code == 404, path
        assert r.json()["detail"]["code"] == "ORDER_NOT_FOUND"


def test_nonexistent_and_foreign_orders_look_identical(client, login):
    h = login("rahul@example.com")
    a = client.get("/orders/ORD1001", headers=h)   # exists, belongs to Priya
    b = client.get("/orders/ORD9999", headers=h)   # doesn't exist
    assert a.status_code == b.status_code == 404
    assert a.json() == b.json()


def test_invalid_order_id_format(client, login):
    r = client.get("/orders/hello", headers=login())
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "INVALID_ORDER_ID"


def test_order_details_and_tracking(client, login):
    h = login()
    details = client.get("/orders/ORD1001", headers=h).json()
    assert details["status"] == "OUT_FOR_DELIVERY"
    assert details["items"][0]["name"] == "Wireless Headphones"
    tracking = client.get("/orders/ORD1001/tracking", headers=h).json()
    assert tracking["carrier"] == "SwiftShip"
    assert tracking["last_event"]["description"] == "Out for delivery"
    assert tracking["eta_text"] and "between" in tracking["eta_text"]


def test_delayed_order_reports_reason(client, login):
    t = client.get("/orders/ORD1002/tracking", headers=login()).json()
    assert t["is_delayed"] is True
    assert "Hyderabad" in t["delay_reason"]


def test_unshipped_order_has_no_tracking(client, login):
    t = client.get("/orders/ORD1003/tracking", headers=login()).json()
    assert t["shipment_status"] == "NOT_SHIPPED_YET" and t["events"] == []


def test_payment_status(client, login):
    p = client.get("/orders/ORD1001/payment", headers=login()).json()
    assert p["payment_status"] == "PAID" and p["method"] == "UPI"
    failed = client.get("/orders/ORD1006/payment", headers=login("rahul@example.com")).json()
    assert failed["payment_status"] == "FAILED" and failed["failure_reason"]


def test_mock_external_api_needs_api_key(client):
    assert client.get("/mock/shipments/ORD1001").status_code == 401
    ok = client.get("/mock/shipments/ORD1001", headers={"X-API-Key": "test-internal-key"})
    assert ok.status_code == 200 and ok.json()["carrier"] == "SwiftShip"
    missing = client.get("/mock/shipments/ORD1003", headers={"X-API-Key": "test-internal-key"})
    assert missing.status_code == 404


def test_support_ticket_endpoint(client, login):
    h = login()
    created = client.post("/support/escalate", headers=h,
                          json={"issue": "Parcel marked delivered but not received", "order_id": "ORD1004"})
    assert created.status_code == 201
    tid = created.json()["ticket_id"]
    assert client.get(f"/support/tickets/{tid}", headers=h).status_code == 200
    # another customer can't read it, and can't attach a ticket to someone else's order
    other = login("rahul@example.com")
    assert client.get(f"/support/tickets/{tid}", headers=other).status_code == 404
    assert client.post("/support/escalate", headers=other,
                       json={"issue": "test", "order_id": "ORD1004"}).status_code == 404
