"""Auth: bcrypt passwords, 30-day session tokens, email
verification, password reset, per-email sign-in rate limiting.

Signup creates a 7-day trial. Login returns a 30-day Bearer token
stored in the sessions table. Trial users past trial_ends_at are
treated as expired on read (the stored status is updated when
noticed). Pricing and payment gateway are NOT decided; payment is
manual bKash (see payments.py), no gateway integration here.
"""

from __future__ import annotations

import logging
import math
import re
import secrets
from datetime import timedelta

import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from . import config
from .db import Store, get_store, now_utc, parse_dt
from .emailer import send_email

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])

SESSION_TTL = timedelta(days=30)
VERIFY_TTL = timedelta(days=2)
RESET_TTL = timedelta(hours=1)
TRIAL_DAYS = 7
RATE_WINDOW = timedelta(minutes=15)
RATE_MAX_FAILURES = 5

GENERIC_SIGNIN_ERROR = "Email or password is incorrect. Check both and try again."
LOCKOUT_ERROR = "Too many failed sign-in attempts. Try again in a few minutes."
DUPLICATE_EMAIL_ERROR = "An account with this email already exists. Sign in instead."
RESET_INVALID_ERROR = "That reset code is invalid or has expired. Request a new one."
RESET_SENT_MESSAGE = "If an account exists for that email, a reset link has been sent."
VERIFY_INVALID_ERROR = "That verification link is invalid or has expired."

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class SignupIn(BaseModel):
    email: str
    password: str
    whatsapp_number: str | None = None


class LoginIn(BaseModel):
    email: str
    password: str


class VerifyIn(BaseModel):
    token: str


class ForgotIn(BaseModel):
    email: str


class ResetIn(BaseModel):
    token: str
    new_password: str


class MePatch(BaseModel):
    whatsapp_number: str | None = None
    whatsapp_opt_in: bool | None = None


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), password_hash.encode())
    except (ValueError, TypeError):
        return False


def new_token() -> str:
    return secrets.token_hex(24)


def get_user_by_email(store: Store, email: str) -> dict | None:
    return store.fetchone(
        "SELECT * FROM users WHERE email = %(email)s",
        {"email": email.strip().lower()})


def get_user_by_id(store: Store, user_id: int) -> dict | None:
    return store.fetchone(
        "SELECT * FROM users WHERE id = %(id)s", {"id": user_id})


def effective_status(store: Store, user: dict) -> str:
    """Trial users past trial_ends_at count as expired.

    The stored status is updated when this is noticed, so later
    reads stay consistent.
    """
    status = user.get("subscription_status") or "trial"
    if status == "trial":
        ends = parse_dt(user.get("trial_ends_at"))
        if ends is not None and ends <= now_utc():
            store.execute(
                "UPDATE users SET subscription_status = %(s)s "
                "WHERE id = %(id)s",
                {"s": "expired", "id": user["id"]})
            return "expired"
    return status


def trial_days_left(user: dict) -> int:
    ends = parse_dt(user.get("trial_ends_at"))
    if ends is None:
        return 0
    seconds = (ends - now_utc()).total_seconds()
    if seconds <= 0:
        return 0
    return math.ceil(seconds / 86400)


def public_user(store: Store, user: dict) -> dict:
    status = effective_status(store, user)
    return {
        "id": user["id"],
        "email": user["email"],
        "email_verified": bool(user.get("email_verified")),
        "whatsapp_number": user.get("whatsapp_number"),
        "whatsapp_opt_in": bool(user.get("whatsapp_opt_in")),
        "subscription_status": status,
        "trial_ends_at": user.get("trial_ends_at"),
        "trial_days_left": trial_days_left(user) if status == "trial" else 0,
        "created_at": user.get("created_at"),
    }


def _bearer_token(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


def get_current_user(request: Request,
                     store: Store = Depends(get_store)) -> dict:
    token = _bearer_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    row = store.fetchone(
        "SELECT * FROM sessions WHERE token = %(token)s",
        {"token": token})
    if row is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    expires = parse_dt(row.get("expires_at"))
    if expires is None or expires <= now_utc():
        store.execute("DELETE FROM sessions WHERE token = %(token)s",
                      {"token": token})
        raise HTTPException(status_code=401, detail="Not authenticated")
    user = get_user_by_id(store, row["user_id"])
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def _attempts_row(store: Store, email: str) -> dict | None:
    return store.fetchone(
        "SELECT * FROM sign_in_attempts WHERE email = %(email)s",
        {"email": email})


def is_locked(store: Store, email: str) -> bool:
    row = _attempts_row(store, email)
    if not row:
        return False
    locked_until = parse_dt(row.get("locked_until"))
    return bool(locked_until and locked_until > now_utc())


def record_failed_signin(store: Store, email: str) -> None:
    now = now_utc()
    row = _attempts_row(store, email)
    if row is None:
        store.execute(
            "INSERT INTO sign_in_attempts (email, fail_count, "
            "window_started_at) VALUES (%(email)s, 1, %(now)s)",
            {"email": email, "now": store.dt(now)})
        return
    window_start = parse_dt(row["window_started_at"]) or now
    if now - window_start >= RATE_WINDOW:
        fail_count, window_start = 1, now
    else:
        fail_count = (row["fail_count"] or 0) + 1
    locked_until = None
    if fail_count >= RATE_MAX_FAILURES:
        locked_until = now + RATE_WINDOW
    store.execute(
        "UPDATE sign_in_attempts SET fail_count = %(count)s, "
        "window_started_at = %(window)s, locked_until = %(locked)s "
        "WHERE email = %(email)s",
        {"count": fail_count, "window": store.dt(window_start),
         "locked": store.dt(locked_until), "email": email})


def clear_signin_attempts(store: Store, email: str) -> None:
    store.execute(
        "DELETE FROM sign_in_attempts WHERE email = %(email)s",
        {"email": email})


def _send_verification_email(store: Store, user: dict) -> tuple[bool, str]:
    token = new_token()
    store.execute(
        "DELETE FROM email_verifications WHERE user_id = %(id)s",
        {"id": user["id"]})
    store.execute(
        "INSERT INTO email_verifications (token, user_id, expires_at) "
        "VALUES (%(token)s, %(id)s, %(exp)s)",
        {"token": token, "id": user["id"],
         "exp": store.dt(now_utc() + VERIFY_TTL)})
    if not config.resend_api_key():
        return False, "Email is not configured, so no verification email was sent. Your account was created and your 7-day trial has started."
    link = f"{config.app_base_url()}/login.html?verify={token}"
    text = (f"Welcome to the DSE AI Stock Bot.\n\n"
            f"Please verify your email by opening this link:\n{link}\n\n"
            f"The link expires in 2 days.")
    html = (f"<p>Welcome to the DSE AI Stock Bot.</p>"
            f"<p>Please verify your email by opening this link:</p>"
            f'<p><a href="{link}">{link}</a></p>'
            f"<p>The link expires in 2 days.</p>")
    sent, detail = send_email(user["email"], "Verify your DSE AI Stock Bot account",
                              text, html)
    return sent, detail


@router.post("/signup", status_code=201)
def signup(body: SignupIn, store: Store = Depends(get_store)):
    email = body.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    if len(body.password) < 8:
        raise HTTPException(status_code=400,
                            detail="Password must be at least 8 characters.")
    if get_user_by_email(store, email) is not None:
        raise HTTPException(status_code=400, detail=DUPLICATE_EMAIL_ERROR)
    trial_ends = now_utc() + timedelta(days=TRIAL_DAYS)
    user_id = store.insert(
        "INSERT INTO users (email, password_hash, whatsapp_number, "
        "subscription_status, trial_ends_at) "
        "VALUES (%(email)s, %(hash)s, %(wa)s, 'trial', %(ends)s)",
        {"email": email, "hash": hash_password(body.password),
         "wa": body.whatsapp_number, "ends": store.dt(trial_ends)})
    user = get_user_by_id(store, user_id)
    sent, note = _send_verification_email(store, user)
    return {
        "user": public_user(store, user),
        "email_sent": sent,
        "note": (note if not sent else
                 "Verification email sent. Please check your inbox."),
    }


@router.post("/login")
def login(body: LoginIn, store: Store = Depends(get_store)):
    email = body.email.strip().lower()
    if is_locked(store, email):
        raise HTTPException(status_code=429, detail=LOCKOUT_ERROR)
    user = get_user_by_email(store, email)
    if user is None or not verify_password(user["password_hash"], body.password):
        record_failed_signin(store, email)
        if is_locked(store, email):
            raise HTTPException(status_code=429, detail=LOCKOUT_ERROR)
        raise HTTPException(status_code=401, detail=GENERIC_SIGNIN_ERROR)
    clear_signin_attempts(store, email)
    token = new_token()
    store.execute(
        "INSERT INTO sessions (token, user_id, expires_at) "
        "VALUES (%(token)s, %(id)s, %(exp)s)",
        {"token": token, "id": user["id"],
         "exp": store.dt(now_utc() + SESSION_TTL)})
    return {"access_token": token, "token_type": "bearer",
            "user": public_user(store, user)}


@router.post("/verify")
def verify(body: VerifyIn, store: Store = Depends(get_store)):
    row = store.fetchone(
        "SELECT * FROM email_verifications WHERE token = %(token)s",
        {"token": body.token})
    if row is None:
        raise HTTPException(status_code=400, detail=VERIFY_INVALID_ERROR)
    expires = parse_dt(row.get("expires_at"))
    if expires is None or expires <= now_utc():
        store.execute(
            "DELETE FROM email_verifications WHERE token = %(token)s",
            {"token": body.token})
        raise HTTPException(status_code=400, detail=VERIFY_INVALID_ERROR)
    store.execute(
        "UPDATE users SET email_verified = %(v)s WHERE id = %(id)s",
        {"v": True if store.is_postgres else 1, "id": row["user_id"]})
    store.execute(
        "DELETE FROM email_verifications WHERE token = %(token)s",
        {"token": body.token})
    return {"ok": True, "message": "Email verified."}


@router.post("/forgot")
def forgot(body: ForgotIn, store: Store = Depends(get_store)):
    email = body.email.strip().lower()
    user = get_user_by_email(store, email)
    if user is not None and config.resend_api_key():
        token = new_token()
        store.execute(
            "DELETE FROM password_resets WHERE user_id = %(id)s",
            {"id": user["id"]})
        store.execute(
            "INSERT INTO password_resets (token, user_id, expires_at) "
            "VALUES (%(token)s, %(id)s, %(exp)s)",
            {"token": token, "id": user["id"],
             "exp": store.dt(now_utc() + RESET_TTL)})
        link = f"{config.app_base_url()}/login.html?reset={token}"
        text = (f"You asked to reset your DSE AI Stock Bot password.\n\n"
                f"Open this link to set a new password:\n{link}\n\n"
                f"The link expires in 1 hour. If you did not ask for "
                f"this, ignore this email.")
        html = (f"<p>You asked to reset your DSE AI Stock Bot password.</p>"
                f'<p><a href="{link}">Set a new password</a></p>'
                f"<p>The link expires in 1 hour. If you did not ask for "
                f"this, ignore this email.</p>")
        send_email(email, "Reset your DSE AI Stock Bot password", text, html)
    return {"message": RESET_SENT_MESSAGE}


@router.post("/reset")
def reset(body: ResetIn, store: Store = Depends(get_store)):
    if len(body.new_password) < 8:
        raise HTTPException(status_code=400,
                            detail="Password must be at least 8 characters.")
    row = store.fetchone(
        "SELECT * FROM password_resets WHERE token = %(token)s",
        {"token": body.token})
    if row is None:
        raise HTTPException(status_code=400, detail=RESET_INVALID_ERROR)
    expires = parse_dt(row.get("expires_at"))
    if expires is None or expires <= now_utc():
        store.execute(
            "DELETE FROM password_resets WHERE token = %(token)s",
            {"token": body.token})
        raise HTTPException(status_code=400, detail=RESET_INVALID_ERROR)
    store.execute(
        "UPDATE users SET password_hash = %(hash)s WHERE id = %(id)s",
        {"hash": hash_password(body.new_password), "id": row["user_id"]})
    store.execute(
        "DELETE FROM password_resets WHERE token = %(token)s",
        {"token": body.token})
    store.execute(
        "DELETE FROM sessions WHERE user_id = %(id)s",
        {"id": row["user_id"]})
    return {"ok": True, "message": "Password updated. Sign in again."}
