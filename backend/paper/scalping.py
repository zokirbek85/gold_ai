"""Automated, restart-safe M1/M5 paper signal pipeline."""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta, timezone

from models.candle import Candle
from models.system import SystemState

log = logging.getLogger(__name__)
HEALTH_KEY = "paper.scalping.health"


def _health(db, **updates):
    row = db.query(SystemState).filter(SystemState.key == HEALTH_KEY).with_for_update().first()
    data = {}
    if row and row.value:
        try:
            data = json.loads(row.value)
        except (ValueError, TypeError):
            data = {}
    data.update(updates)
    if row is None:
        db.add(SystemState(key=HEALTH_KEY, value=json.dumps(data)))
    else:
        row.value = json.dumps(data)
    db.commit()
    return data


def status(db):
    row = db.query(SystemState).filter(SystemState.key == HEALTH_KEY).first()
    data = json.loads(row.value) if row and row.value else {}
    from paper.service import account
    from models.paper import PaperTrade
    acc = account(db)
    active = db.query(PaperTrade).filter(PaperTrade.account_id == acc.id, PaperTrade.status == "OPEN").all()
    from models.candle import Candle
    from models.paper import PaperTrade
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    closed = db.query(PaperTrade).filter(PaperTrade.account_id == acc.id, PaperTrade.status == "CLOSED").all()
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week0 = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    daily_loss = sum(min(0.0, t.pnl_usd or 0.0) for t in closed if t.exit_time and t.exit_time >= day0)
    weekly_loss = sum(min(0.0, t.pnl_usd or 0.0) for t in closed if t.exit_time and t.exit_time >= week0)
    floating = 0.0
    for t in active:
        tf = "1" if "|M1|" in t.signal_key else "5"
        bar = db.query(Candle).filter(Candle.symbol == "XAUUSD", Candle.timeframe == tf).order_by(Candle.timestamp.desc()).first()
        if bar and t.fill_price:
            side = 1 if t.direction == "BUY" else -1
            contract = t.contract_size or 100.0
            gross = side * (bar.close - t.fill_price) * contract * t.lots
            costs = (t.spread + 2 * t.slippage) * contract * t.lots + (t.commission_per_lot or 0) * t.lots
            floating += gross - costs
    try:
        from services.scheduler import _scheduler
        job = _scheduler.get_job("scalp_paper") if _scheduler else None
        scheduler_running = bool(_scheduler and _scheduler.running and job)
        next_run = job.next_run_time.isoformat() if job and job.next_run_time else None
    except Exception:
        scheduler_running, next_run = False, None
    data.update({"scheduler_enabled": scheduler_running, "next_run": next_run,
                 "open_positions": len(active),
                 "trailing_active": any(t.trailing_active for t in active),
                 "floating_pnl_usd": round(floating, 2),
                 "realized_pnl_usd": round(acc.balance - acc.start_balance, 2),
                 "daily_risk_used_pct": round(abs(daily_loss) / max(acc.balance, 1) * 100, 3),
                 "weekly_risk_used_pct": round(abs(weekly_loss) / max(acc.balance, 1) * 100, 3),
                 "live_trading": False})
    return data


def _floating(t):
    if not t.fill_price or not t.last_bar:
        return 0.0
    return 0.0  # updated by the candle lifecycle; never fabricate a live quote


def _frames(db, timeframe):
    result = []
    for tf, limit in ((str(timeframe), 500), ("15", 250), ("60", 250)):
        rows = (db.query(Candle).filter(Candle.symbol == "XAUUSD", Candle.timeframe == tf)
                .order_by(Candle.timestamp.desc()).limit(limit).all())
        result.append([{"timestamp": c.timestamp, "open": c.open, "high": c.high,
                        "low": c.low, "close": c.close} for c in reversed(rows)])
    return result


def run_cycle(db, *, now=None, gateway=None):
    """Evaluate newly closed trigger bars and advance persisted positions.

    Broker disconnection fails closed because the generator requires dynamic
    spread and commission. No MT5 order APIs are called in this module.
    """
    now = now or datetime.now(timezone.utc)
    try:
        from execution.gate import DEMO_BROKER, current_mode
        mode = current_mode()
        if gateway is None:
            if mode == DEMO_BROKER:
                from execution.mt5_demo_terminal import MT5DemoExecutionAdapter
                gateway = MT5DemoExecutionAdapter()
            else:
                from execution.mt5_terminal import MT5TerminalGateway
                gateway = MT5TerminalGateway()
        if not gateway.connect():
            return _health(db, status="safe_stop", last_error=getattr(gateway, "last_error", None) or "MT5 market data unavailable",
                           last_run=now.isoformat())
        from execution.mt5 import broker_snapshot
        snap = broker_snapshot(gateway)
        quote = snap["quote"]
        quote_epoch = float(quote.get("time_msc", 0)) / 1000 if quote.get("time_msc") else float(quote.get("time", 0))
        if quote_epoch <= 0 or time.time() - quote_epoch > 30 or quote_epoch - time.time() > 5:
            return _health(db, status="safe_stop", last_error="MT5 quote missing or stale",
                           last_run=now.isoformat())
        quote_time = datetime.fromtimestamp(quote_epoch, timezone.utc).isoformat()
        spread_price = float(quote["ask"]) - float(quote["bid"])
        size = float(snap["symbol_spec"].get("trade_contract_size") or 0)
        commission = snap.get("commission_per_lot_round_turn")
        commission_price = float(commission) / size if commission is not None and size > 0 else None
        from strategy.scalping import generate
        from paper.service import submit_signal, tick
        generated, executed = [], []
        for tf in (1, 5):
            frames = _frames(db, tf)
            sig = generate(*frames, timeframe=tf, spread_price=spread_price,
                           commission_price_per_unit=commission_price, now=now)
            if sig.get("direction") not in ("BUY", "SELL"):
                continue
            # Durable per-bar reservation is provided by paper_trades' unique
            # (account_id, signal_key) constraint in submit_signal().
            bar_time = datetime.fromisoformat(sig["bar_time"])
            bar_close = bar_time + timedelta(minutes=tf)
            key = f"XAUUSD|M{tf}|{sig['bar_time']}|{sig['direction']}|scalp-v1"
            d = {"action": sig["direction"], "bar_close": bar_close.isoformat(),
                 "expires_at": (bar_close + timedelta(minutes=3 * tf)).isoformat(),
                 "entry": sig["entry"], "entry_zone": {"low": sig["entry"] - spread_price,
                 "high": sig["entry"] + spread_price}, "stop_loss": sig["stop_loss"],
                 "take_profit": sig["take_profit"], "risk": sig["risk_distance"],
                 "cost": spread_price + commission_price, "regime": "SCALPING",
                 "reasons": sig["reasons"]}
            payload = {"instrument": "XAUUSD", "primary_tf": f"M{tf}", "decision": d,
                       "strategy_version": "scalp-v1", "config_hash": "scalp-v1",
                       "strategy_health": {"risk_multiplier": 1.0},
                       "paper_execution": {"symbol_spec": snap.get("symbol_spec"),
                           "spread_points": snap.get("spread_points"),
                           "commission_per_lot": commission, "spread_price": spread_price}}
            if mode == DEMO_BROKER:
                from execution.demo import submit_signal as submit_demo
                result = submit_demo(db, gateway,
                    signal={"direction": sig["direction"], "stop_loss": sig["stop_loss"],
                            "take_profit": sig["take_profit"]}, signal_key=key,
                    now=now.replace(tzinfo=None))
            elif mode == "paper":
                result = submit_signal(db, payload, now=now.replace(tzinfo=None))
            else:
                result = {"status": "signal_only", "reason": "EXECUTION_MODE_NOT_ARMED"}
            generated.append({"timeframe": tf, "bar_time": sig["bar_time"], "signal_key": key,
                              "direction": sig["direction"], "risk": sig["risk_distance"]})
            executed.append(result)
        advanced = tick(db, now=now.replace(tzinfo=None), fetch=False)
        demo_trailing = None
        if mode == DEMO_BROKER:
            from execution.demo import manage_positions, recover_submissions, sync_execution_history
            demo_recovery = recover_submissions(db, gateway)
            demo_history = sync_execution_history(db, gateway)
            demo_trailing = manage_positions(db, gateway)
        else:
            demo_recovery = demo_history = None
        account_info = snap.get("account") or {}
        demo_account = ({"verified_demo": int(account_info.get("trade_mode", -1)) == 0,
                         "server": account_info.get("server"), "company": account_info.get("company"),
                         "currency": account_info.get("currency"), "balance": account_info.get("balance"),
                         "equity": account_info.get("equity"), "margin": account_info.get("margin"),
                         "margin_free": account_info.get("margin_free")}
                        if mode == DEMO_BROKER else None)
        return _health(db, status="running", last_run=now.isoformat(), last_market_update=quote_time,
                       last_signal=generated[-1] if generated else None,
                       last_execution=executed[-1] if executed else None,
                       demo_trailing=demo_trailing, demo_recovery=demo_recovery,
                       demo_history=demo_history,
                       demo_account=demo_account, mode=mode,
                       last_error=None, last_tick=advanced)
    except Exception as exc:
        db.rollback()
        log.exception("M1/M5 paper pipeline failed closed")
        try:
            return _health(db, status="safe_stop", last_error=f"{type(exc).__name__}: {exc}",
                           last_run=now.isoformat())
        except Exception:
            db.rollback()
            return {"status": "database_unavailable", "live_trading": False}
