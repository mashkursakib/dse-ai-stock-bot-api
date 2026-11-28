"""Digest tests: dry-run text building, cron auth, kind handling,
send-now cooldown, and a real-data test against the live DSE API
(skipped gracefully when the network is unavailable)."""

import pytest

from app.digest import DISCLAIMER, build_digest
from app.dse_client import FetchBlocked, FetchError
from tests.conftest import auth_headers, signup, verified_user

ROWS = [
    {"symbol": "GP", "close": 225.9, "change_pct": 0.5, "score": 64,
     "signal": "Buy", "buy_price": 200.0, "quantity": 100,
     "gain_loss": 2590.0, "gain_loss_pct": 12.95},
    {"symbol": "RDFOOD", "close": 23.0, "change_pct": -1.2, "score": 45,
     "signal": "Hold", "buy_price": 25.0, "quantity": 200,
     "gain_loss": -400.0, "gain_loss_pct": -8.0},
]


def test_build_digest_morning_text():
    from datetime import date
    subject, text, html_body = build_digest(
        {}, "morning", date(2026, 11, 28), ROWS, fallback=False)
    assert "Morning digest" in subject
    assert "2026-11-28" in subject
    assert "1 Buy, 1 Hold, 0 Sell" in subject
    assert "GP: close 225.90" in text
    assert "score 64, signal Buy" in text
    assert "gain/loss +2590.00 (+12.95%)" in text
    assert DISCLAIMER in text
    assert DISCLAIMER in html_body
    assert "Morning digest" in html_body


def test_build_digest_closing_fallback_line():
    from datetime import date
    subject, text, _ = build_digest(
        {}, "closing", date(2026, 11, 28), ROWS, fallback=True)
    assert "Closing digest" in subject
    assert "based on the latest available closes" in text


def test_build_digest_no_holdings():
    from datetime import date
    _, text, _ = build_digest({}, "morning", date(2026, 11, 28), [],
                              fallback=False)
    assert "no holdings yet" in text.lower()
    assert DISCLAIMER in text


def test_digest_run_requires_cron_secret(client):
    resp = client.post("/api/digest/run?kind=morning")
    assert resp.status_code == 403
    resp = client.post("/api/digest/run?kind=morning",
                       headers={"X-Cron-Secret": "wrong"})
    assert resp.status_code == 403


def test_digest_run_bad_kind(client):
    resp = client.post("/api/digest/run?kind=evening",
                       headers={"X-Cron-Secret": "test-cron-secret"})
    assert resp.status_code == 400


def test_digest_run_no_users(client):
    resp = client.post("/api/digest/run?kind=morning",
                       headers={"X-Cron-Secret": "test-cron-secret"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "morning"
    assert body["users"] == 0


def test_digest_run_dry_run_with_stored_signals(client, store, monkeypatch):
    """A verified trial user with holdings gets a digest; with no
    Resend key the email row is pending, and WhatsApp is pending
    because it is not configured. No network is touched."""
    verified_user(client, store)
    headers = auth_headers(client)
    client.post("/api/holdings",
                json={"symbol": "GP", "quantity": 100, "buy_price": 200.0},
                headers=headers)
    # Stub the live fetch so no network is needed: score from stored data.
    from app import digest as digest_mod
    from app.scoring import ScoreResult

    def fake_score(session, symbol):
        return ScoreResult(
            symbol=symbol, date="2026-11-26", close=225.9,
            prev_close=224.0, change_pct=0.85, bars=482, score=64,
            signal="Buy", fundamentals_available=True), False

    monkeypatch.setattr(digest_mod, "_score_symbol", fake_score)
    resp = client.post("/api/digest/run?kind=closing",
                       headers={"X-Cron-Secret": "test-cron-secret"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "closing"
    assert body["users"] == 1
    assert body["results"][0]["email"] == "user@example.com"
    assert "pending" in body["results"][0]["email_status"]
    # Dedupe: a second run does not resend the email.
    resp2 = client.post("/api/digest/run?kind=closing",
                        headers={"X-Cron-Secret": "test-cron-secret"})
    assert resp2.json()["results"][0]["email_status"] == "pending: Email not configured (RESEND_API_KEY is not set)"
    rows = store.fetchall("SELECT * FROM digest_log")
    assert len([r for r in rows if r["channel"] == "email"]) == 1
    # The signal was stored.
    sig = store.fetchone(
        "SELECT * FROM holding_signals WHERE symbol = 'GP'")
    assert sig is not None and sig["score"] == 64


def test_send_now_cooldown(client, store, monkeypatch):
    verified_user(client, store)
    headers = auth_headers(client)
    from app import digest as digest_mod

    def fake_score(session, symbol):
        return None, False

    monkeypatch.setattr(digest_mod, "_score_symbol", fake_score)
    resp = client.post("/api/digest/send-now", json={}, headers=headers)
    assert resp.status_code == 200, resp.text
    resp = client.post("/api/digest/send-now", json={}, headers=headers)
    assert resp.status_code == 429


def test_real_dse_data_gp_and_rdfood():
    """Score GP and RDFOOD from the REAL DSE API. Skipped when the
    network or the DSE endpoint is unavailable."""
    from datetime import date, timedelta

    from app.dse_client import PoliteSession, fetch_history
    from app.fundamentals import get_fundamentals
    from app.scoring import score_latest

    session = PoliteSession()
    try:
        end = date(2026, 11, 26)
        start = end - timedelta(days=730)
        results = {}
        for symbol in ("GP", "RDFOOD"):
            try:
                bars = fetch_history(session, symbol, start, end)
            except (FetchError, FetchBlocked) as exc:
                pytest.skip(f"DSE API unavailable for {symbol}: {exc}")
            assert len(bars) > 200, f"{symbol}: only {len(bars)} bars"
            dates = [b["date"] for b in bars]
            closes = [float(b["close"]) for b in bars]
            vols = [float(b["volume"] or 0) for b in bars]
            result = score_latest(symbol, dates, closes, vols,
                                  get_fundamentals(symbol))
            assert result is not None
            assert 0 <= result.score <= 100
            assert result.signal in ("Buy", "Hold", "Sell")
            results[symbol] = result
        # These exact values match the live site for the same closes.
        assert results["GP"].score == 64
        assert results["GP"].signal == "Buy"
        assert results["RDFOOD"].score == 78
        assert results["RDFOOD"].signal == "Buy"
    finally:
        session.close()
    # Sanity against the known 26 Nov 2026 closes.
    assert results["GP"].close == pytest.approx(225.9)
    assert results["RDFOOD"].close == pytest.approx(23.0)
