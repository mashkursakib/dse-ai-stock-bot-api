"""Manual bKash payments for v1. No payment gateway integration.

Flow: the user pays by bKash to the business number shown by
GET /api/config (BKASH_NUMBER env var, unset until confirmed),
then submits the transaction id here. An admin reviews the
submission and approves it, which activates the subscription.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from . import config
from .auth import get_current_user
from .db import Store, get_store, now_utc

router = APIRouter(tags=["payments"])


class PaymentSubmitIn(BaseModel):
    trx_id: str
    amount: float | None = None
    bkash_number: str | None = None


class VerifyPaymentIn(BaseModel):
    submission_id: int
    approve: bool


def _require_admin(request: Request) -> None:
    secret = request.headers.get("X-Admin-Secret", "")
    if not config.admin_secret():
        raise HTTPException(status_code=500,
                            detail="ADMIN_SECRET is not configured.")
    if secret != config.admin_secret():
        raise HTTPException(status_code=403, detail="Forbidden.")


def _public_submission(row: dict) -> dict:
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "bkash_number": row.get("bkash_number"),
        "trx_id": row["trx_id"],
        "amount": row.get("amount"),
        "status": row["status"],
        "submitted_at": row.get("submitted_at"),
        "reviewed_at": row.get("reviewed_at"),
    }


@router.post("/api/payments/submit", status_code=201)
def submit_payment(body: PaymentSubmitIn,
                   user: dict = Depends(get_current_user),
                   store: Store = Depends(get_store)):
    trx_id = body.trx_id.strip()
    if not trx_id:
        raise HTTPException(status_code=400,
                            detail="Transaction id is required.")
    if body.amount is not None and body.amount <= 0:
        raise HTTPException(status_code=400,
                            detail="Amount must be greater than 0.")
    sub_id = store.insert(
        "INSERT INTO payment_submissions (user_id, bkash_number, trx_id, "
        "amount) VALUES (%(uid)s, %(num)s, %(trx)s, %(amt)s)",
        {"uid": user["id"], "num": body.bkash_number, "trx": trx_id,
         "amt": body.amount})
    row = store.fetchone(
        "SELECT * FROM payment_submissions WHERE id = %(id)s",
        {"id": sub_id})
    return _public_submission(row)


@router.get("/api/payments/mine")
def my_payments(user: dict = Depends(get_current_user),
                store: Store = Depends(get_store)):
    rows = store.fetchall(
        "SELECT * FROM payment_submissions WHERE user_id = %(uid)s "
        "ORDER BY submitted_at DESC",
        {"uid": user["id"]})
    return {"submissions": [_public_submission(r) for r in rows]}


@router.get("/api/admin/payments")
def list_payments(request: Request, status: str | None = None,
                  store: Store = Depends(get_store)):
    _require_admin(request)
    if status:
        rows = store.fetchall(
            "SELECT * FROM payment_submissions WHERE status = %(s)s "
            "ORDER BY submitted_at DESC",
            {"s": status})
    else:
        rows = store.fetchall(
            "SELECT * FROM payment_submissions "
            "ORDER BY submitted_at DESC")
    return [_public_submission(r) for r in rows]


@router.post("/api/admin/verify-payment")
def verify_payment(request: Request, body: VerifyPaymentIn,
                   store: Store = Depends(get_store)):
    _require_admin(request)
    row = store.fetchone(
        "SELECT * FROM payment_submissions WHERE id = %(id)s",
        {"id": body.submission_id})
    if row is None:
        raise HTTPException(status_code=404, detail="Submission not found.")
    status = "verified" if body.approve else "rejected"
    store.execute(
        "UPDATE payment_submissions SET status = %(s)s, "
        "reviewed_at = %(now)s WHERE id = %(id)s",
        {"s": status, "now": store.dt(now_utc()), "id": row["id"]})
    if body.approve:
        store.execute(
            "UPDATE users SET subscription_status = 'active' "
            "WHERE id = %(uid)s",
            {"uid": row["user_id"]})
    updated = store.fetchone(
        "SELECT * FROM payment_submissions WHERE id = %(id)s",
        {"id": row["id"]})
    return _public_submission(updated)


@router.post("/api/admin/activate")
def activate(request: Request, body: dict,
             store: Store = Depends(get_store)):
    _require_admin(request)
    email = str(body.get("email") or "").strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="email is required.")
    user = store.fetchone(
        "SELECT * FROM users WHERE email = %(email)s", {"email": email})
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    store.execute(
        "UPDATE users SET subscription_status = 'active' WHERE id = %(id)s",
        {"id": user["id"]})
    return {"ok": True, "email": email, "subscription_status": "active"}
