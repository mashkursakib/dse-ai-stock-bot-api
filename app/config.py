"""Configuration, read from the environment.

Values are read lazily (per call) so tests can override them with
monkeypatch.setenv without reimporting. No secrets live here, only
env var names. See .env.example for the full contract.
"""

from __future__ import annotations

import os

FRONTEND_ORIGIN = "https://trading.masconsultancy.org"
API_BASE_URL_DEFAULT = "https://dse-ai-stock-bot-api.onrender.com"


def database_url() -> str:
    return os.environ.get("DATABASE_URL", "")


def sqlite_path() -> str:
    return os.environ.get("SQLITE_PATH", "dse_api.db")


def secret_key() -> str:
    return os.environ.get("SECRET_KEY", "")


def resend_api_key() -> str:
    return os.environ.get("RESEND_API_KEY", "")


def resend_from() -> str:
    return os.environ.get(
        "RESEND_FROM", "DSE AI Stock Bot <digest@masconsultancy.org>")


def app_base_url() -> str:
    return os.environ.get(
        "APP_BASE_URL", FRONTEND_ORIGIN).rstrip("/")


def api_base_url() -> str:
    return os.environ.get(
        "API_BASE_URL", API_BASE_URL_DEFAULT).rstrip("/")


def cron_secret() -> str:
    return os.environ.get("CRON_SECRET", "")


def admin_secret() -> str:
    return os.environ.get("ADMIN_SECRET", "")


def whatsapp_enabled() -> bool:
    return os.environ.get("WHATSAPP_ENABLED", "false").lower() == "true"


def whatsapp_token() -> str:
    return os.environ.get("WHATSAPP_TOKEN", "")


def whatsapp_phone_number_id() -> str:
    return os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "")


def whatsapp_template_name() -> str:
    return os.environ.get("WHATSAPP_TEMPLATE_NAME", "")


def bkash_number() -> str:
    """Business bKash number for manual payment. Empty until confirmed.

    The number is NOT confirmed yet (it may be 01603336601, still to
    confirm). It is read from the BKASH_NUMBER env var only and is
    never hardcoded anywhere in this repo.
    """
    return os.environ.get("BKASH_NUMBER", "").strip()
