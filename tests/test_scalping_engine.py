import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from strategy.scalping import generate  # noqa: E402


def candles(closes, start=None, minutes=1, final_breakout=False):
    start = start or datetime(2026, 12, 18, tzinfo=timezone.utc)
    rows = []
    for i, close in enumerate(closes):
        op = close - 0.1
        hi, lo = close + 0.2, close - 0.3
        rows.append({"timestamp": start + timedelta(minutes=minutes * i), "open": op,
                     "high": hi, "low": lo, "close": close})
    if final_breakout:
        previous_high = max(r["high"] for r in rows[-9:-1])
        close = previous_high + 0.25
        rows[-1].update(open=close - 0.1, high=close + 0.2, low=close - 0.2, close=close)
    return rows


def test_rejects_missing_cost_or_unsupported_tf():
    x = generate([], [], [], timeframe=1, spread_price=None,
                 commission_price_per_unit=0, now=datetime.now(timezone.utc))
    assert x["reason_codes"] == ["LIVE_SPREAD_UNKNOWN"]
    x = generate([], [], [], timeframe=3, spread_price=0.1,
                 commission_price_per_unit=0, now=datetime.now(timezone.utc))
    assert "UNSUPPORTED_SCALP_TIMEFRAME" in x["reason_codes"]


def test_requires_m15_and_h1_agreement():
    closes = [100 + i * 0.1 for i in range(80)]
    t = datetime.now(timezone.utc) - timedelta(hours=100)
    x = generate(candles(closes, t), candles(closes, t, 15), candles(list(reversed(closes)), t, 60),
                 timeframe=1, spread_price=0.01, commission_price_per_unit=0,
                 now=datetime.now(timezone.utc))
    assert "TREND_FILTER_MISMATCH" in x["reason_codes"]


def test_rejects_unclosed_trigger_bar():
    closes = [100 + i * 0.05 for i in range(80)]
    t = datetime.now(timezone.utc) - timedelta(hours=100)
    entry = candles(closes, t)
    entry[-1]["timestamp"] = datetime.now(timezone.utc) - timedelta(seconds=15)
    x = generate(entry, candles(closes, t, 15), candles(closes, t, 60),
                 timeframe=1, spread_price=0.01, commission_price_per_unit=0,
                 now=datetime.now(timezone.utc))
    assert "BAR_NOT_CLOSED" in x["reason_codes"]


def test_insufficient_context_is_no_trade():
    closes = [100 + i * 0.1 for i in range(80)]
    t = datetime.now(timezone.utc) - timedelta(hours=100)
    x = generate(candles(closes, t), candles(closes[-20:], t, 15), candles(closes[-20:], t, 60),
                 timeframe=5, spread_price=0.01, commission_price_per_unit=0,
                 now=datetime.now(timezone.utc))
    assert x["direction"] == "NO TRADE"
    assert "INSUFFICIENT_TREND_HISTORY" in x["reason_codes"]
