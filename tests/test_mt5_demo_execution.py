"""G13 demo-only adapter and risk-gated broker execution contracts."""
import os
import sys
from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_DONE_PARTIAL = 10010
    TRADE_ACTION_DEAL = 1
    TRADE_ACTION_SLTP = 6
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    ORDER_TIME_GTC = 0
    ORDER_FILLING_IOC = 1
    ORDER_FILLING_FOK = 0
    SYMBOL_FILLING_IOC = 2
    SYMBOL_FILLING_FOK = 1
    POSITION_TYPE_BUY = 0

    def __init__(self, trade_mode=0, retcode=10009):
        self.retcode = retcode
        self.account = {"login": 123, "server": "Exness-MT5Trial", "company": "Exness Ltd",
                        "currency": "USD", "balance": 500.0, "equity": 500.0,
                        "trade_mode": trade_mode, "margin": 10, "margin_free": 490}
        self.positions = []
        self.sent = []

    def initialize(self, **kwargs): self.kwargs = kwargs; return True
    def terminal_info(self): return {"connected": True}
    def account_info(self): return self.account
    def shutdown(self): pass
    def last_error(self): return (0, "ok")
    def symbol_select(self, symbol, enabled): return True
    def symbol_info(self, symbol):
        return {"name": symbol, "trade_tick_size": .01, "trade_tick_value_loss": .01,
                "volume_min": .01, "volume_step": .01, "volume_max": 10,
                "point": .01, "digits": 2, "trade_contract_size": 100,
                "trade_stops_level": 10, "trade_freeze_level": 5, "filling_mode": 2}
    def symbol_info_tick(self, symbol): return {"bid": 2000, "ask": 2000.1, "time": 1890000000}
    def positions_get(self, **kwargs):
        rows = self.positions
        if kwargs.get("ticket") is not None:
            rows = [p for p in rows if p["ticket"] == kwargs["ticket"]]
        if kwargs.get("symbol"):
            rows = [p for p in rows if p["symbol"] == kwargs["symbol"]]
        return tuple(rows)
    def history_deals_get(self, since, until): return ()
    def history_orders_get(self, since, until): return ()
    def order_send(self, request):
        self.sent.append(request)
        if self.retcode not in (self.TRADE_RETCODE_DONE, self.TRADE_RETCODE_DONE_PARTIAL):
            return {"retcode": self.retcode, "comment": "rejected"}
        if request["action"] == self.TRADE_ACTION_SLTP:
            p = next(p for p in self.positions if p["ticket"] == request["position"])
            p["sl"], p["tp"] = request["sl"], request["tp"]
            return {"retcode": self.retcode, "comment": "done"}
        ticket = len(self.positions) + 55
        if "position" in request:  # close
            self.positions = [p for p in self.positions if p["ticket"] != request["position"]]
        else:
            self.positions.append({"ticket": ticket, "symbol": request["symbol"], "type": request["type"],
                "volume": request["volume"] / 2 if self.retcode == self.TRADE_RETCODE_DONE_PARTIAL else request["volume"],
                "price_open": request["price"], "sl": request["sl"], "tp": request["tp"],
                "comment": request["comment"], "swap": 0.0})
        return {"retcode": self.retcode, "order": ticket, "deal": ticket + 100,
                "volume": request["volume"] / 2 if self.retcode == self.TRADE_RETCODE_DONE_PARTIAL else request["volume"],
                "price": request["price"], "comment": "done"}


def _env(monkeypatch, tmp_path=None, armed=False):
    monkeypatch.setenv("MT5_DEMO_EXECUTION_ENABLED", "true")
    monkeypatch.setenv("MT5_SERVER", "Exness-MT5Trial")
    monkeypatch.setenv("MT5_LOGIN", "123")
    monkeypatch.setenv("MT5_PASSWORD", "test-only")
    monkeypatch.setenv("MT5_TERMINAL_PATH", "/mock/terminal64.exe")
    monkeypatch.setenv("TRADING_MODE", "demo_broker")
    monkeypatch.setenv("MT5_DEMO_VALIDATION_SESSION", "true")
    if armed:
        from execution.demo_arming import account_fingerprint, risk_fingerprint
        path = tmp_path / "validation.json"
        path.write_text(__import__("json").dumps({"validation_status": "passed", "live_execution": False,
            "server": "Exness-MT5Trial", "account_fingerprint": account_fingerprint("123", "Exness-MT5Trial"),
            "risk_fingerprint": risk_fingerprint(), "validated_at": datetime.now().astimezone().isoformat()}))
        monkeypatch.setenv("MT5_DEMO_VALIDATION_FILE", str(path))
        monkeypatch.setenv("MT5_DEMO_AUTO_ARMED", "true")


def test_demo_scheduler_mode_requires_validation_record_and_explicit_arm(monkeypatch):
    from execution.gate import current_mode, DEMO_BROKER, SIGNAL_ONLY
    monkeypatch.setenv("TRADING_MODE", "demo_broker")
    monkeypatch.setenv("MT5_DEMO_EXECUTION_ENABLED", "true")
    monkeypatch.setenv("MT5_DEMO_AUTO_ARMED", "true")
    monkeypatch.setenv("MT5_LOGIN", "123")
    monkeypatch.setenv("MT5_SERVER", "Exness-MT5Trial")
    monkeypatch.delenv("MT5_DEMO_VALIDATION_FILE", raising=False)
    assert current_mode() == SIGNAL_ONLY
    monkeypatch.setenv("MT5_DEMO_AUTO_ARMED", "false")
    assert current_mode() == SIGNAL_ONLY


def test_demo_arming_binds_validation_to_account_and_risk(tmp_path, monkeypatch):
    from execution.gate import current_mode, DEMO_BROKER, SIGNAL_ONLY
    _env(monkeypatch, tmp_path, armed=True)
    assert current_mode() == DEMO_BROKER
    path = tmp_path / "validation.json"
    record = __import__("json").loads(path.read_text())
    record["risk_fingerprint"] = "old-policy"
    path.write_text(__import__("json").dumps(record))
    assert current_mode() == SIGNAL_ONLY


def test_demo_gateway_requires_separately_armed_demo_account(monkeypatch):
    from execution.mt5_demo_terminal import MT5DemoExecutionAdapter
    terminal = FakeMT5()
    gw = MT5DemoExecutionAdapter(terminal)
    assert not gw.connect()
    _env(monkeypatch)
    assert gw.connect() and gw.connected()
    assert gw.account_info()["server"] == "Exness-MT5Trial"
    live = MT5DemoExecutionAdapter(FakeMT5(trade_mode=1))
    assert not live.connect() and not live.connected()
    gw._initialized = False
    assert gw.reconnect(attempts=1) and gw.connected()


def test_gateway_market_order_stop_modify_close_and_broker_ack(monkeypatch):
    from execution.mt5_demo_terminal import MT5DemoExecutionAdapter
    _env(monkeypatch)
    terminal = FakeMT5()
    gw = MT5DemoExecutionAdapter(terminal)
    assert gw.connect()
    result = gw.place_order({"symbol": "XAUUSD", "side": "BUY", "volume": .1,
                             "stop_loss": 1990, "take_profit": 2020}, "G14-VALIDATION-sig1")
    assert result["accepted"] and result["protection_confirmed"] and result["position"] == 55
    modified = gw.modify_stop("55", 1999.5)
    assert modified == {"accepted": True, "stop_loss": 1999.5, "reason": None}
    assert gw.close_position("55")["accepted"] and not gw.open_positions("XAUUSD")
    blocked = gw.place_order({"symbol": "XAUUSD", "side": "BUY", "volume": .1,
                              "stop_loss": 1999.95, "take_profit": 2000.2}, "G14-VALIDATION-bad-stops")
    assert not blocked["accepted"] and blocked["reason"] == "BROKER_MIN_STOP_DISTANCE"


@pytest.mark.parametrize("code,status", [(10010, "PARTIAL"), (10030, "REJECTED")])
def test_partial_and_rejected_broker_responses_are_not_full_fills(monkeypatch, code, status):
    from execution.mt5_demo_terminal import MT5DemoExecutionAdapter
    _env(monkeypatch)
    gw = MT5DemoExecutionAdapter(FakeMT5(retcode=code))
    assert gw.connect()
    result = gw.place_order({"symbol": "XAUUSD", "side": "BUY", "volume": .1,
                             "stop_loss": 1990, "take_profit": 2020}, "G14-VALIDATION-sig2")
    assert result["status"] == status
    assert result["accepted"] is (status == "PARTIAL")


def _db(tmp_path):
    from database import Base
    import models  # register models
    engine = create_engine(f"sqlite:///{tmp_path / 'demo.db'}")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


class DemoGateway:
    def __init__(self, live=False):
        self._mt5 = type("MT", (), {"ACCOUNT_TRADE_MODE_DEMO": 0})()
        self.live = live
        self.placed = []
    def connected(self): return True
    def account_info(self): return {"trade_mode": 1 if self.live else 0, "server": "Exness-MT5Trial",
        "company": "Exness", "equity": 500, "currency": "USD"}
    def open_positions(self, symbol=None): return []
    def deal_history(self, since, until, symbol=None): return []
    def place_order(self, order, client_id):
        self.placed.append((order, client_id))
        return {"accepted": True, "status": "FILLED", "position": 7,
                "protection_confirmed": True, "order": 8, "deal": 9}


def test_demo_risk_gate_idempotency_emergency_and_live_isolation(tmp_path, monkeypatch):
    from execution import demo, gate
    from models.system import SystemState
    _env(monkeypatch, tmp_path, armed=True)
    db = _db(tmp_path)
    monkeypatch.setattr(demo, "broker_snapshot", lambda _: {"symbol": "XAUUSD",
        "symbol_spec": {"trade_tick_size": .01, "trade_tick_value_loss": .01, "volume_min": .01,
            "volume_step": .01, "volume_max": 10, "point": .01, "trade_contract_size": 100,
            "trade_stops_level": 5}, "quote": {"bid": 2000, "ask": 2000.1, "time": __import__("time").time()},
        "spread_points": 10, "commission_per_lot_round_turn": 0.0})
    gw = DemoGateway()
    signal = {"direction": "BUY", "stop_loss": 1990, "take_profit": 2020}
    r = demo.submit_signal(db, gw, signal=signal, signal_key="bar-key", now=datetime(2026, 12, 18, 10))
    assert r["status"] == "filled" and r["broker_acknowledged"] and len(gw.placed) == 1
    assert demo.submit_signal(db, gw, signal=signal, signal_key="bar-key")["status"] == "duplicate"
    assert len(gw.placed) == 1
    db.add(SystemState(key="execution.emergency_stop", value="true")); db.commit()
    assert demo.submit_signal(db, gw, signal=signal, signal_key="other")["reason"] == "EMERGENCY_STOP_ACTIVE"
    monkeypatch.setenv("TRADING_MODE", "live")
    assert gate.current_mode() == gate.SIGNAL_ONLY
    assert demo.submit_signal(db, gw, signal=signal, signal_key="live-key")["status"] == "blocked"
    assert len(gw.placed) == 1
    db.close()


def test_demo_execution_refuses_live_account(tmp_path, monkeypatch):
    from execution import demo
    _env(monkeypatch, tmp_path, armed=True)
    db = _db(tmp_path)
    assert demo.submit_signal(db, DemoGateway(live=True), signal={"direction": "BUY", "stop_loss": 1990,
        "take_profit": 2020}, signal_key="live-account")["reason"] == "EXNESS_DEMO_ACCOUNT_REQUIRED"
    db.close()


def test_restart_reconciles_existing_position_and_never_resends(tmp_path):
    from execution.demo import recover_submissions
    from models.execution import ExecutionOrder
    db = _db(tmp_path)
    key = "XAUUSD|M1|2026-12-18T10:00|BUY|scalp-v1"
    row = ExecutionOrder(client_id=key, signal_key=key, symbol="XAUUSD", direction="BUY",
        volume=.1, status="SUBMITTING", stop_loss=1990, take_profit=2020)
    db.add(row); db.commit()
    class RecoverGateway(DemoGateway):
        def open_positions(self, symbol=None):
            return [{"symbol": "XAUUSD", "ticket": 88, "comment": "G13-" + key[:24],
                     "volume": .1, "sl": 1990, "tp": 2020}]
    gw = RecoverGateway()
    assert recover_submissions(db, gw) == {"status": "ok", "recovered": 1, "uncertain": 0}
    assert row.status == "FILLED" and row.position_ticket == "88" and not gw.placed
    db.close()


def test_closed_pnl_requires_matching_exit_deal(tmp_path):
    from execution.demo import sync_execution_history
    from models.execution import ExecutionOrder
    db = _db(tmp_path)
    row = ExecutionOrder(client_id="id", signal_key="key", symbol="XAUUSD", direction="BUY",
        volume=.1, status="FILLED", position_ticket="77", stop_loss=1990, take_profit=2020)
    db.add(row); db.commit()
    class ClosedGateway(DemoGateway):
        def deal_history(self, since, until, symbol=None):
            return [{"position_id": 77, "entry": 0, "profit": 0.0, "commission": -0.2, "time": 1},
                    {"position_id": 77, "entry": 1, "profit": 1.0, "commission": -0.2, "time": 2}]
    result = sync_execution_history(db, ClosedGateway())
    assert result["closed"] == 1 and row.status == "CLOSED" and row.realized_pnl == pytest.approx(.6)
    db.close()


def test_automatic_cycle_routes_to_demo_adapter_not_paper(tmp_path, monkeypatch):
    from paper.scalping import run_cycle
    from models.execution import ExecutionOrder
    from models.paper import PaperTrade
    _env(monkeypatch, tmp_path, armed=True)
    db = _db(tmp_path)
    quote = {"bid": 2000.0, "ask": 2000.1, "time": __import__("time").time()}
    snapshot = {"symbol": "XAUUSD", "account": {"trade_mode": 0, "server": "Exness-MT5Trial",
        "company": "Exness", "currency": "USD", "balance": 500, "equity": 500,
        "margin": 1, "margin_free": 499}, "symbol_spec": {"trade_tick_size": .01,
        "trade_tick_value_loss": .01, "volume_min": .01, "volume_step": .01,
        "volume_max": 10, "point": .01, "trade_contract_size": 100, "trade_stops_level": 5},
        "quote": quote, "spread_points": 10, "commission_per_lot_round_turn": 0.0}
    monkeypatch.setattr("execution.mt5.broker_snapshot", lambda _: snapshot)
    monkeypatch.setattr("execution.demo.broker_snapshot", lambda _: snapshot)
    def candidate(*a, **k):
        if k["timeframe"] == 5: return {"direction": "NO TRADE"}
        return {"direction": "BUY", "bar_time": "2026-12-18T10:00:00", "entry": 2000.1,
                "stop_loss": 1990, "take_profit": 2020, "risk_distance": 10.1,
                "reasons": ["integration"]}
    monkeypatch.setattr("strategy.scalping.generate", candidate)
    class Gateway(DemoGateway):
        def connect(self): return True
        def quote(self, symbol): return quote
        def symbol_info(self, symbol): return snapshot["symbol_spec"]
    gw = Gateway()
    now = datetime.now().astimezone()
    result = run_cycle(db, now=now, gateway=gw)
    assert result["mode"] == "demo_broker" and result["demo_account"]["verified_demo"]
    assert result["last_execution"]["status"] == "filled"
    assert db.query(ExecutionOrder).count() == 1 and db.query(PaperTrade).count() == 0
    db.close()


def test_demo_trailing_only_claims_broker_ack(monkeypatch):
    from execution.demo import manage_positions
    class Gateway(DemoGateway):
        _mt5 = type("MT", (), {"ACCOUNT_TRADE_MODE_DEMO": 0, "POSITION_TYPE_BUY": 0})()
        def open_positions(self, symbol=None):
            return [{"symbol": "XAUUSD", "ticket": 7, "type": 0, "volume": .1,
                     "price_open": 2000, "sl": 1990, "swap": 0,
                     "magic": 813047, "comment": "G13-test"}]
        def modify_stop(self, ticket, stop): return {"accepted": False, "reason": "BROKER_REJECTED_SL_CHANGE"}
    monkeypatch.setattr("execution.demo.broker_snapshot", lambda _: {"symbol": "XAUUSD",
        "symbol_spec": {"trade_contract_size": 100}, "quote": {"bid": 2001, "ask": 2001.1},
        "commission_per_lot_round_turn": 0})
    r = manage_positions(None, Gateway())
    assert r["managed"][0]["active"] and not r["managed"][0]["protected"]
