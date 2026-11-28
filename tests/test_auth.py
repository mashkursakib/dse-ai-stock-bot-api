"""Auth flow tests: signup, login, verify, reset, rate limiting."""

from datetime import timedelta

from app.db import now_utc
from tests.conftest import auth_headers, login, signup, verified_user


def test_signup_creates_trial_user(client, store):
    resp = signup(client)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    user = body["user"]
    assert user["email"] == "user@example.com"
    assert user["subscription_status"] == "trial"
    assert user["trial_days_left"] == 7
    assert user["email_verified"] is False
    # No Resend key in tests, so no email goes out.
    assert body["email_sent"] is False
    assert "not configured" in body["note"].lower()


def test_signup_duplicate_email(client):
    assert signup(client).status_code == 201
    resp = signup(client)
    assert resp.status_code == 400
    assert "already exists" in resp.json()["detail"]


def test_signup_short_password(client):
    resp = signup(client, password="short")
    assert resp.status_code == 400


def test_login_and_me(client, store):
    signup(client)
    token = login(client)
    resp = client.get("/api/me",
                      headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert resp.json()["email"] == "user@example.com"


def test_login_wrong_password(client):
    signup(client)
    resp = client.post("/api/auth/login",
                       json={"email": "user@example.com",
                             "password": "wrongpassword"})
    assert resp.status_code == 401


def test_login_lockout_after_five_failures(client):
    signup(client)
    for _ in range(5):
        resp = client.post("/api/auth/login",
                           json={"email": "user@example.com",
                                 "password": "wrongpassword"})
    assert resp.status_code == 429
    assert "Too many failed" in resp.json()["detail"]
    # Even the right password is locked out now.
    resp = client.post("/api/auth/login",
                       json={"email": "user@example.com",
                             "password": "password123"})
    assert resp.status_code == 429


def test_verify_flow(client, store):
    verified_user(client, store)
    user = store.fetchone(
        "SELECT * FROM users WHERE email = %(email)s",
        {"email": "user@example.com"})
    assert user["email_verified"] == 1


def test_verify_bad_token(client):
    resp = client.post("/api/auth/verify", json={"token": "nope"})
    assert resp.status_code == 400


def test_forgot_and_reset(client, store, monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "test-key")
    import app.auth as auth_mod
    monkeypatch.setattr(auth_mod, "send_email",
                        lambda *a, **k: (True, "sent"))
    signup(client)
    resp = client.post("/api/auth/forgot",
                       json={"email": "user@example.com"})
    assert resp.status_code == 200
    assert "reset link has been sent" in resp.json()["message"]
    # Forgot for an unknown email returns the same generic reply.
    resp = client.post("/api/auth/forgot",
                       json={"email": "nobody@example.com"})
    assert resp.status_code == 200
    assert resp.json()["message"] == (
        "If an account exists for that email, a reset link has been sent.")
    row = store.fetchone(
        "SELECT token FROM password_resets WHERE user_id = "
        "(SELECT id FROM users WHERE email = %(email)s)",
        {"email": "user@example.com"})
    assert row is not None
    resp = client.post("/api/auth/reset",
                       json={"token": row["token"],
                             "new_password": "newpassword123"})
    assert resp.status_code == 200, resp.text
    token = login(client, password="newpassword123")
    assert token


def test_reset_bad_token(client):
    resp = client.post("/api/auth/reset",
                       json={"token": "nope", "new_password": "newpassword123"})
    assert resp.status_code == 400


def test_trial_expiry_logic(client, store):
    """A trial user past trial_ends_at reads as expired."""
    signup(client)
    store.execute(
        "UPDATE users SET trial_ends_at = %(t)s WHERE email = %(email)s",
        {"t": store.dt(now_utc() - timedelta(days=1)),
         "email": "user@example.com"})
    resp = client.get("/api/me", headers=auth_headers(client))
    assert resp.status_code == 200
    body = resp.json()
    assert body["subscription_status"] == "expired"
    assert body["trial_days_left"] == 0
    # The stored status was updated when noticed.
    user = store.fetchone(
        "SELECT subscription_status FROM users WHERE email = %(email)s",
        {"email": "user@example.com"})
    assert user["subscription_status"] == "expired"


def test_patch_me_whatsapp(client, store):
    signup(client)
    resp = client.patch("/api/me",
                        json={"whatsapp_number": "+8801603336601",
                              "whatsapp_opt_in": True},
                        headers=auth_headers(client))
    assert resp.status_code == 200, resp.text
    assert resp.json()["whatsapp_opt_in"] is True
    assert resp.json()["whatsapp_number"] == "+8801603336601"


def test_me_requires_auth(client):
    assert client.get("/api/me").status_code == 401
