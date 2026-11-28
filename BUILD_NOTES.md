# BUILD_NOTES

## How to run locally

```bash
cd ~/workspace/dse-ai-stock-bot-api
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env   # fill in SECRET_KEY, CRON_SECRET, ADMIN_SECRET
DATABASE_URL= SQLITE_PATH=dse_api.db \
  CRON_SECRET=test-cron-secret ADMIN_SECRET=test-admin-secret \
  SECRET_KEY=test-secret \
  .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

With no DATABASE_URL the app uses SQLite (`schema/schema_sqlite.sql`).
With a Postgres DATABASE_URL it uses `schema/schema.sql`. The schema
is created on startup (lifespan). Tests: `.venv/bin/python -m pytest tests/ -q`.

## Environment variables

| Name | Required | Default / note |
| --- | --- | --- |
| DATABASE_URL | no (SQLite fallback) | Empty means local SQLite |
| SQLITE_PATH | no | dse_api.db |
| SECRET_KEY | yes in prod | Generate with `python3 -c "import secrets; print(secrets.token_hex(32))"` |
| RESEND_API_KEY | no | Without it, signup still works; verification email is skipped and the response says email is not configured |
| RESEND_FROM | no | DSE AI Stock Bot <digest@masconsultancy.org> |
| APP_BASE_URL | no | https://trading.masconsultancy.org |
| API_BASE_URL | no | https://dse-ai-stock-bot-api.onrender.com |
| CRON_SECRET | yes | Guards POST /api/digest/run (header X-Cron-Secret) |
| ADMIN_SECRET | yes | Guards /api/admin/* (header X-Admin-Secret) |
| WHATSAPP_ENABLED | no | false |
| WHATSAPP_TOKEN | no | Meta WhatsApp Cloud API token |
| WHATSAPP_PHONE_NUMBER_ID | no | Meta phone number id (sender) |
| WHATSAPP_TEMPLATE_NAME | no | Approved template name, one {{1}} text parameter |
| BKASH_NUMBER | no | Business bKash number; empty until confirmed, then GET /api/config returns it |

## Endpoints (all verified with curl, see below)

- GET /health, GET /api/config, GET /api/symbols
- POST /api/auth/signup, /api/auth/login, /api/auth/verify,
  /api/auth/forgot, /api/auth/reset
- GET /api/me, PATCH /api/me
- GET/POST/PUT/DELETE /api/holdings
- POST /api/digest/run?kind=morning|closing (X-Cron-Secret; also
  accepts {"kind": ...} in the JSON body)
- POST /api/digest/send-now (Bearer, max once per hour per user)
- POST /api/payments/submit, GET /api/payments/mine
- POST /api/admin/activate, POST /api/admin/verify-payment,
  GET /api/admin/payments

## What was verified with curl (2026-11-28, local SQLite server)

Server started on 127.0.0.1:8000 with SQLite, CRON_SECRET and
ADMIN_SECRET set, no Resend key, no WhatsApp config. Every endpoint
was exercised end to end:

- GET /health returned {"status": "ok", "db": "sqlite"}.
- GET /api/config returned {"bkash_number": null} (BKASH_NUMBER unset).
- GET /api/symbols returned 686 codes including GP and RDFOOD.
- POST /api/auth/signup (test@example.com) returned 201, trial
  status, trial_days_left 7, email_sent false with the note that
  email is not configured.
- POST /api/auth/login returned a 30-day Bearer token.
- GET /api/me returned the trial user with 7 days left.
- PATCH /api/me set whatsapp_number and whatsapp_opt_in true.
- POST /api/holdings created GP (100 @ 220.00) and RDFOOD
  (200 @ 25.00); GET /api/holdings returned both with null
  close/score/signal before any digest.
- POST /api/holdings with symbol NOTREAL returned 400.
- POST /api/holdings duplicate GP returned 400.
- POST /api/payments/submit returned 201 pending; GET
  /api/payments/mine listed it.
- GET /api/admin/payments without the secret returned 403; with
  X-Admin-Secret it listed the pending submission.
- POST /api/admin/verify-payment with approve true returned
  verified, and GET /api/me then showed subscription_status active.
- POST /api/digest/run?kind=morning with the cron secret ran
  against the REAL DSE API: 2 symbols scored, GP close 225.90
  score 64 BUY, RDFOOD close 23.00. Email rows logged pending
  ("Email not configured"), WhatsApp rows logged pending
  ("WhatsApp not configured"). A second run did not double-send.
- GET /api/holdings after the digest showed GP close 225.90,
  score 64, signal BUY, gain/loss +590.00 (+2.68%); RDFOOD close
  23.00 with its stored signal.
- POST /api/digest/send-now returned 200 the first time and 429
  on the immediate second call (once-per-hour limit).
- POST /api/auth/forgot returned the generic reply for both a
  known and an unknown email.
- POST /api/digest/run without the cron secret returned 403;
  with kind=evening returned 400.

## Test results

`.venv/bin/python -m pytest tests/ -q`: 37 passed.

- test_auth.py: signup/login/verify/forgot/reset, duplicate email,
  short password, 5-failure lockout, trial expiry logic (a trial
  user past trial_ends_at reads as expired and the stored status
  is updated), PATCH /api/me.
- test_holdings.py: symbols count 686, CRUD, duplicate and
  unknown-symbol rejection, enrichment from stored signals with
  gain/loss math.
- test_scoring.py: threshold constants (BUY 60, SELL 39,
  technical Strong 48 / Weak 31); synthetic rising series scores
  Buy, falling scores Sell, flat scores Hold; technical-only lean.
- test_digest.py: digest text/HTML building (Morning and Closing
  subjects, Buy/Hold/Sell counts, disclaimer line, closing
  fallback line), cron auth, bad kind, dry run with stubbed fetch
  and dedupe, send-now cooldown, and a REAL DSE API test scoring
  GP (close 225.9) and RDFOOD (close 23.0) from live data.
- test_payments.py: /api/config null when unset and value from
  env, submit/mine, admin verify approve activates, reject keeps
  trial, admin activate and 404.

## What is NOT done and why

- No payment gateway integration. Payment is manual bKash by
  decision; pricing is not decided. The bKash business number is
  NOT confirmed (it may be 01603336601, still to confirm), so
  BKASH_NUMBER is empty and /api/config returns null.
- WhatsApp is NOT enabled. WHATSAPP_ENABLED defaults to false and
  no token or phone number id is configured. See the warning
  below; enabling it needs the user's OTP and Meta Business setup.
- No git push and no deploy were done; the parent deploys it.
  render.yaml and the GitHub Actions workflow are included.
- Email sending was verified only as far as the "not configured"
  path locally; Resend delivery itself was not tested because no
  RESEND_API_KEY was available in this build. The signup and
  digest flows degrade cleanly without it.
- Postgres was not tested live (no Postgres available here); the
  dual-dialect SQL follows the TenderBD pattern exactly
  (%(name)s placeholders translated to :name for SQLite), and
  schema.sql mirrors schema_sqlite.sql table for table.
- The DSE day-end archive only serves about 2 years of history;
  the digest fetches 2 years back, which is enough for SMA200.
  The closing digest at 15:30 Dhaka may run before the archive
  publishes today's bars; it then falls back to the latest
  available closes and says so in the digest.

## WARNING: WhatsApp number 01603336601

Do NOT register the number 01603336601 on the Meta WhatsApp
Cloud API. Registering a number on the Cloud API removes it from
the regular WhatsApp app, so the user would lose personal
WhatsApp on that number. It needs his OTP and Meta Business
setup, with a number he is willing to move off the regular app.
The number is not stored anywhere in this repo as a sender; the
sender phone number id comes from WHATSAPP_PHONE_NUMBER_ID only.
This warning is also in README.md and app/whatsapp.py.

## Score check against the live site (resolved 2026-11-28)

The scoring engine was first built as a port of the Telegram bot
scoring.py and scored GP 49 Hold where the site shows 64 Buy.
The coordinator found the Telegram bot engine is a different
model from the live site's scorer, and rewrote `app/scoring.py`
as a direct port of the site's `analyze()` in template.html
(MACD below its signal line scores +4, not 0; trend uses
SMA20/SMA50; fundamentals are P/E + dividend yield only, no EPS).
Verified against the site's own JavaScript run in Node on the
26 Nov 2026 closes: GP 64 Buy, AAMRANET 67 Buy, BSRMLTD 90 Buy,
RDFOOD 78 Buy, all exact matches. The test suite now locks this
in (tests/test_scoring.py and the real-DSE test in
tests/test_digest.py).
