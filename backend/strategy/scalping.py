"""M1/M5 closed-bar scalp signal candidate with M15/H1 trend alignment.

This is a deterministic signal generator, not an order executor. It uses only
completed candles; runtime risk checks and broker-derived costs remain separate.
The setup has not yet passed out-of-sample validation and is paper-only.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

import numpy as np

from strategy import indicators as ind

BUY, SELL, NO_TRADE = "BUY", "SELL", "NO TRADE"


@dataclass(frozen=True)
class ScalpingConfig:
    trigger_ema_fast: int = 9
    trigger_ema_slow: int = 21
    trend_ema_fast: int = 20
    trend_ema_slow: int = 50
    rsi_period: int = 14
    atr_period: int = 14
    breakout_lookback: int = 8
    stop_lookback: int = 5
    stop_buffer_atr: float = 0.1
    min_stop_atr: float = 0.7
    max_stop_atr: float = 1.8
    target_rr: float = 1.5
    min_net_rr: float = 1.0
    max_spread_to_risk: float = 0.15


def _frame(candles: Iterable[Any]) -> Dict[str, np.ndarray]:
    rows = list(candles or [])
    keys = ("open", "high", "low", "close")
    out = {key: np.asarray([float(r[key] if isinstance(r, dict) else getattr(r, key)) for r in rows], dtype=float)
           for key in keys}
    out["timestamp"] = np.asarray([r.get("timestamp") if isinstance(r, dict) else getattr(r, "timestamp", None)
                                    for r in rows], dtype=object)
    return out


def _trend(frame: Dict[str, np.ndarray], cfg: ScalpingConfig) -> str:
    c = frame["close"]
    if len(c) < cfg.trend_ema_slow + 5:
        return "INSUFFICIENT_DATA"
    fast = ind.ema(c, cfg.trend_ema_fast)
    slow = ind.ema(c, cfg.trend_ema_slow)
    if not np.isfinite(fast[-1]) or not np.isfinite(slow[-1]):
        return "INSUFFICIENT_DATA"
    if fast[-1] > slow[-1] and c[-1] > fast[-1] and fast[-1] > fast[-4]:
        return "UP"
    if fast[-1] < slow[-1] and c[-1] < fast[-1] and fast[-1] < fast[-4]:
        return "DOWN"
    return "FLAT"


def _closed(frame: Dict[str, np.ndarray], timeframe: int, now: datetime) -> Dict[str, np.ndarray]:
    """Drop a forming last bar; timestamps denote bar-open time."""
    keep = []
    for i, value in enumerate(frame["timestamp"]):
        try:
            ts = value.to_pydatetime() if hasattr(value, "to_pydatetime") else value
            if isinstance(ts, str):
                ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if ts is None:
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if (now - ts).total_seconds() >= timeframe * 60:
                keep.append(i)
        except (TypeError, ValueError):
            continue
    return {key: values[keep] for key, values in frame.items()}


def _last_bar_closed(frame: Dict[str, np.ndarray], timeframe: int, now: datetime) -> bool:
    if not len(frame["timestamp"]):
        return False
    try:
        ts = frame["timestamp"][-1]
        ts = ts.to_pydatetime() if hasattr(ts, "to_pydatetime") else ts
        if isinstance(ts, str):
            ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return (now - ts).total_seconds() >= timeframe * 60
    except (TypeError, ValueError, AttributeError):
        return False


def _last_bar_age(frame: Dict[str, np.ndarray], now: datetime) -> Optional[float]:
    if not len(frame["timestamp"]):
        return None
    try:
        ts = frame["timestamp"][-1]
        ts = ts.to_pydatetime() if hasattr(ts, "to_pydatetime") else ts
        if isinstance(ts, str):
            ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return (now - ts).total_seconds()
    except (TypeError, ValueError, AttributeError):
        return None


def generate(entry_candles: Iterable[Any], m15_candles: Iterable[Any], h1_candles: Iterable[Any], *,
             timeframe: int, spread_price: Optional[float],
             commission_price_per_unit: Optional[float], now: Optional[datetime] = None,
             cfg: ScalpingConfig = ScalpingConfig()) -> Dict[str, Any]:
    """Return a BUY/SELL candidate only when trigger, trends and costs align.

    ``spread_price`` and ``commission_price_per_unit`` are dynamic broker data
    converted to price units per one underlying unit for a round turn. Missing
    costs, missing context, invalid candles and unclosed last bars produce NO
    TRADE. This function never sends orders.
    """
    result: Dict[str, Any] = {"symbol": "XAUUSD", "timeframe": timeframe,
                              "direction": NO_TRADE, "entry": None, "stop_loss": None,
                              "take_profit": None, "reason_codes": [], "reasons": [],
                              "context": {}}
    def block(code: str, message: str) -> Dict[str, Any]:
        result["reason_codes"].append(code)
        result["reasons"].append(message)
        return result

    if timeframe not in (1, 5):
        return block("UNSUPPORTED_SCALP_TIMEFRAME", "Faqat M1 yoki M5 trigger timeframe qo'llanadi")
    if spread_price is None or not np.isfinite(spread_price) or spread_price < 0:
        return block("LIVE_SPREAD_UNKNOWN", "Jonli broker spread'i mavjud emas")
    if commission_price_per_unit is None or not np.isfinite(commission_price_per_unit) or commission_price_per_unit < 0:
        return block("COMMISSION_UNKNOWN", "Broker komissiyasi aniqlanmagan")
    try:
        e, m15, h1 = _frame(entry_candles), _frame(m15_candles), _frame(h1_candles)
    except (KeyError, TypeError, ValueError, AttributeError):
        return block("INVALID_CANDLES", "OHLC candle ma'lumotlari noto'g'ri")
    required = max(cfg.trigger_ema_slow + 5, cfg.atr_period + 5, cfg.breakout_lookback + 2)
    if len(e["close"]) < required:
        return block("INSUFFICIENT_TRIGGER_HISTORY", f"Trigger uchun kamida {required} yopilgan bar kerak")
    if not len(m15["close"]) or not len(h1["close"]):
        return block("MISSING_TREND_FILTER", "M15 va H1 trend ma'lumotlari shart")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    if not _last_bar_closed(e, timeframe, current):
        return block("BAR_NOT_CLOSED", "Oxirgi candle hali yopilmagan yoki vaqti yaroqsiz")
    m15, h1 = _closed(m15, 15, current), _closed(h1, 60, current)
    e = _closed(e, timeframe, current)
    trend15, trend60 = _trend(m15, cfg), _trend(h1, cfg)
    result["context"] = {"M15": trend15, "H1": trend60}
    if "INSUFFICIENT_DATA" in (trend15, trend60):
        return block("INSUFFICIENT_TREND_HISTORY", "M15/H1 trend filtri uchun tarix yetarli emas")
    for frame, tf in ((e, timeframe), (m15, 15), (h1, 60)):
        age = _last_bar_age(frame, current)
        if age is None or age > tf * 60 * 1.5:
            return block("STALE_CANDLES", "M1/M5, M15 yoki H1 ma'lumoti real vaqt uchun eskirgan")
    times = []
    for value in e["timestamp"][-50:]:
        try:
            ts = value.to_pydatetime() if hasattr(value, "to_pydatetime") else value
            if isinstance(ts, str):
                ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            times.append(ts)
        except (TypeError, ValueError):
            return block("INVALID_CANDLE_TIME", "Trigger candle vaqti yaroqsiz")
    if any((b - a).total_seconds() > timeframe * 60 * 1.5 for a, b in zip(times, times[1:])):
        return block("TRIGGER_DATA_GAP", "M1/M5 candle qatorida kutilmagan uzilish bor")
    if trend15 != trend60 or trend15 == "FLAT":
        return block("TREND_FILTER_MISMATCH", "M15 va H1 yo'nalishi bir xil emas yoki trend tekis")

    o, h, l, c = (e[k] for k in ("open", "high", "low", "close"))
    atr_values = ind.atr(h, l, c, cfg.atr_period)
    rsi_values = ind.rsi(c, cfg.rsi_period)
    ema_fast, ema_slow = ind.ema(c, cfg.trigger_ema_fast), ind.ema(c, cfg.trigger_ema_slow)
    atr = float(atr_values[-1]) if np.isfinite(atr_values[-1]) else 0.0
    if atr <= 0 or not np.isfinite(rsi_values[-1]):
        return block("INDICATORS_UNAVAILABLE", "ATR/RSI indikatorlari mavjud emas")

    # Last candle must be closed according to its timestamp and selected TF.
    last_ts = e["timestamp"][-1]
    try:
        ts = last_ts.to_pydatetime() if hasattr(last_ts, "to_pydatetime") else last_ts
        if isinstance(ts, str):
            ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if ts is not None:
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if (current - ts).total_seconds() < timeframe * 60:
                return block("BAR_NOT_CLOSED", "Oxirgi candle hali yopilmagan")
    except (TypeError, ValueError):
        return block("INVALID_CANDLE_TIME", "Oxirgi candle vaqti yaroqsiz")

    direction = None
    prior_high = float(np.max(h[-cfg.breakout_lookback - 1:-1]))
    prior_low = float(np.min(l[-cfg.breakout_lookback - 1:-1]))
    if (trend15 == "UP" and ema_fast[-1] > ema_slow[-1] and c[-1] > prior_high and
            c[-1] > o[-1] and 50 <= rsi_values[-1] <= 70):
        direction = BUY
        sl = float(np.min(l[-cfg.stop_lookback:]) - cfg.stop_buffer_atr * atr)
    elif (trend15 == "DOWN" and ema_fast[-1] < ema_slow[-1] and c[-1] < prior_low and
          c[-1] < o[-1] and 30 <= rsi_values[-1] <= 50):
        direction = SELL
        sl = float(np.max(h[-cfg.stop_lookback:]) + cfg.stop_buffer_atr * atr)
    else:
        return block("NO_TRIGGER", "Trend mos, lekin M1/M5 breakout trigger tasdiqlanmadi")

    entry = float(c[-1])
    distance = abs(entry - sl)
    if distance < cfg.min_stop_atr * atr or distance > cfg.max_stop_atr * atr:
        return block("STOP_DISTANCE_INVALID", "Stop masofasi ATR chegarasidan tashqarida")
    if spread_price > cfg.max_spread_to_risk * distance:
        return block("SPREAD_TO_RISK_TOO_HIGH", "Spread rejalashtirilgan stop riskiga nisbatan katta")
    cost_distance = spread_price + commission_price_per_unit
    gross_reward = distance * cfg.target_rr
    net_rr = (gross_reward - cost_distance) / (distance + cost_distance)
    if net_rr < cfg.min_net_rr:
        return block("NET_RR_TOO_LOW", "Xarajatlardan keyingi R:R minimal chegaradan past")
    result.update({"direction": direction, "entry": entry, "stop_loss": sl,
                   "take_profit": entry + (1 if direction == BUY else -1) * gross_reward,
                   "risk_distance": distance, "atr": atr, "spread_price": spread_price,
                   "commission_price_per_unit": commission_price_per_unit,
                   "bar_time": ts.isoformat(),
                   "risk_reward_net": round(net_rr, 4), "reason_codes": ["SCALP_TRIGGER_CONFIRMED"],
                   "reasons": ["M1/M5 trigger M15 va H1 trendiga mos; avtomatik order emas"]})
    return result
