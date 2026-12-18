import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from strategy.scalping import generate, ScalpingConfig  # noqa: E402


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
    now = datetime.now(timezone.utc)
    x = generate(candles(closes, now - timedelta(minutes=80)),
                 candles(closes, now - timedelta(minutes=1200), 15),
                 candles(list(reversed(closes)), now - timedelta(hours=80), 60),
                 timeframe=1, spread_price=0.01, commission_price_per_unit=0,
                 now=now)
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


def test_rejects_stale_closed_bar():
    closes = [100 + i * 0.05 for i in range(80)]
    now = datetime.now(timezone.utc)
    x = generate(candles(closes, now - timedelta(hours=4, minutes=80)),
                 candles(closes, now - timedelta(hours=4, minutes=1200), 15),
                 candles(closes, now - timedelta(days=4, minutes=80), 60),
                 timeframe=1, spread_price=0.01, commission_price_per_unit=0,
                 now=now)
    assert "STALE_CANDLES" in x["reason_codes"]


def test_insufficient_context_is_no_trade():
    closes = [100 + i * 0.1 for i in range(80)]
    t = datetime.now(timezone.utc) - timedelta(hours=100)
    x = generate(candles(closes, t), candles(closes[-20:], t, 15), candles(closes[-20:], t, 60),
                 timeframe=5, spread_price=0.01, commission_price_per_unit=0,
                 now=datetime.now(timezone.utc))
    assert x["direction"] == "NO TRADE"
    assert "INSUFFICIENT_TREND_HISTORY" in x["reason_codes"]


def test_aligned_closed_breakout_produces_candidate_only():
    now = datetime.now(timezone.utc)
    def rising(n, minutes, step, breakout=False):
        start = now - timedelta(minutes=(n - 1) * minutes + minutes, seconds=10)
        rows = []
        for i in range(n):
            close = 2000 + i * step + ((i % 4) - 1.5) * 0.08
            rows.append({"timestamp": start + timedelta(minutes=i * minutes),
                         "open": close - 0.03, "high": close + 0.04,
                         "low": close - 0.08, "close": close})
        if breakout:
            high = max(row["high"] for row in rows[-9:-1])
            close = high + 0.05
            rows[-1].update(open=close - 0.03, high=close + 0.04,
                            low=close - 0.27, close=close)
        return rows
    result = generate(rising(100, 1, 0.05, True), rising(100, 15, 0.3), rising(100, 60, 0.5),
                      timeframe=1, spread_price=0.01, commission_price_per_unit=0.01,
                      now=now, cfg=ScalpingConfig(stop_lookback=2))
    assert result["direction"] == "BUY"
    assert result["reason_codes"] == ["SCALP_TRIGGER_CONFIRMED"]
    assert result.get("execution_enabled", False) is False
