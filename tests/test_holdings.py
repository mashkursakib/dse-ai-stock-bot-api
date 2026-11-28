"""Holdings CRUD and symbols tests."""

from tests.conftest import auth_headers, signup


def test_symbols_returns_686(client):
    resp = client.get("/api/symbols")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 686
    assert "GP" in body["symbols"]
    assert "RDFOOD" in body["symbols"]
    assert body["symbols"] == sorted(body["symbols"])


def test_holdings_crud(client, store):
    signup(client)
    headers = auth_headers(client)
    # Create.
    resp = client.post("/api/holdings",
                       json={"symbol": "gp", "quantity": 100,
                             "buy_price": 220.0},
                       headers=headers)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["symbol"] == "GP"
    assert body["quantity"] == 100
    assert body["last_close"] is None  # no digest has run yet
    assert body["gain_loss"] is None
    holding_id = body["id"]
    # Duplicate symbol rejected.
    resp = client.post("/api/holdings",
                       json={"symbol": "GP", "quantity": 10,
                             "buy_price": 220.0},
                       headers=headers)
    assert resp.status_code == 400
    # Unknown symbol rejected.
    resp = client.post("/api/holdings",
                       json={"symbol": "NOTREAL", "quantity": 10,
                             "buy_price": 1.0},
                       headers=headers)
    assert resp.status_code == 400
    # Quantity must be positive.
    resp = client.post("/api/holdings",
                       json={"symbol": "ROBI", "quantity": 0,
                             "buy_price": 30.0},
                       headers=headers)
    assert resp.status_code == 400
    # List.
    resp = client.get("/api/holdings", headers=headers)
    assert resp.status_code == 200
    assert len(resp.json()["holdings"]) == 1
    # Update.
    resp = client.put(f"/api/holdings/{holding_id}",
                      json={"quantity": 150}, headers=headers)
    assert resp.status_code == 200
    assert resp.json()["quantity"] == 150
    # Delete.
    resp = client.delete(f"/api/holdings/{holding_id}", headers=headers)
    assert resp.status_code == 200
    resp = client.get("/api/holdings", headers=headers)
    assert resp.json() == {"holdings": []}


def test_holdings_enriched_with_stored_signal(client, store):
    signup(client)
    headers = auth_headers(client)
    client.post("/api/holdings",
                json={"symbol": "GP", "quantity": 100, "buy_price": 200.0},
                headers=headers)
    user = store.fetchone(
        "SELECT id FROM users WHERE email = %(email)s",
        {"email": "user@example.com"})
    store.execute(
        "INSERT INTO holding_signals (user_id, symbol, date, close, "
        "score, signal) VALUES (%(uid)s, 'GP', '2026-11-26', 225.9, 64, 'Buy')",
        {"uid": user["id"]})
    resp = client.get("/api/holdings", headers=headers)
    row = resp.json()["holdings"][0]
    assert row["last_close"] == 225.9
    assert row["last_score"] == 64
    assert row["last_signal"] == "Buy"
    assert row["gain_loss"] == pytest.approx(2590.0)
    assert row["gain_loss_pct"] == pytest.approx(12.95)


import pytest  # noqa: E402  (used above for approx)
