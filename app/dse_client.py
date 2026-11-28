"""DSE day-end archive client, vendored from dse-feed (minimal copy).

Public, login-free JSON endpoints. Browser headers are REQUIRED:
the official DSE API answers HTTP 403 to a default python-requests
User-Agent. Every request carries Chrome User-Agent +
Accept: application/json + Referer https://new.dsebd.org/, with a
1s delay between requests and exponential backoff on transient
failures. HTTP 403 raises FetchBlocked immediately.
"""

from __future__ import annotations

import logging
import time
from datetime import date, timedelta

import requests

log = logging.getLogger(__name__)

DSE_DAY_END_URL = "https://dse.com.bd/api/live/data-archive/day-end"
DSE_INSTRUMENTS_URL = "https://dse.com.bd/api/live/data-archive/instruments"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
ACCEPT = "application/json, text/plain, */*"
REFERER = "https://new.dsebd.org/"

REQUEST_DELAY_SECONDS = 1.0
REQUEST_TIMEOUT_SECONDS = 30.0
MAX_RETRIES = 3
BACKOFF_BASE_SECONDS = 2.0
CHUNK_DAYS = 180
PAGE_SIZE = 500
MAX_PAGES = 20


class FetchError(Exception):
    pass


class FetchBlocked(FetchError):
    """The source refused the request (HTTP 403). Stop and do not retry."""


class PoliteSession:
    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": ACCEPT,
            "Referer": REFERER,
            "Accept-Language": "en-US,en;q=0.9",
        })
        self._last_request_at = 0.0

    def _wait_for_delay(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < REQUEST_DELAY_SECONDS:
            time.sleep(REQUEST_DELAY_SECONDS - elapsed)

    def get_json(self, url: str, params: dict | None = None) -> dict:
        last_exc: Exception | None = None
        for attempt in range(1, MAX_RETRIES + 1):
            self._wait_for_delay()
            try:
                resp = self.session.get(url, params=params,
                                        timeout=REQUEST_TIMEOUT_SECONDS)
                self._last_request_at = time.monotonic()
            except requests.RequestException as exc:
                last_exc = exc
            else:
                if resp.status_code == 403:
                    raise FetchBlocked(
                        f"HTTP 403 (blocked) for {url}")
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_exc = FetchError(
                        f"HTTP {resp.status_code} for {url}")
                    time.sleep(BACKOFF_BASE_SECONDS * (2 ** (attempt - 1)))
                    continue
                if resp.status_code >= 400:
                    raise FetchError(f"HTTP {resp.status_code} for {url}")
                try:
                    data = resp.json()
                except ValueError as exc:
                    raise FetchError(
                        f"Invalid JSON from {url}: {exc}") from exc
                if not isinstance(data, dict):
                    raise FetchError(
                        f"Unexpected JSON shape from {url}")
                return data
            if attempt < MAX_RETRIES:
                time.sleep(BACKOFF_BASE_SECONDS * (2 ** (attempt - 1)))
        raise FetchError(f"Failed after {MAX_RETRIES} attempts: {url}: "
                         f"{last_exc}")

    def close(self) -> None:
        self.session.close()


def _to_float(value):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value):
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def parse_dse_row(row: dict) -> dict | None:
    symbol = str(row.get("tradingCode") or "").strip().upper()
    day = str(row.get("date") or "").strip()
    if not symbol or not day:
        return None
    try:
        date.fromisoformat(day)
    except ValueError:
        return None
    close = _to_float(row.get("closep"))
    if close is None:
        return None
    return {
        "symbol": symbol, "date": day,
        "open": _to_float(row.get("openp")),
        "high": _to_float(row.get("high")),
        "low": _to_float(row.get("low")),
        "close": close, "ltp": _to_float(row.get("ltp")),
        "ycp": _to_float(row.get("ycp")),
        "volume": _to_int(row.get("volume")),
        "trades": _to_int(row.get("trade")),
        "value": _to_float(row.get("value")),
        "source": "dse",
    }


def parse_dse_response(payload: dict) -> list[dict]:
    bars: dict[str, dict] = {}
    for row in payload.get("rows") or []:
        bar = parse_dse_row(row)
        if bar is not None:
            bars.setdefault(bar["date"], bar)
    return [bars[d] for d in sorted(bars)]


def date_range_chunks(start: date, end: date,
                      chunk_days: int = CHUNK_DAYS) -> list[tuple[date, date]]:
    if chunk_days < 1:
        raise ValueError("chunk_days must be >= 1")
    if end < start:
        raise ValueError("end date is before start date")
    chunks = []
    cursor = start
    step = timedelta(days=chunk_days)
    while cursor <= end:
        chunk_end = min(cursor + step - timedelta(days=1), end)
        chunks.append((cursor, chunk_end))
        cursor = chunk_end + timedelta(days=1)
    return chunks


def fetch_history(session: PoliteSession, symbol: str,
                  start: date, end: date) -> list[dict]:
    """Fetch a symbol's full history for [start, end], oldest-first."""
    symbol = symbol.upper()
    bars: dict[str, dict] = {}
    for chunk_start, chunk_end in date_range_chunks(start, end):
        page = 1
        while page <= MAX_PAGES:
            payload = session.get_json(
                DSE_DAY_END_URL,
                params={"from": chunk_start.isoformat(),
                        "to": chunk_end.isoformat(),
                        "page": page, "inst": symbol})
            if "rows" not in payload:
                raise FetchError("DSE day-end response has no 'rows' key")
            rows = payload.get("rows") or []
            total = payload.get("total") or 0
            for bar in parse_dse_response(payload):
                bars.setdefault(bar["date"], bar)
            if not rows or page * PAGE_SIZE >= total:
                break
            page += 1
    return [bars[d] for d in sorted(bars)]


def fetch_instruments(session: PoliteSession) -> list[str]:
    payload = session.get_json(DSE_INSTRUMENTS_URL)
    instruments = payload.get("instruments")
    if not isinstance(instruments, list):
        raise FetchError("DSE instruments response has no 'instruments' list")
    return sorted({str(c).strip().upper() for c in instruments if c})
