"""Risk-gated Exness demo order workflow and broker-confirmed stop monitor."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from sqlalchemy.exc import IntegrityError

from execution.risk import RiskPolicy, RiskState, evaluate_order
from execution.mt5 import broker_snapshot
from models.execution import ExecutionOrder
from models.system import SystemState


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _persisted_equity(db, key: str, current: float) -> float:
    row = db.query(SystemState).filter_by(key=key).with_for_update().first()
    if row is None:
        db.add(SystemState(key=key, value=str(current)))
        db.commit()
        return current
    try:
        value = float(row.value)
    except (TypeError, ValueError):
        value = current
    if key.startswith("execution.demo.high_water") and current > value:
        row.value = str(current)
        db.commit()
        return current
    return value


def _closed_positions(deals):
    groups = {}
    for deal in deals or []:
        pid = deal.get("position_id") or deal.get("position")
        if pid is None:
            continue
        groups.setdefault(pid, []).append(deal)
    closed = []
    for pid, rows in groups.items():
        if not any(r.get("is_exit") is True or r.get("entry") in (1, 3, "OUT", "OUT_BY") for r in rows):
            continue
        last = max(rows, key=lambda r: float(r.get("time", 0) or 0))
        pnl = sum(float(r.get(k) or 0) for r in rows for k in ("profit", "commission", "swap", "fee"))
        closed.append({"position_id": pid, "time": float(last.get("time", 0) or 0), "pnl": pnl})
    return sorted(closed, key=lambda r: r["time"])


def submit_signal(db, gateway, *, signal: Dict[str, Any], signal_key: str,
                  now: Optional[datetime] = None) -> Dict[str, Any]:
    """Reserve idempotently, evaluate current broker risk, then send demo order."""
    now = now or _utcnow()
    from execution.gate import DEMO_BROKER, current_mode
    if os.getenv("MT5_DEMO_EXECUTION_ENABLED", "false").lower() not in ("1", "true", "yes"):
        return {"status": "blocked", "reason": "DEMO_EXECUTION_DISABLED"}
    validation_session = os.getenv("MT5_DEMO_VALIDATION_SESSION", "false").lower() in ("1", "true", "yes")
    if current_mode() != DEMO_BROKER and not (validation_session and signal_key.startswith("G14-VALIDATION-")):
        return {"status": "blocked", "reason": "DEMO_VALIDATION_AND_AUTO_ARM_REQUIRED"}
    if db.query(SystemState).filter_by(key="execution.emergency_stop", value="true").first():
        return {"status": "blocked", "reason": "EMERGENCY_STOP_ACTIVE"}
    prior = db.query(ExecutionOrder).filter_by(signal_key=signal_key).first()
    if prior:
        return {"status": "uncertain" if prior.status in ("SUBMITTING", "UNCERTAIN", "UNCONFIRMED", "UNPROTECTED") else "duplicate",
                "execution_id": prior.id, "execution_status": prior.status}
    unresolved = db.query(ExecutionOrder).filter(ExecutionOrder.status.in_(
        ["SUBMITTING", "UNCERTAIN", "UNCONFIRMED", "UNPROTECTED"])).count()
    if unresolved:
        return {"status": "blocked", "reason": "BROKER_EXECUTION_STATE_UNRESOLVED"}
    if not gateway.connected():
        return {"status": "blocked", "reason": "MT5_DISCONNECTED"}
    account = gateway.account_info()
    expected_server = os.getenv("MT5_SERVER", "")
    terminal = getattr(gateway, "_mt5", None)
    if (account.get("trade_mode") != getattr(terminal, "ACCOUNT_TRADE_MODE_DEMO", 0)
            or str(account.get("server", "")).casefold() != expected_server.casefold()
            or ("exness" not in str(account.get("company", "")).casefold()
                and "exness" not in str(account.get("server", "")).casefold())):
        return {"status": "blocked", "reason": "EXNESS_DEMO_ACCOUNT_REQUIRED"}

    snap = broker_snapshot(gateway)
    symbol, spec = snap["symbol"], snap["symbol_spec"]
    quote = snap["quote"]
    quote_ts = float(quote.get("time_msc", 0)) / 1000 if quote.get("time_msc") else float(quote.get("time", 0))
    if quote_ts <= 0 or time.time() - quote_ts > 30 or quote_ts - time.time() > 5:
        return {"status": "blocked", "reason": "MT5_QUOTE_STALE"}
    side = signal["direction"].upper()
    entry = float(quote["ask"] if side == "BUY" else quote["bid"])
    policy = RiskPolicy()
    positions = [p for p in gateway.open_positions(symbol) if p.get("symbol") == symbol]
    if len(positions) >= policy.max_positions:
        return {"status": "blocked", "reason": "MAX_OPEN_POSITIONS"}
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week0 = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    begin = now - timedelta(days=100)
    deals = gateway.deal_history(begin, now, symbol)
    closed = _closed_positions(deals)
    day_pnl = sum(p["pnl"] for p in closed if p["time"] >= day0.replace(tzinfo=timezone.utc).timestamp())
    week_pnl = sum(p["pnl"] for p in closed if p["time"] >= week0.replace(tzinfo=timezone.utc).timestamp())
    closed_today = sum(1 for p in closed if p["time"] >= day0.replace(tzinfo=timezone.utc).timestamp())
    streak = 0
    for p in reversed(closed):
        if p["pnl"] >= 0: break
        streak += 1
    equity = float(account.get("equity") or 0)
    date_key = now.strftime("%Y%m%d")
    iso = now.isocalendar()
    week_key = f"{iso.year}{iso.week:02d}"
    balance = float(account.get("balance") or equity)
    day_start = _persisted_equity(db, f"execution.demo.day_start.{date_key}", balance - day_pnl)
    week_start = _persisted_equity(db, f"execution.demo.week_start.{week_key}", balance - week_pnl)
    high_water = _persisted_equity(db, "execution.demo.high_water", equity)
    decision = evaluate_order(side=side, entry=entry, stop_loss=float(signal["stop_loss"]),
        state=RiskState(equity=equity, day_start_equity=day_start, week_start_equity=week_start,
                        high_water_equity=high_water, open_positions=len(positions),
                        trades_today=closed_today, consecutive_losses=streak,
                        feed_healthy=True, emergency_stop=False,
                        account_currency=str(account.get("currency", "USD"))),
        symbol_spec=spec, spread_points=snap.get("spread_points"),
        commission_per_lot_round_turn=snap.get("commission_per_lot_round_turn"), policy=policy)
    if not decision.approved:
        return {"status": "rejected", "reason": decision.reasons[0], "risk": decision.to_dict()}
    client_id = signal_key
    order = ExecutionOrder(client_id=client_id, signal_key=signal_key, symbol=symbol,
        direction=side, volume=float(decision.volume), status="SUBMITTING",
        stop_loss=float(signal["stop_loss"]), take_profit=float(signal["take_profit"]))
    db.add(order)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        prior = db.query(ExecutionOrder).filter_by(signal_key=signal_key).first()
        return {"status": "duplicate", "execution_id": prior.id if prior else None}
    # A persisted SUBMITTING record is intentionally never resent after crash:
    # broker acceptance may have happened before the process lost its response.
    reply = gateway.place_order({"symbol": symbol, "side": side, "volume": decision.volume,
                                 "stop_loss": signal["stop_loss"], "take_profit": signal["take_profit"]}, client_id)
    order.status = reply.get("status", "REJECTED")
    if reply.get("accepted") and reply.get("volume"):
        order.volume = float(reply["volume"])
    order.order_ticket = str(reply.get("order")) if reply.get("order") else None
    order.deal_ticket = str(reply.get("deal")) if reply.get("deal") else None
    order.position_ticket = str(reply.get("position")) if reply.get("position") else order.order_ticket
    order.broker_reply = json.dumps(reply, default=str)
    order.error = reply.get("reason")
    db.commit()
    return {"status": order.status.lower(), "execution_id": order.id,
            "volume": order.volume, "broker_acknowledged": bool(reply.get("accepted")),
            "protection_confirmed": bool(reply.get("protection_confirmed")),
            "risk": decision.to_dict(),
            "ticket": order.position_ticket, "reason": order.error}


def manage_positions(db, gateway) -> Dict[str, Any]:
    """Update server SL only after stop-level acknowledgement and readback."""
    if not gateway.connected():
        return {"status": "disconnected", "managed": []}
    from execution.trailing import acknowledge_stop, propose_stop
    snap = broker_snapshot(gateway)
    quote, spec = snap["quote"], snap["symbol_spec"]
    commission = snap.get("commission_per_lot_round_turn")
    positions = gateway.open_positions(snap["symbol"])
    views = []
    for position in positions:
        if position.get("symbol") != snap["symbol"]:
            continue
        is_buy = position.get("type") == getattr(getattr(gateway, "_mt5", None), "POSITION_TYPE_BUY", 0)
        side = "BUY" if is_buy else "SELL"
        mark = float(quote["bid"] if is_buy else quote["ask"])
        volume = float(position.get("volume") or 0)
        contract = float(spec.get("trade_contract_size") or 0)
        gross = (mark - float(position.get("price_open") or 0)) * (1 if is_buy else -1) * volume * contract
        net = (gross - float(commission) * volume - max(0.0, -float(position.get("swap") or 0))) if commission is not None else None
        views.append({"ticket": position.get("ticket"), "symbol": position.get("symbol"),
            "direction": side, "volume": volume, "entry": position.get("price_open"), "mark": mark,
            "stop_loss": position.get("sl"), "take_profit": position.get("tp"),
            "server_stop_confirmed": float(position.get("sl") or 0) > 0,
            "floating_net_pnl": round(net, 2) if net is not None else None,
            "owned_by_gold_ai": int(position.get("magic") or 0) == int(os.getenv("MT5_DEMO_MAGIC", "813047"))
                and str(position.get("comment", "")).startswith("G13-")})
    if commission is None:
        return {"status": "cost_unknown", "managed": [], "open_positions": views}
    managed = []
    for position in positions:
        if position.get("symbol") != snap["symbol"]:
            continue
        if (int(position.get("magic") or 0) != int(os.getenv("MT5_DEMO_MAGIC", "813047")) or
                not str(position.get("comment", "")).startswith("G13-")):
            continue  # monitor foreign positions for risk count; never alter them
        terminal = getattr(gateway, "_mt5", None)
        side = "BUY" if position.get("type") == getattr(terminal, "POSITION_TYPE_BUY", 0) else "SELL"
        mark = float(quote["bid"] if side == "BUY" else quote["ask"])
        volume, contract = float(position.get("volume") or 0), float(spec.get("trade_contract_size") or 0)
        swap = float(position.get("swap") or 0)
        costs = float(commission) * volume + max(0.0, -swap)
        update = propose_stop(side=side, entry=float(position["price_open"]), mark=mark,
            current_stop=float(position.get("sl") or 0), volume=volume, contract_size=contract,
            estimated_costs=costs)
        if update.proposed_stop is None:
            managed.append({"ticket": position.get("ticket"), "active": update.active,
                            "protected": False, "reason": update.reason})
            continue
        from dataclasses import replace
        rounded = round(update.proposed_stop, int(spec.get("digits", 2)))
        current = float(position.get("sl") or 0)
        if (side == "BUY" and rounded <= current) or (side == "SELL" and rounded >= current):
            managed.append({"ticket": position.get("ticket"), "active": True,
                            "protected": False, "reason": "ROUNDED_STOP_WOULD_NOT_IMPROVE"})
            continue
        update = replace(update, proposed_stop=rounded)
        reply = gateway.modify_stop(str(position["ticket"]), rounded)
        acknowledged = acknowledge_stop(update, reply)
        order = db.query(ExecutionOrder).filter_by(position_ticket=str(position["ticket"])).first() if db is not None else None
        if order:
            try:
                audit = json.loads(order.broker_reply or "{}")
            except (ValueError, TypeError):
                audit = {}
            changes = audit.setdefault("trailing_stop_changes", [])
            changes.append({"requested": rounded, "acknowledged": acknowledged,
                            "actual": reply.get("stop_loss"), "at": _utcnow().isoformat(),
                            "reason": reply.get("reason")})
            audit["trailing_stop_changes"] = changes[-20:]
            order.broker_reply = json.dumps(audit, default=str)
            if acknowledged:
                order.stop_loss = float(reply["stop_loss"])
                order.error = None
            else:
                order.error = reply.get("reason", "BROKER_ACKNOWLEDGEMENT_FAILED")
            db.commit()
        managed.append({"ticket": position.get("ticket"), "active": True,
                        "protected": acknowledged, "stop_loss": reply.get("stop_loss") if acknowledged else position.get("sl"),
                        "reason": update.reason if acknowledged else reply.get("reason", "BROKER_ACKNOWLEDGEMENT_FAILED")})
    return {"status": "ok", "managed": managed, "open_positions": views}


def recover_submissions(db, gateway) -> Dict[str, Any]:
    """Reconcile interrupted SUBMITTING records without ever resending them."""
    if not gateway.connected():
        return {"status": "disconnected", "recovered": 0, "uncertain": 0}
    rows = db.query(ExecutionOrder).filter(ExecutionOrder.status.in_(["SUBMITTING", "UNCERTAIN"])).all()
    if not rows:
        return {"status": "ok", "recovered": 0, "uncertain": 0}
    positions = gateway.open_positions("XAUUSD")
    recovered = uncertain = 0
    for row in rows:
        marker = "G13-" + row.client_id[:24]
        pos = next((p for p in positions if p.get("symbol") == row.symbol and p.get("comment") == marker), None)
        if pos and float(pos.get("sl") or 0) > 0 and float(pos.get("tp") or 0) > 0:
            row.status = "FILLED"
            row.position_ticket = str(pos.get("ticket"))
            row.volume = float(pos.get("volume") or row.volume)
            row.stop_loss, row.take_profit = float(pos["sl"]), float(pos["tp"])
            row.error = None
            recovered += 1
        else:
            row.status = "UNCERTAIN"
            row.error = "Interrupted broker submission; no matching protected open position; resend forbidden"
            uncertain += 1
    db.commit()
    return {"status": "ok", "recovered": recovered, "uncertain": uncertain}


def sync_execution_history(db, gateway) -> Dict[str, Any]:
    """Mark demo positions closed only after matching exit deals are present."""
    if not gateway.connected():
        return {"status": "disconnected", "closed": 0}
    active = db.query(ExecutionOrder).filter(ExecutionOrder.status.in_(["FILLED", "PARTIAL"])).all()
    if not active:
        return {"status": "ok", "closed": 0}
    current = {str(p.get("ticket")) for p in gateway.open_positions("XAUUSD")}
    begin = _utcnow() - timedelta(days=100)
    now = _utcnow()
    closed = 0
    for order in active:
        if not order.position_ticket or order.position_ticket in current:
            continue
        deals = gateway.deal_history(begin, now, order.symbol)
        matched = [d for d in deals if str(d.get("position_id", d.get("position", ""))) == order.position_ticket]
        if not any(d.get("is_exit") is True or d.get("entry") in (1, 3, "OUT", "OUT_BY") for d in matched):
            continue
        order.realized_pnl = sum(float(d.get(k) or 0) for d in matched for k in ("profit", "commission", "swap", "fee"))
        order.closed_at = now
        order.status = "CLOSED"
        closed += 1
    db.commit()
    return {"status": "ok", "closed": closed}
