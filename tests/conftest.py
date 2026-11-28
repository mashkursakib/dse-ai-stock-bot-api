"""Shared test fixtures: fresh temp SQLite store per test."""

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("CRON_SECRET", "test-cron-secret")
os.environ.setdefault("ADMIN_SECRET", "test-admin-secret")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from app import db as db_module
from app.db import Store
from app.main import create_app


@pytest.fixture()
def store(tmp_path):
    s = Store(database_url="", sqlite_path=str(tmp_path / "test.db"))
    s.init_schema()
    db_module.set_store(s)
    yield s
    db_module.set_store(None)
    s.close()


@pytest.fixture()
def client(store):
    return TestClient(create_app())


def signup(client, email="user@example.com", password="password123",
           **extra):
    body = {"email": email, "password": password}
    body.update(extra)
    return client.post("/api/auth/signup", json=body)


def login(client, email="user@example.com", password="password123"):
    resp = client.post("/api/auth/login",
                       json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def auth_headers(client, email="user@example.com",
                 password="password123"):
    return {"Authorization": f"Bearer {login(client, email, password)}"}


def verified_user(client, store, email="user@example.com"):
    """Sign up and mark the email verified via the stored token."""
    resp = signup(client, email=email)
    assert resp.status_code == 201, resp.text
    row = store.fetchone(
        "SELECT token FROM email_verifications WHERE user_id = "
        "(SELECT id FROM users WHERE email = %(email)s)",
        {"email": email})
    assert row is not None
    resp = client.post("/api/auth/verify", json={"token": row["token"]})
    assert resp.status_code == 200, resp.text
    return resp
