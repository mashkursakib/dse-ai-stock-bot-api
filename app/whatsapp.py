"""WhatsApp sender via the Meta WhatsApp Cloud API.

Sends a pre-approved template message. All sender configuration
comes from env vars only: WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID,
WHATSAPP_TEMPLATE_NAME, and the WHATSAPP_ENABLED flag.

IMPORTANT: do NOT register the user's personal number 01603336601
on the Meta WhatsApp Cloud API. Registering a number on the Cloud
API removes it from the regular WhatsApp app, so the user would
lose personal WhatsApp on that number. Enabling WhatsApp here
needs his OTP and a Meta Business setup with a number he is
willing to move off the regular app. Until then WHATSAPP_ENABLED
stays false and digests record a pending WhatsApp row instead.
No phone number is hardcoded anywhere in this module.
"""

from __future__ import annotations

import logging

import requests

from . import config

log = logging.getLogger(__name__)

GRAPH_VERSION = "v21.0"


def whatsapp_configured() -> bool:
    return bool(config.whatsapp_enabled()
                and config.whatsapp_token()
                and config.whatsapp_phone_number_id()
                and config.whatsapp_template_name())


def send_template(to_number: str, body_text: str) -> tuple[bool, str]:
    """Send a template message. Returns (sent, detail).

    body_text is passed as the template's first body parameter; the
    template itself must be created and approved in Meta Business
    Manager with one {{1}} text parameter.
    """
    if not whatsapp_configured():
        return False, "WhatsApp not configured"
    phone_number_id = config.whatsapp_phone_number_id()
    url = (f"https://graph.facebook.com/{GRAPH_VERSION}/"
           f"{phone_number_id}/messages")
    payload = {
        "messaging_product": "whatsapp",
        "to": to_number,
        "type": "template",
        "template": {
            "name": config.whatsapp_template_name(),
            "language": {"code": "en_US"},
            "components": [{
                "type": "body",
                "parameters": [{"type": "text", "text": body_text}],
            }],
        },
    }
    try:
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {config.whatsapp_token()}",
                     "Content-Type": "application/json"},
            json=payload, timeout=30)
    except requests.RequestException as exc:
        log.warning("WhatsApp send failed: %s", exc)
        return False, f"WhatsApp send failed: {exc}"
    if resp.status_code in (200, 201):
        return True, "sent"
    log.warning("WhatsApp HTTP %s: %s", resp.status_code, resp.text[:200])
    return False, f"WhatsApp send failed: HTTP {resp.status_code}"
