"""Manual bKash payment tests and admin activation."""

from tests.conftest import auth_headers, signup, verified_user


def test_config_bkash_null_when_unset(client, monkeypatch):
    monkeypatch.delenv("BKASH_NUMBER", raising=False)
    resp = client.get("/api/config")
    assert resp.status_code == 200
    assert resp.json() == {"bkash_number": None}


def test_config_bkash_from_env(client, monkeypatch):
    monkeypatch.setenv("BKASH_NUMBER", "01900000000")
    resp = client.get("/api/config")
    assert resp.json() == {"bkash_number": "01900000000"}


def test_payment_submit_and_mine(client, store):
    signup(client)
    headers = auth_headers(client)
    resp = client.post("/api/payments/submit",
                       json={"trx_id": "ABC123XYZ", "amount": 500,
                             "bkash_number": "01700000000"},
                       headers=headers)
    assert resp.status_code == 201, resp.text
    assert resp.json()["status"] == "pending"
    assert resp.json()["trx_id"] == "ABC123XYZ"
    resp = client.get("/api/payments/mine", headers=headers)
    assert len(resp.json()["submissions"]) == 1
    # Empty trx id rejected.
    resp = client.post("/api/payments/submit", json={"trx_id": "  "},
                       headers=headers)
    assert resp.status_code == 400


def test_admin_verify_payment_activates(client, store):
    signup(client)
    headers = auth_headers(client)
    sub = client.post("/api/payments/submit",
                      json={"trx_id": "TRX999"}, headers=headers).json()
    # Admin endpoints require the secret.
    resp = client.get("/api/admin/payments")
    assert resp.status_code == 403
    admin = {"X-Admin-Secret": "test-admin-secret"}
    resp = client.get("/api/admin/payments", headers=admin)
    assert resp.status_code == 200
    assert len(resp.json()) == 1
    resp = client.post("/api/admin/verify-payment",
                       json={"submission_id": sub["id"], "approve": True},
                       headers=admin)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "verified"
    resp = client.get("/api/me", headers=headers)
    assert resp.json()["subscription_status"] == "active"


def test_admin_verify_payment_reject_keeps_trial(client, store):
    signup(client)
    headers = auth_headers(client)
    sub = client.post("/api/payments/submit",
                      json={"trx_id": "TRX111"}, headers=headers).json()
    admin = {"X-Admin-Secret": "test-admin-secret"}
    resp = client.post("/api/admin/verify-payment",
                       json={"submission_id": sub["id"], "approve": False},
                       headers=admin)
    assert resp.json()["status"] == "rejected"
    resp = client.get("/api/me", headers=headers)
    assert resp.json()["subscription_status"] == "trial"


def test_admin_activate(client, store):
    signup(client)
    resp = client.post("/api/admin/activate",
                       json={"email": "user@example.com"})
    assert resp.status_code == 403
    resp = client.post("/api/admin/activate",
                       json={"email": "user@example.com"},
                       headers={"X-Admin-Secret": "test-admin-secret"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["subscription_status"] == "active"
    resp = client.post("/api/admin/activate",
                       json={"email": "ghost@example.com"},
                       headers={"X-Admin-Secret": "test-admin-secret"})
    assert resp.status_code == 404
