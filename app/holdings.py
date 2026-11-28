"""Holdings CRUD and the public symbols list.

Symbols are validated against the bundled 686-code list
(app/data/instruments.json, generated from the dse-feed exports
manifest). GET returns each holding enriched with its latest
stored signal/score/close from holding_signals, plus gain/loss
against the buy price when a close is available.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .auth import get_current_user
from .db import Store, get_store
from .dse_client import PoliteSession, fetch_instruments

router = APIRouter(tags=["holdings"])

DATA_DIR = Path(__file__).resolve().parent / "data"

_symbols_cache: list[str] | None = None


def load_symbols() -> list[str]:
    global _symbols_cache
    if _symbols_cache is not None:
        return _symbols_cache
    path = DATA_DIR / "instruments.json"
    if path.is_file():
        raw = json.loads(path.read_text())
        _symbols_cache = sorted({str(s).upper() for s in raw["symbols"]})
        return _symbols_cache
    # Fall back to fetching the DSE instruments endpoint at startup.
    try:
        session = PoliteSession()
        try:
            _symbols_cache = fetch_instruments(session)
        finally:
            session.close()
    except Exception:
        _symbols_cache = []
    return _symbols_cache


def reset_symbols_cache() -> None:
    global _symbols_cache
    _symbols_cache = None


class HoldingIn(BaseModel):
    symbol: str
    quantity: float
    buy_price: float = 0.0


class HoldingPatch(BaseModel):
    quantity: float | None = None
    buy_price: float | None = None


def _validate(symbol: str, quantity: float, buy_price: float) -> str:
    symbol = symbol.strip().upper()
    if symbol not in load_symbols():
        raise HTTPException(status_code=400,
                            detail=f"Unknown DSE symbol: {symbol}")
    if quantity <= 0:
        raise HTTPException(status_code=400,
                            detail="Quantity must be greater than 0.")
    if buy_price < 0:
        raise HTTPException(status_code=400,
                            detail="Buy price cannot be negative.")
    return symbol


def _enrich(store: Store, user_id: int, holding: dict) -> dict:
    sig = store.fetchone(
        "SELECT * FROM holding_signals WHERE user_id = %(uid)s "
        "AND symbol = %(sym)s ORDER BY date DESC LIMIT 1",
        {"uid": user_id, "sym": holding["symbol"]})
    close = sig["close"] if sig else None
    buy_price = float(holding["buy_price"] or 0)
    quantity = float(holding["quantity"] or 0)
    gain_loss = None
    gain_loss_pct = None
    if close is not None and buy_price > 0:
        gain_loss = (float(close) - buy_price) * quantity
        gain_loss_pct = (float(close) / buy_price - 1.0) * 100.0
    return {
        "id": holding["id"],
        "symbol": holding["symbol"],
        "quantity": quantity,
        "buy_price": buy_price,
        "created_at": holding.get("created_at"),
        "updated_at": holding.get("updated_at"),
        "last_close": close,
        "last_score": sig["score"] if sig else None,
        "last_signal": sig["signal"] if sig else None,
        "last_date": sig["date"] if sig else None,
        "gain_loss": gain_loss,
        "gain_loss_pct": gain_loss_pct,
    }


@router.get("/api/symbols")
def list_symbols():
    symbols = load_symbols()
    return {"count": len(symbols), "symbols": symbols}


@router.get("/api/holdings")
def list_holdings(user: dict = Depends(get_current_user),
                  store: Store = Depends(get_store)):
    rows = store.fetchall(
        "SELECT * FROM holdings WHERE user_id = %(uid)s ORDER BY symbol",
        {"uid": user["id"]})
    return {"holdings": [_enrich(store, user["id"], r) for r in rows]}


@router.post("/api/holdings", status_code=201)
def create_holding(body: HoldingIn,
                   user: dict = Depends(get_current_user),
                   store: Store = Depends(get_store)):
    symbol = _validate(body.symbol, body.quantity, body.buy_price)
    existing = store.fetchone(
        "SELECT * FROM holdings WHERE user_id = %(uid)s "
        "AND symbol = %(sym)s",
        {"uid": user["id"], "sym": symbol})
    if existing is not None:
        raise HTTPException(
            status_code=400,
            detail=f"You already hold {symbol}. Update it instead.")
    from .db import now_utc
    hid = store.insert(
        "INSERT INTO holdings (user_id, symbol, quantity, buy_price, "
        "updated_at) VALUES (%(uid)s, %(sym)s, %(qty)s, %(price)s, %(now)s)",
        {"uid": user["id"], "sym": symbol, "qty": body.quantity,
         "price": body.buy_price, "now": store.dt(now_utc())})
    row = store.fetchone("SELECT * FROM holdings WHERE id = %(id)s",
                         {"id": hid})
    return _enrich(store, user["id"], row)


@router.put("/api/holdings/{holding_id}")
def update_holding(holding_id: int, body: HoldingPatch,
                   user: dict = Depends(get_current_user),
                   store: Store = Depends(get_store)):
    row = store.fetchone(
        "SELECT * FROM holdings WHERE id = %(id)s AND user_id = %(uid)s",
        {"id": holding_id, "uid": user["id"]})
    if row is None:
        raise HTTPException(status_code=404, detail="Holding not found.")
    quantity = body.quantity if body.quantity is not None else float(row["quantity"])
    buy_price = body.buy_price if body.buy_price is not None else float(row["buy_price"])
    _validate(row["symbol"], quantity, buy_price)
    from .db import now_utc
    store.execute(
        "UPDATE holdings SET quantity = %(qty)s, buy_price = %(price)s, "
        "updated_at = %(now)s WHERE id = %(id)s",
        {"qty": quantity, "price": buy_price,
         "now": store.dt(now_utc()), "id": holding_id})
    updated = store.fetchone("SELECT * FROM holdings WHERE id = %(id)s",
                             {"id": holding_id})
    return _enrich(store, user["id"], updated)


@router.delete("/api/holdings/{holding_id}")
def delete_holding(holding_id: int,
                   user: dict = Depends(get_current_user),
                   store: Store = Depends(get_store)):
    row = store.fetchone(
        "SELECT * FROM holdings WHERE id = %(id)s AND user_id = %(uid)s",
        {"id": holding_id, "uid": user["id"]})
    if row is None:
        raise HTTPException(status_code=404, detail="Holding not found.")
    store.execute("DELETE FROM holdings WHERE id = %(id)s",
                  {"id": holding_id})
    return {"ok": True, "message": f"Removed {row['symbol']} from your holdings."}
