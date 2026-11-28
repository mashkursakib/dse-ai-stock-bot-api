"""Email sender via Resend (https://resend.com).

Returns (sent: bool, detail: str). When RESEND_API_KEY is not set,
sending is skipped and the caller records a pending digest_log row
instead of failing. No secrets are logged.
"""

from __future__ import annotations

import logging

import requests

from . import config

log = logging.getLogger(__name__)

RESEND_URL = "https://api.resend.com/emails"


def send_email(to: str, subject: str, text: str, html: str) -> tuple[bool, str]:
    api_key = config.resend_api_key()
    if not api_key:
        return False, "Email not configured (RESEND_API_KEY is not set)"
    try:
        resp = requests.post(
            RESEND_URL,
            headers={"Authorization": f"Bearer {api_key}",
                     "Content-Type": "application/json"},
            json={"from": config.resend_from(), "to": [to],
                  "subject": subject, "text": text, "html": html},
            timeout=30)
    except requests.RequestException as exc:
        log.warning("Resend request failed: %s", exc)
        return False, f"Email send failed: {exc}"
    if resp.status_code in (200, 201):
        return True, "sent"
    log.warning("Resend HTTP %s: %s", resp.status_code, resp.text[:200])
    return False, f"Email send failed: HTTP {resp.status_code}"
