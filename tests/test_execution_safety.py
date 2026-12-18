"""Deterministic execution safeguards and terminal integration contracts."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from execution.risk import RiskPolicy, RiskState, evaluate_order  # noqa: E402
from execution.mt5 import MT5Unavailable, broker_snapshot  # noqa: E402
from execution.trailing import acknowledge_stop, propose_stop  # noqa: E402


SPEC = {"trade_tick_size": 0.01, "trade_tick_value_loss": 0.001,
        "volume_min": 0.01, "volume_step": 0.01, "volume_max": 100.0,
        "point": 0.01}
STATE = RiskState(equity=500, day_start_equity=500, week_start_equity=500,
                  high_water_equity=500)


def test_sizing_uses_dynamic_specs_and_caps_risk():
    decision = evaluate_order(side="BUY", entry=2000, stop_loss=1990, state=STATE,
                              symbol_spec=SPEC, spread_points=10,
                              commission_per_lot_round_turn=2)
    assert decision.approved
    assert decision.risk_amount <= 1.25
    assert decision.volume == pytest.approx(0.41)


def test_larger_demo_account_does_not_exceed_500_starting_cap():
    state = RiskState(equity=5000, day_start_equity=5000, week_start_equity=5000,
                      high_water_equity=5000)
    decision = evaluate_order(side="BUY", entry=2000, stop_loss=1990, state=state,
        symbol_spec=SPEC, spread_points=10, commission_per_lot_round_turn=2)
    assert decision.approved and decision.risk_amount <= 1.25


def test_minimum_lot_that_exceeds_budget_is_rejected():
    spec = {**SPEC, "volume_min": 0.5, "volume_step": 0.5}
    d = evaluate_order(side="BUY", entry=2000, stop_loss=1990, state=STATE,
                       symbol_spec=spec, spread_points=10,
                       commission_per_lot_round_turn=2)
    assert not d.approved
    assert "MIN_VOLUME_EXCEEDS_RISK_BUDGET" in d.reasons


@pytest.mark.parametrize("state,reason", [
    (RiskState(490, 500, 500, 500), "DAILY_LOSS_LIMIT"),
    (RiskState(480, 500, 500, 500), "WEEKLY_LOSS_LIMIT"),
    (RiskState(450, 500, 500, 500), "EQUITY_DRAWDOWN_LIMIT"),
    (RiskState(500, 500, 500, 500, consecutive_losses=3), "CONSECUTIVE_LOSS_LIMIT"),
    (RiskState(500, 500, 500, 500, emergency_stop=True), "EMERGENCY_STOP_ACTIVE"),
    (RiskState(500, 500, 500, 500, feed_healthy=False), "BROKER_OR_BACKEND_DISCONNECTED"),
])
def test_session_limits_fail_closed(state, reason):
    d = evaluate_order(side="BUY", entry=2000, stop_loss=1990, state=state,
                       symbol_spec=SPEC, spread_points=1,
                       commission_per_lot_round_turn=0)
    assert not d.approved and reason in d.reasons


def test_unknown_costs_or_spec_reject():
    d = evaluate_order(side="BUY", entry=2000, stop_loss=1990, state=STATE,
                       symbol_spec=SPEC, spread_points=1,
                       commission_per_lot_round_turn=None)
    assert not d.approved and "COMMISSION_UNKNOWN" in d.reasons
    d = evaluate_order(side="BUY", entry=2000, stop_loss=1990, state=STATE,
                       symbol_spec=None, spread_points=1,
                       commission_per_lot_round_turn=0)
    assert not d.approved and "BROKER_SYMBOL_SPEC_MISSING" in d.reasons


def test_non_usd_account_rejected():
    state = RiskState(500, 500, 500, 500, account_currency="EUR")
    d = evaluate_order(side="BUY", entry=2000, stop_loss=1990, state=state,
                       symbol_spec=SPEC, spread_points=1,
                       commission_per_lot_round_turn=0)
    assert not d.approved and "ACCOUNT_CURRENCY_MUST_BE_USD" in d.reasons


class FakeGateway:
    def __init__(self, online=True): self.online = online
    def connected(self): return self.online
    def account_info(self): return {"equity": 500}
    def symbol_info(self, symbol): return SPEC
    def quote(self, symbol): return {"bid": 2000.0, "ask": 2000.1}
    def open_positions(self, symbol=None): return []
    def deal_history(self, since, until, symbol=None): return []


def test_commission_requires_completed_deal_pair():
    from execution.mt5 import estimate_round_turn_commission, confirmed_deal_pnl

    class DealsGateway(FakeGateway):
        def deal_history(self, since, until, symbol=None):
            return [{"position_id": 7, "entry": 0, "volume": 0.1, "commission": -0.25},
                    {"position_id": 7, "entry": 1, "volume": 0.1, "commission": -0.25}]

    assert estimate_round_turn_commission(DealsGateway(), "XAUUSD") == 5.0
    assert estimate_round_turn_commission(FakeGateway(), "XAUUSD") is None
    assert confirmed_deal_pnl(FakeGateway(), 7, None, None) is None
    class ClosedGateway(DealsGateway):
        def deal_history(self, since, until, symbol=None):
            return [{"position_id": 7, "entry": 0, "volume": 0.1, "profit": 2, "commission": -0.25},
                    {"position_id": 7, "entry": 1, "volume": 0.1, "profit": 3, "commission": -0.25, "swap": -0.1, "fee": -0.2}]
    pnl = confirmed_deal_pnl(ClosedGateway(), 7, None, None)
    assert pnl["net_pnl"] == 4.2 and pnl["confirmed_closed"] is True


class FakeTerminal:
    def initialize(self, **kwargs): return True
    def terminal_info(self): return {"connected": True}
    def account_info(self): return {"equity": 500}
    def symbol_select(self, symbol, enabled): return True
    def symbol_info(self, symbol):
        return {"name": symbol, "trade_tick_size": 0.01, "trade_tick_value": 0.001,
                "volume_min": 0.01, "volume_step": 0.01, "volume_max": 10,
                "point": 0.01, "digits": 2, "trade_contract_size": 100,
                "trade_stops_level": 0}
    def symbol_info_tick(self, symbol): return {"bid": 2000.0, "ask": 2000.1}
    def positions_get(self, **kwargs): return ()
    def history_deals_get(self, since, until): return ()


def test_terminal_gateway_normalizes_runtime_spec(monkeypatch):
    monkeypatch.setenv("MT5_READONLY_ENABLED", "true")
    from execution.mt5_terminal import MT5TerminalGateway
    gateway = MT5TerminalGateway(FakeTerminal())
    assert gateway.connect()
    snap = broker_snapshot(gateway)
    assert snap["symbol_spec"]["trade_contract_size"] == 100
    assert snap["symbol_spec"]["trade_tick_value_loss"] == 0.001


def test_terminal_gateway_disabled_by_default(monkeypatch):
    monkeypatch.delenv("MT5_READONLY_ENABLED", raising=False)
    from execution.mt5_terminal import MT5TerminalGateway
    gateway = MT5TerminalGateway(FakeTerminal())
    assert not gateway.connect()
    with pytest.raises(MT5Unavailable):
        broker_snapshot(gateway)


def test_live_mode_never_enables_orders(monkeypatch):
    from execution.gate import current_mode
    monkeypatch.setenv("TRADING_MODE", "live")
    assert current_mode() == "signal_only"


def test_risk_percentage_environment_cannot_raise_policy(monkeypatch):
    from strategy.config import RiskConfig
    monkeypatch.setenv("GOLDAI_RISK_PCT", "1.0")
    assert RiskConfig().risk_pct == 0.25


def test_mt5_snapshot_reads_spec_and_quote_and_fails_offline():
    assert broker_snapshot(FakeGateway())["spread_points"] == pytest.approx(10)
    with pytest.raises(MT5Unavailable):
        broker_snapshot(FakeGateway(False))


def test_trailing_is_net_monotonic_and_requires_broker_ack():
    low = propose_stop(side="BUY", entry=2000, mark=2000.70, current_stop=1999,
                       volume=0.01, contract_size=100, estimated_costs=0.3)
    assert not low.active
    update = propose_stop(side="BUY", entry=2000, mark=2001.0, current_stop=2000.5,
                          volume=0.01, contract_size=100, estimated_costs=0.2)
    assert update.active and update.proposed_stop is not None
    assert not acknowledge_stop(update, {"accepted": False})
    assert not acknowledge_stop(update, {"accepted": True, "stop_loss": update.proposed_stop + 0.1})
    assert acknowledge_stop(update, {"accepted": True, "stop_loss": update.proposed_stop})


def test_trade_count_and_position_limits():
    policy = RiskPolicy(max_positions=1, max_trades_per_day=5)
    for state, code in [(RiskState(500, 500, 500, 500, open_positions=1), "MAX_OPEN_POSITIONS"),
                        (RiskState(500, 500, 500, 500, trades_today=5), "MAX_DAILY_TRADES")]:
        d = evaluate_order(side="BUY", entry=2000, stop_loss=1990, state=state,
                           symbol_spec=SPEC, spread_points=1,
                           commission_per_lot_round_turn=0, policy=policy)
        assert not d.approved and code in d.reasons
