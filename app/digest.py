"""Digest engine and senders.

TWO digests a day, Sunday to Thursday (DSE trading days):
- Morning, around 09:30 Dhaka, before the 10:00 DSE open, based on
  the latest available closes (the history fetch naturally ends at
  the last trading day).
- Closing, around 15:30 Dhaka, after the 15:00 close, based on
  that day's closes. If the DSE day-end archive has not published
  today's bars yet when the run happens, the digest falls back to
  the latest available bars and says so.

POST /api/digest/run takes a kind, "morning" or "closing", as a
query parameter (?kind=morning) or in the JSON body {"kind": ...}.
The GitHub Actions workflow passes the matching kind. digest_log
dedupe is (user_id, run_date, channel, kind), so a retried run
never double-sends either digest.

Eligible users: email_verified AND subscription trial (still in
trial) or active. Every digest carries the line: "This is research,
not investment advice. Prices can fall as well as rise, and past
prices do not predict future returns."
"""

from __future__ import annotations

import html as html_lib
import logging
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from . import config
from .auth import effective_status, get_current_user
from .db import Store, get_store, now_utc, parse_dt
from .dse_client import FetchError, PoliteSession, fetch_history
from .emailer import send_email
from .fundamentals import get_fundamentals
from .scoring import score_latest
from .whatsapp import send_template, whatsapp_configured

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/digest", tags=["digest"])

DHAKA = ZoneInfo("Asia/Dhaka")
DISCLAIMER = ("This is research, not investment advice. Prices can fall "
              "as well as rise, and past prices do not predict future "
              "returns.")
KINDS = ("morning", "closing", "manual")
SEND_NOW_COOLDOWN = timedelta(hours=1)


class RunIn(BaseModel):
    kind: str | None = None


class SendNowIn(BaseModel):
    kind: str | None = None


def _dhaka_today() -> date:
    return now_utc().astimezone(DHAKA).date()


def _eligible_users(store: Store) -> list[dict]:
    users = store.fetchall(
        "SELECT * FROM users WHERE email_verified = %(v)s",
        {"v": True if store.is_postgres else 1})
    eligible = []
    for user in users:
        status = effective_status(store, user)
        if status in ("trial", "active"):
            eligible.append(user)
    return eligible


def _score_symbol(session: PoliteSession, symbol: str):
    """Fetch 2 years of history and score the latest bar.

    Returns (ScoreResult, used_fallback: bool) or (None, False) when
    the fetch fails or there are no bars. used_fallback is True for
    a closing digest when today's bars are not published yet.
    """
    today = _dhaka_today()
    start = today - timedelta(days=730)
    try:
        bars = fetch_history(session, symbol, start, today)
    except FetchError as exc:
        log.warning("fetch_history %s failed: %s", symbol, exc)
        return None, False
    if not bars:
        return None, False
    dates = [b["date"] for b in bars]
    closes = [float(b["close"]) for b in bars]
    vols = [float(b["volume"] or 0) for b in bars]
    fund = get_fundamentals(symbol)
    result = score_latest(symbol, dates, closes, vols, fund,
                          fund_source="bundled")
    fallback = dates[-1] != today.isoformat()
    return result, fallback


def _store_signal(store: Store, user_id: int, result) -> None:
    sql_pg = (
        "INSERT INTO holding_signals (user_id, symbol, date, close, "
        "score, signal) VALUES (%(uid)s, %(sym)s, %(d)s, %(close)s, "
        "%(score)s, %(sig)s) "
        "ON CONFLICT (user_id, symbol, date) DO UPDATE SET "
        "close = EXCLUDED.close, score = EXCLUDED.score, "
        "signal = EXCLUDED.signal")
    sql_sqlite = (
        "INSERT OR REPLACE INTO holding_signals (user_id, symbol, date, "
        "close, score, signal) VALUES (%(uid)s, %(sym)s, %(d)s, "
        "%(close)s, %(score)s, %(sig)s)")
    store.execute(sql_pg if store.is_postgres else sql_sqlite,
                  {"uid": user_id, "sym": result.symbol, "d": result.date,
                   "close": result.close, "score": result.score,
                   "sig": result.signal})


def _log_digest(store: Store, user_id: int, run_date: date, channel: str,
                kind: str, status: str, detail: str) -> None:
    sql_pg = (
        "INSERT INTO digest_log (user_id, run_date, channel, kind, "
        "status, detail) VALUES (%(uid)s, %(d)s, %(ch)s, %(k)s, "
        "%(s)s, %(detail)s) "
        "ON CONFLICT (user_id, run_date, channel, kind) DO UPDATE SET "
        "status = EXCLUDED.status, detail = EXCLUDED.detail, "
        "created_at = now()")
    sql_sqlite = (
        "INSERT OR REPLACE INTO digest_log (user_id, run_date, channel, "
        "kind, status, detail) VALUES (%(uid)s, %(d)s, %(ch)s, %(k)s, "
        "%(s)s, %(detail)s)")
    store.execute(sql_pg if store.is_postgres else sql_sqlite,
                  {"uid": user_id, "d": run_date.isoformat(), "ch": channel,
                   "k": kind, "s": status, "detail": detail})


def _already_sent(store: Store, user_id: int, run_date: date,
                  channel: str, kind: str) -> bool:
    row = store.fetchone(
        "SELECT * FROM digest_log WHERE user_id = %(uid)s "
        "AND run_date = %(d)s AND channel = %(ch)s AND kind = %(k)s",
        {"uid": user_id, "d": run_date.isoformat(), "ch": channel,
         "k": kind})
    return bool(row and row.get("status") == "sent")


def _counts(rows: list[dict]) -> tuple[int, int, int]:
    buy = sum(1 for r in rows if r["signal"] == "Buy")
    sell = sum(1 for r in rows if r["signal"] == "Sell")
    hold = sum(1 for r in rows if r["signal"] == "Hold")
    return buy, hold, sell


def build_digest(user: dict, kind: str, run_date: date,
                 rows: list[dict], fallback: bool) -> tuple[str, str, str]:
    """Build (subject, plain text, HTML) for one user.

    rows: per-holding dicts with symbol, close, change_pct, score,
    signal, buy_price, quantity, gain_loss, gain_loss_pct.
    """
    label = "Daily" if kind == "manual" else kind.capitalize()
    date_str = run_date.isoformat()
    buy, hold, sell = _counts(rows)
    subject = (f"DSE AI Stock Bot {label} digest, {date_str}: "
               f"{buy} Buy, {hold} Hold, {sell} Sell")
    lines = [f"DSE AI Stock Bot {label} digest, {date_str}",
             "",
             f"Buy: {buy}, Hold: {hold}, Sell: {sell}"]
    if fallback:
        lines.append("Note: today's closes were not published yet, so "
                     "this digest is based on the latest available closes.")
    elif kind == "morning":
        lines.append("Based on the latest available closes, before the "
                     "10:00 DSE open.")
    else:
        lines.append("Based on today's closes, after the 15:00 DSE close.")
    lines.append("")
    if not rows:
        lines.append("You have no holdings yet. Add holdings on "
                     "trading.masconsultancy.org to get signals here.")
    for r in rows:
        change = (f"{r['change_pct']:+.2f}%" if r.get("change_pct") is not None
                  else "n/a")
        line = (f"{r['symbol']}: close {r['close']:.2f} ({change}), "
                f"score {r['score']}, signal {r['signal']}")
        if r.get("buy_price"):
            gl = r.get("gain_loss")
            glp = r.get("gain_loss_pct")
            if gl is not None:
                line += (f", buy {r['buy_price']:.2f}, "
                         f"gain/loss {gl:+.2f} ({glp:+.2f}%)")
        lines.append(line)
    lines.append("")
    lines.append(DISCLAIMER)
    text = "\n".join(lines)
    html_rows = "".join(
        f"<li><b>{html_lib.escape(str(r['symbol']))}</b>: close "
        f"{r['close']:.2f}, score {r['score']}, signal "
        f"{html_lib.escape(str(r['signal']))}</li>" for r in rows)
    html_body = (
        f"<h2>DSE AI Stock Bot {label} digest, {date_str}</h2>"
        f"<p>Buy: {buy}, Hold: {hold}, Sell: {sell}</p>"
        + (f"<p>Note: today's closes were not published yet, so this "
           f"digest is based on the latest available closes.</p>"
           if fallback else "")
        + (f"<ul>{html_rows}</ul>" if rows else
           "<p>You have no holdings yet.</p>")
        + f"<p>{DISCLAIMER}</p>")
    return subject, text, html_body


def _user_digest_rows(store: Store, user_id: int, run_date: date,
                      signals: dict[str, object]) -> list[dict]:
    holdings = store.fetchall(
        "SELECT * FROM holdings WHERE user_id = %(uid)s ORDER BY symbol",
        {"uid": user_id})
    rows = []
    for h in holdings:
        result = signals.get(h["symbol"])
        if result is None:
            # No fresh score: fall back to the latest stored signal.
            sig = store.fetchone(
                "SELECT * FROM holding_signals WHERE user_id = %(uid)s "
                "AND symbol = %(sym)s ORDER BY date DESC LIMIT 1",
                {"uid": user_id, "sym": h["symbol"]})
            if sig is None:
                continue
            rows.append({
                "symbol": h["symbol"], "close": float(sig["close"]),
                "change_pct": None, "score": sig["score"],
                "signal": sig["signal"],
                "buy_price": float(h["buy_price"] or 0),
                "quantity": float(h["quantity"] or 0),
                "gain_loss": None, "gain_loss_pct": None,
            })
            continue
        buy_price = float(h["buy_price"] or 0)
        quantity = float(h["quantity"] or 0)
        gain_loss = gain_loss_pct = None
        if buy_price > 0:
            gain_loss = (result.close - buy_price) * quantity
            gain_loss_pct = (result.close / buy_price - 1.0) * 100.0
        rows.append({
            "symbol": h["symbol"], "close": result.close,
            "change_pct": result.change_pct, "score": result.score,
            "signal": result.signal, "buy_price": buy_price,
            "quantity": quantity, "gain_loss": gain_loss,
            "gain_loss_pct": gain_loss_pct,
        })
    return rows


def _send_to_user(store: Store, user: dict, kind: str, run_date: date,
                  rows: list[dict], fallback: bool) -> dict:
    """Send email and WhatsApp for one user, logging each channel."""
    subject, text, html_body = build_digest(user, kind, run_date, rows,
                                            fallback)
    out: dict[str, str] = {}
    if _already_sent(store, user["id"], run_date, "email", kind):
        out["email_status"] = "already_sent"
    else:
        sent, detail = send_email(user["email"], subject, text, html_body)
        _log_digest(store, user["id"], run_date, "email", kind,
                    "sent" if sent else "pending", detail)
        out["email_status"] = "sent" if sent else f"pending: {detail}"
    wa_number = user.get("whatsapp_number")
    if user.get("whatsapp_opt_in") and wa_number:
        if _already_sent(store, user["id"], run_date, "whatsapp", kind):
            out["whatsapp_status"] = "already_sent"
        elif whatsapp_configured():
            digest_label = ("Daily" if kind == "manual"
                            else kind.capitalize())
            body = (f"DSE AI Stock Bot {digest_label} digest, "
                    f"{run_date.isoformat()}\n{text.split(chr(10), 2)[-1]}")
            sent, detail = send_template(str(wa_number), body[:900])
            _log_digest(store, user["id"], run_date, "whatsapp", kind,
                        "sent" if sent else "failed", detail)
            out["whatsapp_status"] = "sent" if sent else f"failed: {detail}"
        else:
            _log_digest(store, user["id"], run_date, "whatsapp", kind,
                        "pending", "WhatsApp not configured")
            out["whatsapp_status"] = "pending: WhatsApp not configured"
    else:
        out["whatsapp_status"] = "skipped: no WhatsApp opt-in"
    return out


def _run_digest(store: Store, kind: str,
                session: PoliteSession | None = None) -> dict:
    run_date = _dhaka_today()
    users = _eligible_users(store)
    symbols: set[str] = set()
    for user in users:
        rows = store.fetchall(
            "SELECT symbol FROM holdings WHERE user_id = %(uid)s",
            {"uid": user["id"]})
        symbols.update(r["symbol"] for r in rows)
    signals: dict[str, object] = {}
    any_fallback = False
    own_session = session is None
    if own_session:
        session = PoliteSession()
    try:
        for symbol in sorted(symbols):
            result, fallback = _score_symbol(session, symbol)
            if result is not None:
                signals[symbol] = result
                if fallback:
                    any_fallback = True
    finally:
        if own_session:
            session.close()
    results: list[dict] = []
    for user in users:
        rows = _user_digest_rows(store, user["id"], run_date, signals)
        # Store fresh signals for this user's holdings.
        for row in rows:
            result = signals.get(row["symbol"])
            if result is not None:
                _store_signal(store, user["id"], result)
        sent = _send_to_user(store, user, kind, run_date, rows,
                             any_fallback if kind == "closing" else False)
        results.append({"email": user["email"], "holdings": len(rows),
                        **sent})
    return {"kind": kind, "run_date": run_date.isoformat(),
            "users": len(users), "symbols_scored": len(signals),
            "fallback_to_latest_closes": any_fallback,
            "results": results}


@router.post("/run")
def run_digest(request: Request, body: RunIn | None = None,
               store: Store = Depends(get_store)):
    secret = request.headers.get("X-Cron-Secret", "")
    if not config.cron_secret():
        raise HTTPException(status_code=500,
                            detail="CRON_SECRET is not configured.")
    if secret != config.cron_secret():
        raise HTTPException(status_code=403, detail="Forbidden.")
    kind = request.query_params.get("kind") or (body.kind if body else None)
    kind = (kind or "morning").strip().lower()
    if kind not in ("morning", "closing"):
        raise HTTPException(
            status_code=400,
            detail="kind must be 'morning' or 'closing'.")
    return _run_digest(store, kind)


@router.post("/send-now")
def send_now(body: SendNowIn | None = None,
             user: dict = Depends(get_current_user),
             store: Store = Depends(get_store)):
    kind = (body.kind if body else None) or "manual"
    if kind not in KINDS:
        raise HTTPException(
            status_code=400,
            detail="kind must be 'morning', 'closing' or 'manual'.")
    run_date = _dhaka_today()
    last = store.fetchone(
        "SELECT * FROM digest_log WHERE user_id = %(uid)s "
        "AND channel = 'email' AND kind = 'manual' "
        "ORDER BY created_at DESC LIMIT 1",
        {"uid": user["id"]})
    if last is not None:
        created = parse_dt(last.get("created_at"))
        if created is not None and now_utc() - created < SEND_NOW_COOLDOWN:
            raise HTTPException(
                status_code=429,
                detail="You already sent a digest in the last hour. "
                       "Try again later.")
    session = PoliteSession()
    try:
        symbols = [r["symbol"] for r in store.fetchall(
            "SELECT symbol FROM holdings WHERE user_id = %(uid)s",
            {"uid": user["id"]})]
        signals: dict[str, object] = {}
        any_fallback = False
        for symbol in symbols:
            result, fallback = _score_symbol(session, symbol)
            if result is not None:
                signals[symbol] = result
                _store_signal(store, user["id"], result)
                if fallback:
                    any_fallback = True
    finally:
        session.close()
    rows = _user_digest_rows(store, user["id"], run_date, signals)
    label_kind = "morning" if kind == "manual" else kind
    sent = _send_to_user(store, user, kind, run_date, rows, any_fallback)
    return {"kind": kind, "run_date": run_date.isoformat(),
            "holdings": len(rows), **sent}
