"""Conservative next-bar simulator for the M1/M5 scalping candidate."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

from strategy.scalping import BUY, SELL, generate


def _ts(row: Dict[str, Any]) -> datetime:
    value = row["timestamp"]
    if hasattr(value, "to_pydatetime"):
        value = value.to_pydatetime()
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def simulate(entry_candles: Iterable[Dict[str, Any]], m15_candles: Iterable[Dict[str, Any]],
             h1_candles: Iterable[Dict[str, Any]], *, timeframe: int,
             spread_price: float, commission_price_per_unit: float,
             slippage_price: float, starting_equity: float = 500.0,
             risk_pct: float = 0.25, max_trades_per_day: int = 5,
             max_consecutive_losses: int = 3, daily_loss_pct: float = 1.0,
             weekly_loss_pct: float = 3.0, max_drawdown_pct: float = 8.0) -> Dict[str, Any]:
    """Use close-of-bar signals and next-bar-open fills; resolve SL before TP."""
    bars, ctx15, ctx60 = list(entry_candles), list(m15_candles), list(h1_candles)
    if timeframe not in (1, 5) or min(spread_price, commission_price_per_unit, slippage_price) < 0:
        raise ValueError("Invalid timeframe or execution costs")
    equity = float(starting_equity)
    high_water = equity
    trades: List[Dict[str, Any]] = []
    skipped: Dict[str, int] = {}
    day_key = week_key = None
    day_start = week_start = equity
    day_trades = losses_in_row = 0
    i = 0
    while i < len(bars) - 1:
        ts = _ts(bars[i])
        day = ts.date()
        week = (ts.isocalendar().year, ts.isocalendar().week)
        if day != day_key:
            day_key, day_start, day_trades = day, equity, 0
        if week != week_key:
            week_key, week_start = week, equity
        if (day_trades >= max_trades_per_day or losses_in_row >= max_consecutive_losses or
            day_start - equity >= day_start * daily_loss_pct / 100 or
            week_start - equity >= week_start * weekly_loss_pct / 100 or
            high_water - equity >= high_water * max_drawdown_pct / 100):
            i += 1
            continue

        decision = generate(bars[:i + 1], ctx15, ctx60, timeframe=timeframe,
                            spread_price=spread_price,
                            commission_price_per_unit=commission_price_per_unit,
                            now=ts + timedelta(minutes=timeframe))
        if decision["direction"] not in (BUY, SELL):
            for code in decision["reason_codes"]:
                skipped[code] = skipped.get(code, 0) + 1
            i += 1
            continue

        side = 1 if decision["direction"] == BUY else -1
        entry_bar = bars[i + 1]
        raw_entry = float(entry_bar["open"])
        entry_fill = raw_entry + side * (spread_price / 2 + slippage_price)
        sl, tp = float(decision["stop_loss"]), float(decision["take_profit"])
        if (side == 1 and (raw_entry <= sl or raw_entry >= tp)) or (side == -1 and (raw_entry >= sl or raw_entry <= tp)):
            skipped["GAP_PAST_LEVEL"] = skipped.get("GAP_PAST_LEVEL", 0) + 1
            i += 1
            continue

        exit_price = None
        exit_reason = None
        exit_index = i + 1
        for j in range(i + 1, len(bars)):
            b = bars[j]
            o, h, l, c = (float(b[k]) for k in ("open", "high", "low", "close"))
            if side == 1:
                if o <= sl or l <= sl:
                    exit_price, exit_reason = min(o, sl) - spread_price / 2 - slippage_price, "SL"
                elif o >= tp or h >= tp:
                    exit_price, exit_reason = max(o, tp) - spread_price / 2, "TP"
            else:
                if o >= sl or h >= sl:
                    exit_price, exit_reason = max(o, sl) + spread_price / 2 + slippage_price, "SL"
                elif o <= tp or l <= tp:
                    exit_price, exit_reason = min(o, tp) + spread_price / 2, "TP"
            exit_index = j
            if exit_price is not None:
                break
        if exit_price is None:
            b = bars[-1]
            exit_price = float(b["close"]) - side * spread_price / 2
            exit_reason, exit_index = "END_OF_DATA", len(bars) - 1
        pnl_per_unit = side * (exit_price - entry_fill) - commission_price_per_unit
        risk_per_unit = abs(entry_fill - sl) + spread_price / 2 + slippage_price + commission_price_per_unit
        r = pnl_per_unit / risk_per_unit if risk_per_unit > 0 else 0.0
        trade_risk = equity * risk_pct / 100
        pnl = trade_risk * r
        equity += pnl
        high_water = max(high_water, equity)
        day_trades += 1
        losses_in_row = losses_in_row + 1 if pnl < 0 else 0
        trades.append({"direction": decision["direction"], "signal_time": ts.isoformat(),
                       "entry_time": _ts(entry_bar).isoformat(),
                       "exit_time": _ts(bars[exit_index]).isoformat(),
                       "entry": round(entry_fill, 5), "stop_loss": sl, "take_profit": tp,
                       "exit_price": round(exit_price, 5), "exit_reason": exit_reason,
                       "risk_r": round(r, 5), "pnl": round(pnl, 2),
                       "equity": round(equity, 2), "bars_held": exit_index - i})
        i = exit_index + 1

    wins = sum(t["pnl"] > 0 for t in trades)
    gross_win = sum(t["pnl"] for t in trades if t["pnl"] > 0)
    gross_loss = abs(sum(t["pnl"] for t in trades if t["pnl"] < 0))
    peak = starting_equity
    max_dd = 0.0
    for trade in trades:
        peak = max(peak, trade["equity"])
        max_dd = max(max_dd, (peak - trade["equity"]) / peak * 100)
    return {"engine": "scalping_v1", "timeframe": timeframe, "starting_equity": starting_equity,
            "ending_equity": round(equity, 2), "trade_count": len(trades),
            "win_rate_pct": round(wins / len(trades) * 100, 2) if trades else None,
            "profit_factor": round(gross_win / gross_loss, 3) if gross_loss else None,
            "max_drawdown_pct": round(max_dd, 3), "risk_pct_per_trade": risk_pct,
            "costs": {"spread_price": spread_price, "commission_price_per_unit": commission_price_per_unit,
                      "slippage_price": slippage_price},
            "skipped": skipped, "trades": trades,
            "warning": "Scalping candidate is unvalidated; past simulation is not a guarantee."}
