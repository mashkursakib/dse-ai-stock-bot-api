"""Scoring tests: live site thresholds and a port check against the
site's own scorer (template.html analyze()). Signals are the site's
title-case "Buy"/"Hold"/"Sell". Symbols without fundamentals score
neutrally on that component (P/E 4 + div 3 = 7), exactly as the site
does; there is no technical-only scale.

Exact scores below were verified against the site's own JavaScript
run in Node on the same synthetic series: rising 65 Buy, falling 40
Hold, flat 32 Sell. The falling series lands in Hold because the
MACD histogram rises back toward zero as the linear decline
converges, and the flat series lands in Sell because the site's RSI
returns 100 when there are no losses at all (including no movement),
which scores momentum 5.
"""

from app.fundamentals import Fundamentals
from app.scoring import BUY_SCORE, SELL_SCORE, score_latest


def _series(kind: str, n: int = 260):
    """Synthetic closes/vols: rising, falling, or flat."""
    if kind == "rising":
        closes = [100.0 + 0.4 * i for i in range(n)]
    elif kind == "falling":
        closes = [200.0 - 0.4 * i for i in range(n)]
    else:
        closes = [100.0] * n
    vols = [10000.0] * n
    dates = [f"2026-01-{(i % 28) + 1:02d}" for i in range(n)]
    return dates, closes, vols


FUND = Fundamentals(pe=10.0, eps=5.0, div=3.0, cap="", sector="",
                    name="Test")
WEAK_FUND = Fundamentals(pe=40.0, eps=0.0, div=0.0, cap="", sector="",
                         name="Weak")


def test_threshold_constants():
    assert BUY_SCORE == 60
    assert SELL_SCORE == 39


def test_rising_series_scores_buy():
    dates, closes, vols = _series("rising")
    result = score_latest("TEST", dates, closes, vols, FUND)
    assert result is not None
    assert result.score == 65
    assert result.signal == "Buy"


def test_falling_series_scores_hold():
    dates, closes, vols = _series("falling")
    result = score_latest("TEST", dates, closes, vols, FUND)
    assert result is not None
    assert result.score == 40
    assert result.signal == "Hold"


def test_falling_weak_fundamentals_scores_sell():
    dates, closes, vols = _series("falling")
    result = score_latest("TEST", dates, closes, vols, WEAK_FUND)
    assert result is not None
    assert result.score == 28
    assert result.signal == "Sell"


def test_flat_series_scores_sell():
    dates, closes, vols = _series("flat")
    result = score_latest("TEST", dates, closes, vols, FUND)
    assert result is not None
    assert result.score == 32
    assert result.signal == "Sell"


def test_no_fundamentals_scores_neutral():
    """No fundamentals: P/E 4 + div 3 = 7, as on the live site."""
    dates, closes, vols = _series("rising")
    result = score_latest("TEST", dates, closes, vols, None)
    assert result is not None
    assert result.fundamentals_available is False
    assert result.score_max == 100
    assert result.components["fundamentals"] == 7
    assert result.score == 59
    assert result.signal == "Hold"
    dates, closes, vols = _series("falling")
    result = score_latest("TEST", dates, closes, vols, None)
    assert result.score == 34
    assert result.signal == "Sell"


def test_score_latest_empty():
    assert score_latest("TEST", [], [], [], FUND) is None
