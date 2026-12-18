"""Fail-closed deterministic risk checks for XAUUSD execution.

Broker sizing inputs are supplied by the connected terminal at runtime. This
module intentionally has no broker defaults and never places an order.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import floor, isfinite
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class RiskPolicy:
    risk_per_trade_pct: float = 0.25
    daily_loss_pct: float = 1.0
    weekly_loss_pct: float = 3.0
    max_positions: int = 1
    max_trades_per_day: int = 5
    max_consecutive_losses: int = 3
    max_equity_drawdown_pct: float = 8.0
    starting_equity: float = 500.0
    max_spread_points: Optional[float] = None


@dataclass(frozen=True)
class RiskState:
    equity: float
    day_start_equity: float
    week_start_equity: float
    high_water_equity: float
    open_positions: int = 0
    trades_today: int = 0
    consecutive_losses: int = 0
    feed_healthy: bool = True
    emergency_stop: bool = False
    account_currency: str = "USD"


@dataclass(frozen=True)
class RiskDecision:
    approved: bool
    volume: Optional[float]
    risk_amount: float
    estimated_stop_loss: Optional[float]
    reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {"approved": self.approved, "volume": self.volume,
                "risk_amount": round(self.risk_amount, 2),
                "estimated_stop_loss": (round(self.estimated_stop_loss, 2)
                                         if self.estimated_stop_loss is not None else None),
                "reasons": list(self.reasons)}


def _number(spec: Dict[str, Any], key: str) -> Optional[float]:
    try:
        value = float(spec[key])
        return value if isfinite(value) else None
    except (KeyError, TypeError, ValueError):
        return None


def evaluate_order(*, side: str, entry: float, stop_loss: float,
                   state: RiskState, symbol_spec: Optional[Dict[str, Any]],
                   spread_points: Optional[float],
                   commission_per_lot_round_turn: Optional[float],
                   policy: RiskPolicy = RiskPolicy()) -> RiskDecision:
    """Size a market order from live MT5 contract/tick/volume parameters.

    Unknown commission, stale connection, missing tick values, or a minimum
    volume above budget rejects the order. Costs are included in the stop-loss
    budget; volume is rounded down to the broker's volume step.
    """
    reasons: List[str] = []
    direction = side.upper()
    if direction not in ("BUY", "SELL"):
        reasons.append("INVALID_SIDE")
    if not state.feed_healthy:
        reasons.append("BROKER_OR_BACKEND_DISCONNECTED")
    if state.account_currency.upper() != "USD":
        reasons.append("ACCOUNT_CURRENCY_MUST_BE_USD")
    if state.emergency_stop:
        reasons.append("EMERGENCY_STOP_ACTIVE")
    if not all(isfinite(x) and x > 0 for x in (entry, stop_loss, state.equity,
                                               state.day_start_equity, state.week_start_equity,
                                               state.high_water_equity)):
        reasons.append("INVALID_PRICE_OR_EQUITY")
    if direction == "BUY" and stop_loss >= entry:
        reasons.append("STOP_MUST_BE_BELOW_ENTRY")
    if direction == "SELL" and stop_loss <= entry:
        reasons.append("STOP_MUST_BE_ABOVE_ENTRY")
    if state.open_positions >= policy.max_positions:
        reasons.append("MAX_OPEN_POSITIONS")
    if state.trades_today >= policy.max_trades_per_day:
        reasons.append("MAX_DAILY_TRADES")
    if state.consecutive_losses >= policy.max_consecutive_losses:
        reasons.append("CONSECUTIVE_LOSS_LIMIT")
    if state.day_start_equity - state.equity >= state.day_start_equity * policy.daily_loss_pct / 100:
        reasons.append("DAILY_LOSS_LIMIT")
    if state.week_start_equity - state.equity >= state.week_start_equity * policy.weekly_loss_pct / 100:
        reasons.append("WEEKLY_LOSS_LIMIT")
    if state.high_water_equity - state.equity >= state.high_water_equity * policy.max_equity_drawdown_pct / 100:
        reasons.append("EQUITY_DRAWDOWN_LIMIT")

    if symbol_spec is None:
        reasons.append("BROKER_SYMBOL_SPEC_MISSING")
        return RiskDecision(False, None, 0.0, None, reasons)
    required = ("trade_tick_size", "trade_tick_value_loss", "volume_min", "volume_step", "volume_max", "point")
    vals = {key: _number(symbol_spec, key) for key in required}
    if any(value is None or value <= 0 for value in vals.values()):
        reasons.append("BROKER_SYMBOL_SPEC_INCOMPLETE")
        return RiskDecision(False, None, 0.0, None, reasons)
    if commission_per_lot_round_turn is None or not isfinite(commission_per_lot_round_turn) or commission_per_lot_round_turn < 0:
        reasons.append("COMMISSION_UNKNOWN")
        return RiskDecision(False, None, 0.0, None, reasons)
    if spread_points is None or not isfinite(spread_points) or spread_points < 0:
        reasons.append("LIVE_SPREAD_UNKNOWN")
        return RiskDecision(False, None, 0.0, None, reasons)
    if policy.max_spread_points is not None and spread_points > policy.max_spread_points:
        reasons.append("SPREAD_LIMIT")

    tick_size = vals["trade_tick_size"]
    tick_loss = _number(symbol_spec, "trade_tick_value_loss")
    if tick_loss is None or tick_loss <= 0:
        reasons.append("BROKER_LOSS_TICK_VALUE_MISSING")
        return RiskDecision(False, None, 0.0, None, reasons)
    volume_min, volume_step, volume_max = vals["volume_min"], vals["volume_step"], vals["volume_max"]
    stop_distance = abs(entry - stop_loss)
    if stop_distance <= 0:
        reasons.append("INVALID_STOP_DISTANCE")
        return RiskDecision(False, None, 0.0, None, reasons)
    stop_level = _number(symbol_spec, "trade_stops_level")
    point = vals["point"]
    if stop_level is not None and stop_distance < stop_level * point:
        reasons.append("BROKER_MIN_STOP_DISTANCE")

    # A stop-market fill can cross the stop by approximately one current spread.
    loss_per_lot = ((stop_distance + spread_points * (_number(symbol_spec, "point") or 0.0))
                    / tick_size * tick_loss) + commission_per_lot_round_turn
    # The commissioned demo trial starts at $500. A larger Exness demo balance
    # must not silently increase G12's $1.25 per-trade cap.
    risk_basis = min(state.equity, policy.starting_equity)
    risk_budget = risk_basis * policy.risk_per_trade_pct / 100.0
    raw_volume = risk_budget / loss_per_lot if loss_per_lot > 0 else 0.0
    steps = floor((raw_volume + 1e-12) / volume_step)
    volume = round(steps * volume_step, 8)
    if volume < volume_min:
        reasons.append("MIN_VOLUME_EXCEEDS_RISK_BUDGET")
    volume = min(volume, volume_max)
    estimated = loss_per_lot * volume if volume >= volume_min else None
    if estimated is not None and estimated > risk_budget + 1e-8:
        reasons.append("RISK_BUDGET_EXCEEDED")
    return RiskDecision(not reasons, volume if volume >= volume_min else None,
                        estimated or 0.0, estimated, reasons)
