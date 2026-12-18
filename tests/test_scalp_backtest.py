import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import pytest
from strategy.scalp_backtest import simulate


def bars(start, minutes, closes):
    result = []
    for i, close in enumerate(closes):
        result.append({"timestamp": start + timedelta(minutes=i * minutes),
                       "open": close - 0.02, "high": close + 0.08,
                       "low": close - 0.08, "close": close})
    return result


def test_backtest_is_deterministic_and_reports_costs():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    entries = bars(start, 1, [2000 + i * 0.05 for i in range(100)])
    ctx15 = bars(start, 15, [1900 + i * 0.5 for i in range(100)])
    ctx60 = bars(start, 60, [1800 + i for i in range(100)])
    a = simulate(entries, ctx15, ctx60, timeframe=1, spread_price=0.2,
                  commission_price_per_unit=0.01, slippage_price=0.02)
    b = simulate(entries, ctx15, ctx60, timeframe=1, spread_price=0.2,
                  commission_price_per_unit=0.01, slippage_price=0.02)
    assert a == b
    assert a["costs"]["spread_price"] == 0.2
    assert a["ending_equity"] > 0
    assert all(t["exit_reason"] in ("SL", "TP", "END_OF_DATA") for t in a["trades"])


def test_rejects_bad_costs_and_timeframe():
    with pytest.raises(ValueError):
        simulate([], [], [], timeframe=3, spread_price=0.1,
                 commission_price_per_unit=0, slippage_price=0)
