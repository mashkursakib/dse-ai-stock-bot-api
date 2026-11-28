# DSE AI Stock Bot API

Backend API for the DSE AI Stock Bot subscription product. The
frontend is the static site at https://trading.masconsultancy.org.
This API adds accounts, holdings, two daily digests (morning and
closing, email and WhatsApp), and manual bKash payment.

Live API base URL (when deployed):
https://dse-ai-stock-bot-api.onrender.com

## What it does

- Auth: signup with a 7-day trial, login with 30-day Bearer
  sessions, email verification, password reset, sign-in rate
  limiting (5 failures per email per 15 minutes, then lockout).
- Holdings: CRUD over the 686 DSE trading codes, enriched with the
  latest stored signal, score, close and gain/loss.
- Digests: two a day, Sunday to Thursday. Morning around 09:30
  Dhaka, before the 10:00 DSE open, based on the latest available
  closes. Closing around 15:30 Dhaka, after the 15:00 close,
  based on that day's closes, falling back to the latest available
  closes (and saying so) when today's bars are not published yet.
  Both go to email and WhatsApp. A retried run never double-sends
  either digest.
- Payments: manual bKash for v1. The user pays by bKash and
  submits the transaction id; an admin verifies it and the
  subscription becomes active. There is no payment gateway
  integration in this build.
- Scoring: 0-100, a direct port of the live site's scorer
  (trend from SMA20/SMA50, RSI bands, MACD level and direction,
  5-day vs 20-day volume, P/E and dividend yield). Score 60 or
  above is Buy, 39 or below is Sell, otherwise Hold. Symbols with
  no fundamentals score neutrally on that component (4 + 3 = 7),
  exactly as the site does.

## Scoring (read this first)

The scoring engine in `app/scoring.py` is a direct port of the
live site's `analyze()` in `~/workspace/dse-site-deploy/template.html`,
not of the Telegram bot's scoring.py. The Telegram bot port uses a
different model (SMA50/SMA200 trend, a 20-day momentum term, MACD
/15, fundamentals /20 with EPS growth), which scored GP 49 Hold
where the site scores GP 64 Buy for the same closes. The digest
must agree with the site, so the site is the reference. Verified
against the site's own JavaScript on the 26 Nov 2026 closes:
GP 64 Buy, AAMRANET 67 Buy, BSRMLTD 90 Buy, RDFOOD 78 Buy, all
exact matches. See `app/scoring.py` for the full note.

Fundamentals: `app/data/fundamentals.json` (222 symbols) was built
from the live DSE Intelligence table in
`~/workspace/dse-telegram-bot/data/dse.db` (pe, div_yield, sector)
plus the 17 indicative rows in `bot/fundamentals.py` for eps (EPS
growth %, kept for reference; the site scorer does not use EPS).
Where eps is unknown it is 0. Symbols with no bundled row score
neutrally on fundamentals (P/E 4 + div 3 = 7), as the site does.
The live table's rows missing a P/E or a dividend yield were
skipped when building the file (192 of 408 rows).

## Endpoints

| Method | Path | Auth | Notes |
| --- | --- | --- | --- |
| GET | /health | no | Render health check (GET and HEAD) |
| GET | /api/config | no | {bkash_number} (null until BKASH_NUMBER is set) |
| GET | /api/symbols | no | 686 trading codes |
| POST | /api/auth/signup | no | {email, password, whatsapp_number?}, 7-day trial |
| POST | /api/auth/login | no | 30-day Bearer token |
| POST | /api/auth/verify | no | {token} |
| POST | /api/auth/forgot | no | Always the same generic reply |
| POST | /api/auth/reset | no | {token, new_password} |
| GET | /api/me | Bearer | Current user, subscription, trial days left |
| PATCH | /api/me | Bearer | {whatsapp_number, whatsapp_opt_in} |
| GET | /api/holdings | Bearer | Enriched with latest signal and gain/loss |
| POST | /api/holdings | Bearer | {symbol, quantity, buy_price} |
| PUT | /api/holdings/{id} | Bearer | {quantity?, buy_price?} |
| DELETE | /api/holdings/{id} | Bearer | |
| POST | /api/digest/run?kind=morning\|closing | X-Cron-Secret | Also accepts {"kind": ...} in the JSON body |
| POST | /api/digest/send-now | Bearer | One digest now, max once per hour per user; optional {"kind": "morning"\|"closing"} |
| POST | /api/payments/submit | Bearer | {trx_id, amount?, bkash_number?} |
| GET | /api/payments/mine | Bearer | Your submissions with status |
| POST | /api/admin/activate | X-Admin-Secret | {email} |
| POST | /api/admin/verify-payment | X-Admin-Secret | {submission_id, approve} |
| GET | /api/admin/payments | X-Admin-Secret | List submissions, ?status=pending |

## WhatsApp: read this before enabling

Do NOT register the number 01603336601 on the Meta WhatsApp
Cloud API. Registering a number on the Cloud API removes it from
the regular WhatsApp app, so the user would lose personal
WhatsApp on that number. Enabling WhatsApp here needs his OTP
and a Meta Business setup with a number he is willing to move off
the regular app. Until then WHATSAPP_ENABLED stays false and
digests record a pending WhatsApp row instead of sending. The
number 01603336601 is never used as a sender value in this repo;

## Payments: manual bKash, no gateway

Pricing and the payment gateway are NOT decided. There is no
bKash API integration in this build. The business bKash number is
NOT confirmed yet (it may be 01603336601, still to confirm), so
BKASH_NUMBER is empty by default and GET /api/config returns
{"bkash_number": null} until it is set. Never hardcode a bKash
number in code or copy.

## Environment variables

See `.env.example`. The exact contract: DATABASE_URL, SECRET_KEY,
RESEND_API_KEY, RESEND_FROM, APP_BASE_URL, API_BASE_URL,
CRON_SECRET, ADMIN_SECRET, WHATSAPP_ENABLED, WHATSAPP_TOKEN,
WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_TEMPLATE_NAME, BKASH_NUMBER.
Local dev also reads SQLITE_PATH (default dse_api.db).

## Run locally

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env   # fill in CRON_SECRET, ADMIN_SECRET, SECRET_KEY
DATABASE_URL= SQLITE_PATH=dse_api.db .venv/bin/uvicorn app.main:app --port 8000
```

With no DATABASE_URL the app uses SQLite. With a Postgres
DATABASE_URL it uses `schema/schema.sql` instead of
`schema/schema_sqlite.sql`. Tests: `.venv/bin/python -m pytest tests/ -q`.

## Deploy

Render free web service from `render.yaml` (region Singapore).
Set the secrets in the Render dashboard; the digest GitHub
Actions workflow (`.github/workflows/digest.yml`) needs the repo
secret CRON_SECRET and the repo variable API_URL. The workflow
runs at 03:30 UTC (09:30 Dhaka, morning) and 09:30 UTC (15:30
Dhaka, closing), Sunday to Thursday, plus manual dispatch.

## Score check against the live site (resolved)

The scorer was first built as a port of the Telegram bot engine
and scored GP 49 Hold where the site shows 64 Buy. The engine
was rewritten as a direct port of the live site's `analyze()`
(MACD below its signal line scores +4, not 0; trend uses
SMA20/SMA50; fundamentals are P/E + dividend yield only). Verified
2026-11-28 against the site's own JavaScript on the 26 Nov 2026
closes: GP 64 Buy, AAMRANET 67 Buy, BSRMLTD 90 Buy, RDFOOD 78 Buy,
all exact matches, and the synthetic-series tests match the site
too (rising 65 Buy, falling 40 Hold, flat 32 Sell).
