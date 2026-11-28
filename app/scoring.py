"""Scoring engine, a faithful Python port of the LIVE SITE's scorer.

Reference: ``analyze()`` in ~/workspace/dse-site-deploy/template.html
(the simplified scorer from the 2026-11-14 v5 rebuild, still live at
https://trading.masconsultancy.org). This is NOT the Telegram bot's
scoring.py: that older port uses SMA50/SMA200 trend, a 20-day momentum
term, MACD /15 and fundamentals /20 with EPS growth. The live site
uses SMA20/SMA50 trend, RSI bands only, MACD /20, 5-day vs 20-day
volume, and P/E + dividend yield only (no EPS). The digest must agree
with the site, so the site is the reference. Verified: this port
reproduces the site's published scores exactly (GP 64 Buy,
AAMRANET 67 Buy, BSRMLTD 90 Buy on the 26 Nov 2026 closes).

Model (0-100, all components integers, no rounding needed):
  Trend /25:       price > SMA50 +10, SMA20 > SMA50 +10, price > SMA20 +5
  Momentum /25:    RSI 45-65 -> 25; 35-45 or 65-70 -> 18;
                   30-35 or 70-75 -> 10; above 75 -> 5; otherwise 5
  MACD /20:        MACD above signal +12, below signal +4; histogram rising +8
  Volume /15:      5-day avg volume / 20-day avg volume:
                   >= 1.2 -> 15; >= 1 -> 10; >= 0.8 -> 6; otherwise 3
  Fundamentals /15: P/E missing -> 4; <= 10 -> 9; <= 15 -> 7; <= 20 -> 5;
                   <= 30 -> 3; otherwise 1; plus dividend yield
                   missing -> 3; >= 4% -> 6; >= 2% -> 4; >= 1% -> 2;
                   otherwise 0
Signal: score >= 60 Buy, score >= 40 Hold, otherwise Sell (the site's
"Buy"/"Hold"/"Sell" strings, title case).

Port gotchas kept from the site (do not "fix" these):
- RSI-14 is a SIMPLE mean of gains/losses over the last 14 one-day
  changes, not Wilder smoothing. RSI is 100 when there are no losses
  and 0 when there are no gains in the window.
- EMAs seed with the first value and run over the full series from
  index 0 (no SMA seed). MACD = EMA12 - EMA26; signal = EMA9 of the
  MACD line (also seeded with the first MACD value).
- Only closes and volumes feed the score. Open/high/low are ignored.
- Momentum below 45 and above 75 both score 5; the site has no
  separate oversold/overbought penalty beyond that.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .fundamentals import Fundamentals

# --- thresholds (live site) ---
BUY_SCORE = 60
SELL_SCORE = 39  # score <= 39 is Sell, i.e. below 40


def js_round(x: float) -> int:
    """JavaScript Math.round: round-half-up (towards +infinity on .5)."""
    return math.floor(x + 0.5)


def _clamp(lo: float, hi: float, x: float) -> float:
    return max(lo, min(hi, x))


def sma(values: list[float], period: int, end: int) -> float | None:
    """Simple moving average of values[end-period+1 .. end]."""
    if end < period - 1:
        return None
    return sum(values[end - period + 1:end + 1]) / period


def ema_series(values: list[float], period: int) -> list[float]:
    """EMA seeded with the first value, run over the full series."""
    if not values:
        return []
    k = 2.0 / (period + 1)
    out = [0.0] * len(values)
    out[0] = values[0]
    for i in range(1, len(values)):
        out[i] = values[i] * k + out[i - 1] * (1.0 - k)
    return out


def rsi_at(closes: list[float], end: int, period: int = 14) -> float:
    """RSI: simple mean of gains/losses over the last `period` changes."""
    if end < period:
        return 50.0
    gains = 0.0
    losses = 0.0
    for i in range(end - period + 1, end + 1):
        diff = closes[i] - closes[i - 1]
        if diff > 0:
            gains += diff
        else:
            losses -= diff
    if losses == 0:
        return 100.0
    if gains == 0:
        return 0.0
    rs = (gains / period) / (losses / period)
    return 100.0 - 100.0 / (1.0 + rs)


def macd_at(closes: list[float], end: int,
            indicators: dict | None = None) -> tuple[float, float, float]:
    """Return (macd, signal, hist) at index `end`."""
    if indicators is not None:
        macd = indicators["macd"][end]
        signal = indicators["signal"][end]
        return macd, signal, macd - signal
    ema12 = ema_series(closes[:end + 1], 12)
    ema26 = ema_series(closes[:end + 1], 26)
    macd_line = [a - b for a, b in zip(ema12, ema26)]
    signal_line = ema_series(macd_line, 9)
    macd = macd_line[end]
    signal = signal_line[end]
    return macd, signal, macd - signal


def compute_indicators(closes: list[float]) -> dict:
    """Full-series EMA12/EMA26/MACD/signal arrays."""
    ema12 = ema_series(closes, 12)
    ema26 = ema_series(closes, 26)
    macd = [a - b for a, b in zip(ema12, ema26)]
    signal = ema_series(macd, 9)
    return {"ema12": ema12, "ema26": ema26, "macd": macd,
            "signal": signal}


def vol_avg(vols: list[float], end: int, period: int = 20) -> float:
    """Mean of the last `period` volumes (window clamped to index 0)."""
    start = max(0, end - period + 1)
    window = vols[start:end + 1]
    return sum(window) / len(window)


def annual_vol(closes: list[float], end: int) -> float | None:
    """Annualised volatility: population stdev of 30 log returns *
    sqrt(252) * 100. Informational only, NOT part of the score."""
    if end < 30:
        return None
    rets = []
    for i in range(end - 29, end + 1):
        if closes[i] <= 0 or closes[i - 1] <= 0:
            return None
        rets.append(math.log(closes[i] / closes[i - 1]))
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return math.sqrt(var) * math.sqrt(252) * 100.0


# --- components (live site analyze()) ---------------------------------


def trend_score(price: float, sma20: float | None,
                sma50: float | None) -> int:
    """Trend /25: price vs SMA50, SMA20 vs SMA50, price vs SMA20."""
    total = 0
    if sma50 is not None and price > sma50:
        total += 10
    if sma20 is not None and sma50 is not None and sma20 > sma50:
        total += 10
    if sma20 is not None and price > sma20:
        total += 5
    return total


def momentum_score(rsi: float) -> int:
    """Momentum /25 from the RSI band only (site has no mom20 term)."""
    if 45 <= rsi <= 65:
        return 25
    if (35 <= rsi < 45) or (65 < rsi <= 70):
        return 18
    if (30 <= rsi < 35) or (70 < rsi <= 75):
        return 10
    return 5


def macd_score(macd: float, signal: float, hist: float,
               hist_prev: float) -> int:
    """MACD /20: above the signal line +12, below it +4;
    histogram rising +8."""
    total = 12 if macd > signal else 4
    if hist > hist_prev:
        total += 8
    return total


def volume_score(vratio: float) -> int:
    """Volume /15 from 5-day avg volume vs 20-day avg volume."""
    if vratio >= 1.2:
        return 15
    if vratio >= 1.0:
        return 10
    if vratio >= 0.8:
        return 6
    return 3


def fundamentals_score(pe: float | None,
                       div_yield: float | None) -> tuple[int, dict]:
    """Fundamentals /15: P/E tiers + dividend yield tiers.

    Missing P/E scores 4 and missing dividend yield scores 3
    (neutral), exactly as the site does.
    """
    if pe is None:
        pe_score = 4
    elif pe <= 10:
        pe_score = 9
    elif pe <= 15:
        pe_score = 7
    elif pe <= 20:
        pe_score = 5
    elif pe <= 30:
        pe_score = 3
    else:
        pe_score = 1
    if div_yield is None:
        div_score = 3
    elif div_yield >= 4:
        div_score = 6
    elif div_yield >= 2:
        div_score = 4
    elif div_yield >= 1:
        div_score = 2
    else:
        div_score = 0
    parts = {"pe": pe_score, "div": div_score}
    return pe_score + div_score, parts


def signal_for_score(total: int) -> str:
    """Site signal strings, title case to match the live site."""
    if total >= BUY_SCORE:
        return "Buy"
    if total <= SELL_SCORE:
        return "Sell"
    return "Hold"


# --- full scoring -----------------------------------------------------


@dataclass
class ScoreResult:
    symbol: str
    date: str  # last bar date, YYYY-MM-DD
    close: float
    prev_close: float | None
    change_pct: float | None  # day change vs previous bar
    bars: int  # number of bars scored on
    score: int  # 0-100, always, even without fundamentals
    signal: str  # "Buy", "Hold" or "Sell", as on the live site
    fundamentals_available: bool
    components: dict = field(default_factory=dict)  # ints per component
    fund_parts: dict = field(default_factory=dict)  # raw pe/div scores
    rsi: float = 0.0
    mom20: float = 0.0  # informational only, not scored
    macd: float = 0.0
    macd_signal: float = 0.0
    macd_hist: float = 0.0
    vratio: float = 0.0
    sma20: float | None = None
    sma50: float | None = None
    sma200: float | None = None  # informational only, not scored
    confidence: int | None = None  # informational only, not scored
    annual_volatility: float | None = None  # informational, not scored
    fundamentals_source: str = ""
    fund_values: dict = field(default_factory=dict)

    @property
    def score_max(self) -> int:
        return 100


def score_at(closes: list[float], vols: list[float], end: int,
             fund: Fundamentals | None,
             indicators: dict | None = None,
             fund_source: str = "") -> ScoreResult:
    """Score the bar at index `end` (0-based) of the closes/vols series.

    This is a direct port of the live site's analyze(): trend from
    SMA20/SMA50, RSI bands, MACD level and direction, 5-day vs
    20-day volume, P/E and dividend yield. Symbols without
    fundamentals score neutrally on that component (4 + 3 = 7), as
    the site does; there is no technical-only scale.
    """
    if end < 0 or end >= len(closes) or len(vols) != len(closes):
        raise ValueError("end out of range or closes/vols length mismatch")
    price = closes[end]
    prev_close = closes[end - 1] if end >= 1 else None
    change_pct = ((price / prev_close - 1.0) * 100.0
                  if prev_close else None)

    s20 = sma(closes, 20, end)
    s50 = sma(closes, 50, end)
    s200 = sma(closes, 200, end)
    trend = trend_score(price, s20, s50)

    rsi = rsi_at(closes, end)
    if end >= 20 and closes[end - 20] > 0:
        mom20 = (price / closes[end - 20] - 1.0) * 100.0
    else:
        mom20 = 0.0
    momentum = momentum_score(rsi)

    if indicators is None:
        indicators = compute_indicators(closes[:end + 1])
    macd = indicators["macd"][end]
    signal = indicators["signal"][end]
    hist = macd - signal
    hist_prev = (indicators["macd"][end - 1]
                 - indicators["signal"][end - 1]) if end >= 1 else hist
    macd_c = macd_score(macd, signal, hist, hist_prev)

    vavg5 = vol_avg(vols, end, 5)
    vavg20 = vol_avg(vols, end, 20)
    vratio = vavg5 / vavg20 if vavg20 else 0.0
    volume = volume_score(vratio)

    pe = fund.pe if fund is not None else None
    div_yield = fund.div if fund is not None else None
    fund_raw, fund_parts = fundamentals_score(pe, div_yield)
    fund_values = {}
    if fund is not None:
        fund_values = {"pe": fund.pe, "eps": fund.eps, "div": fund.div}

    components = {
        "trend": trend,
        "momentum": momentum,
        "macd": macd_c,
        "volume": volume,
        "fundamentals": fund_raw,
    }
    total = sum(components.values())
    sig = signal_for_score(total)
    confidence = js_round(min(94.0, 52.0 + abs(total - 52) * 1.15))

    return ScoreResult(
        symbol="", date="", close=price, prev_close=prev_close,
        change_pct=change_pct, bars=end + 1, score=total, signal=sig,
        fundamentals_available=fund is not None,
        components=components, fund_parts=fund_parts, rsi=rsi,
        mom20=mom20, macd=macd, macd_signal=signal, macd_hist=hist,
        vratio=vratio, sma20=s20, sma50=s50, sma200=s200,
        confidence=confidence,
        annual_volatility=annual_vol(closes, end),
        fundamentals_source=fund_source, fund_values=fund_values)


def score_latest(symbol: str, dates: list[str], closes: list[float],
                 vols: list[float],
                 fund: Fundamentals | None,
                 fund_source: str = "") -> ScoreResult | None:
    """Score the most recent bar. None when there are no bars."""
    if not closes:
        return None
    result = score_at(closes, vols, len(closes) - 1, fund,
                      fund_source=fund_source)
    result.symbol = symbol
    result.date = dates[-1] if dates else ""
    return result
