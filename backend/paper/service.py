"""
Paper-trading service (DB side). Virtual account only.

  submit_signal(db, signal)  BUY/SELL → PENDING paper trade (idempotent per signal_key)
  tick(db, now)              process closed M5 bars for PENDING/OPEN trades
  health(db)                 strategy health from closed paper trades
  stats(db)                  account + performance summary

Account-level limits (paper mirrors what live would require):
  max open positions, daily loss limit, max drawdown from peak → HALT new entries.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import numpy as np
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models.paper import PaperAccount, PaperTrade
from paper.broker import Position, process
from strategy.config import RiskConfig

log = logging.getLogger(__name__)

ACCOUNT = "paper-default"
BAR_TF = "5"
BAR_MINUTES = 5


def _cfg() -> Dict[str, float]:
    f = lambda k, d: float(os.getenv(k, d))  # noqa: E731
    # Operator overrides may tighten a guardrail, never relax the fixed policy.
    return {"enabled": os.getenv("PAPER_TRADING_ENABLED", "true").lower() in ("1", "true", "yes"),
            "start_balance": f("PAPER_START_BALANCE", 500),
            "max_open": max(1, min(1, int(f("PAPER_MAX_OPEN", 1)))),
            "daily_loss_pct": min(1.0, f("PAPER_DAILY_LOSS_PCT", 1.0)),
            "weekly_loss_pct": min(3.0, f("PAPER_WEEKLY_LOSS_PCT", 3.0)),
            "max_dd_pct": min(8.0, f("PAPER_MAX_DD_PCT", 8.0)),
            "max_trades_per_day": max(1, min(5, int(f("PAPER_MAX_TRADES_PER_DAY", 5)))),
            "max_consecutive_losses": max(1, min(3, int(f("PAPER_MAX_CONSECUTIVE_LOSSES", 3))))}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def account(db: Session) -> PaperAccount:
    acc = db.query(PaperAccount).filter(PaperAccount.name == ACCOUNT).first()
    if acc is None:
        b = _cfg()["start_balance"]
        acc = PaperAccount(name=ACCOUNT, mode="paper", start_balance=b, balance=b, peak_balance=b)
        db.add(acc)
        db.commit()
        db.refresh(acc)
    if acc.mode != "paper":  # defensive: this service must never touch anything else
        raise RuntimeError("paper service refused a non-paper account")
    return acc


def _closed(db: Session, acc: PaperAccount) -> List[PaperTrade]:
    return (db.query(PaperTrade).filter(PaperTrade.account_id == acc.id, PaperTrade.status == "CLOSED")
            .order_by(PaperTrade.exit_time.asc()).all())


def health(db: Session) -> Dict[str, Any]:
    from strategy import health as h, registry
    try:
        acc = account(db)
        rs = [t.r_multiple for t in _closed(db, acc) if t.r_multiple is not None]
    except Exception:  # no tables yet / DB issue: health unknown, do not block on it
        db.rollback()
        return {"status": "INSUFFICIENT_DATA", "trades": 0, "risk_multiplier": 1.0, "reasons": ["paper ledger unavailable"]}
    return h.evaluate(rs, registry.active_reference()).to_dict()


def _limits_block(db: Session, acc: PaperAccount, cfg: Dict[str, float], now: datetime) -> Optional[str]:
    from models.system import SystemState
    emergency = db.query(SystemState).filter(SystemState.key == "execution.emergency_stop").first()
    if emergency and emergency.value == "true":
        return "EMERGENCY_STOP_ACTIVE"
    active = db.query(PaperTrade).filter(PaperTrade.account_id == acc.id,
                                         PaperTrade.status.in_(["PENDING", "OPEN"])).count()
    if active >= cfg["max_open"]:
        return f"MAX_OPEN_POSITIONS_{int(cfg['max_open'])}"
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    today = sum(t.pnl_usd or 0 for t in _closed(db, acc) if t.exit_time and t.exit_time >= day0)
    if today <= -cfg["daily_loss_pct"] / 100 * acc.balance:
        return "DAILY_LOSS_LIMIT"
    week0 = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    this_week = sum(t.pnl_usd or 0 for t in _closed(db, acc) if t.exit_time and t.exit_time >= week0)
    if this_week <= -cfg["weekly_loss_pct"] / 100 * acc.balance:
        return "WEEKLY_LOSS_LIMIT"
    daily_count = db.query(PaperTrade).filter(PaperTrade.account_id == acc.id,
        PaperTrade.signal_time >= day0).count()
    if daily_count >= cfg["max_trades_per_day"]:
        return "MAX_DAILY_TRADES"
    recent = _closed(db, acc)[-cfg["max_consecutive_losses"]:]
    if len(recent) >= cfg["max_consecutive_losses"] and all((t.pnl_usd or 0) < 0 for t in recent):
        return "CONSECUTIVE_LOSS_LIMIT"
    if acc.peak_balance and (acc.peak_balance - acc.balance) / acc.peak_balance * 100 >= cfg["max_dd_pct"]:
        acc.halted, acc.halt_reason = True, f"Max drawdown {cfg['max_dd_pct']}% reached"
        db.commit()
    if acc.halted:
        return f"ACCOUNT_HALTED: {acc.halt_reason}"
    return None


def _floating_equity(db: Session, acc: PaperAccount) -> float:
    """Mark open paper positions against their latest stored trigger candle."""
    from models.candle import Candle
    total = acc.balance
    active = db.query(PaperTrade).filter(PaperTrade.account_id == acc.id, PaperTrade.status == "OPEN").all()
    for trade in active:
        tf = "1" if trade.strategy == "scalping" and "|M1|" in trade.signal_key else "5"
        bar = db.query(Candle).filter(Candle.symbol == "XAUUSD", Candle.timeframe == tf).order_by(Candle.timestamp.desc()).first()
        if not bar or trade.fill_price is None:
            continue
        side = 1 if trade.direction == "BUY" else -1
        contract = trade.contract_size or 100.0
        gross = side * (bar.close - trade.fill_price) * contract * trade.lots
        costs = ((trade.spread + 2 * trade.slippage) * contract + (trade.commission_per_lot or 0)) * trade.lots
        total += gross - costs
    return total


def submit_signal(db: Session, sig: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    cfg = _cfg()
    if not cfg["enabled"]:
        return {"status": "disabled"}
    now = now or _now()
    acc = account(db)
    blocked = _limits_block(db, acc, cfg, now)
    if blocked:
        return {"status": "rejected", "reason": blocked}
    d = sig["decision"]
    rc = RiskConfig(risk_pct=0.25)
    supplied = sig.get("paper_execution")
    if supplied:
        from execution.risk import RiskPolicy, RiskState, evaluate_order
        from models.system import SystemState
        closed = _closed(db, acc)
        today0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
        week0 = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        today_pnl = sum(t.pnl_usd or 0 for t in closed if t.exit_time and t.exit_time >= today0)
        week_pnl = sum(t.pnl_usd or 0 for t in closed if t.exit_time and t.exit_time >= week0)
        trailing_losses = 0
        for trade in reversed(closed):
            if (trade.pnl_usd or 0) >= 0: break
            trailing_losses += 1
        equity = _floating_equity(db, acc)
        state = RiskState(equity=equity, day_start_equity=acc.balance - today_pnl,
                          week_start_equity=acc.balance - week_pnl, high_water_equity=acc.peak_balance,
                          open_positions=db.query(PaperTrade).filter(PaperTrade.account_id == acc.id,
                              PaperTrade.status.in_(["PENDING", "OPEN"])).count(),
                          trades_today=db.query(PaperTrade).filter(PaperTrade.account_id == acc.id,
                              PaperTrade.signal_time >= today0).count(), consecutive_losses=trailing_losses,
                          feed_healthy=True, emergency_stop=bool(db.query(SystemState).filter_by(
                              key="execution.emergency_stop", value="true").first()))
        if not supplied.get("symbol_spec") or not supplied["symbol_spec"].get("trade_contract_size"):
            return {"status": "rejected", "reason": "BROKER_CONTRACT_SIZE_MISSING"}
        decision = evaluate_order(side=d["action"], entry=d["entry"], stop_loss=d["stop_loss"],
            state=state, symbol_spec=supplied.get("symbol_spec"),
            spread_points=(float(supplied.get("spread_points") or 0) +
                2 * rc.slippage / float(supplied["symbol_spec"].get("point") or 0.01)),
            commission_per_lot_round_turn=supplied.get("commission_per_lot"),
            policy=RiskPolicy())
        if not decision.approved:
            return {"status": "rejected", "reason": decision.reasons[0], "risk": decision.to_dict()}
        lots, contract_size, commission = decision.volume, float(supplied["symbol_spec"]["trade_contract_size"]), float(supplied["commission_per_lot"])
        rc.spread = float(supplied["spread_price"])
        rc.contract_size = contract_size
        rc.commission_per_lot = commission
    else:
        from strategy.live import position_size
        hm = (sig.get("strategy_health") or {}).get("risk_multiplier", 1.0) or 1.0
        from dataclasses import replace
        pos = position_size(acc.balance, d["risk"] + (d.get("cost") or 0) / 2, replace(rc, risk_pct=rc.risk_pct * hm))
        if not pos.get("lots"):
            return {"status": "rejected", "reason": "SIZE_BELOW_MIN_LOT"}
        lots, contract_size, commission = pos["lots"], rc.contract_size, rc.commission_per_lot
    key = f"{sig['instrument']}|{sig['primary_tf']}|{d['bar_close']}|{d['action']}|{sig['config_hash']}"
    row = PaperTrade(
        account_id=acc.id, signal_key=key, signal_id=sig.get("id"),
        strategy="scalping" if str(sig.get("primary_tf", "")).startswith("M") else "trend_pullback",
        strategy_version=sig["strategy_version"], config_hash=sig["config_hash"], direction=d["action"],
        status="PENDING", regime=d.get("regime"),
        signal_time=datetime.fromisoformat(d["bar_close"]), expires_at=datetime.fromisoformat(d["expires_at"]),
        entry_ref=d["entry"], zone_low=d["entry_zone"]["low"], zone_high=d["entry_zone"]["high"],
        stop_loss=d["stop_loss"], take_profit=d["take_profit"], risk_per_oz=d["risk"], lots=lots,
        spread=rc.spread, slippage=rc.slippage, contract_size=contract_size, commission_per_lot=commission,
        reasons=json.dumps({"reasons": d.get("reasons"), "score": d.get("signal_score"),
                            "components": d.get("score_components"), "metrics": d.get("metrics")}, ensure_ascii=False))
    db.add(row)
    try:
        db.commit()
    except IntegrityError:  # same signal already submitted (restart, manual + scheduler run)
        db.rollback()
        return {"status": "duplicate", "signal_key": key}
    return {"status": "pending", "paper_trade_id": row.id, "lots": lots, "signal_key": key}


def _to_pos(t: PaperTrade) -> Position:
    return Position(direction=t.direction, status=t.status, signal_time=t.signal_time, expires_at=t.expires_at,
                    entry_ref=t.entry_ref, zone_low=t.zone_low, zone_high=t.zone_high, stop_loss=t.stop_loss,
                    take_profit=t.take_profit, risk_per_oz=t.risk_per_oz, lots=t.lots, fill_price=t.fill_price,
                    fill_time=t.fill_time, mfe_r=t.mfe_r or 0.0, mae_r=t.mae_r or 0.0,
                    bars_processed=t.bars_processed or 0, last_bar=t.last_bar, data_gap=bool(t.data_gap),
                    open_minutes=t.open_minutes or 0, trailing_active=bool(t.trailing_active),
                    peak_net_usd=t.peak_net_usd or 0.0, enable_trailing=t.strategy == "scalping")


def tick(db: Session, now: Optional[datetime] = None, fetch: bool = True, fetch_fn=None) -> Dict[str, Any]:
    """Advance PENDING/OPEN trades with closed M5 bars. Stale data → nothing is assumed."""
    from services.signal_cycle import load_candles
    from strategy.config import StrategyConfig
    from strategy.data_quality import clean_candles

    if not _cfg()["enabled"]:
        return {"status": "disabled"}
    now = now or _now()
    acc = account(db)
    active = db.query(PaperTrade).filter(PaperTrade.account_id == acc.id,
                                         PaperTrade.status.in_(["PENDING", "OPEN"])).all()
    if not active:
        return {"status": "idle"}
    if fetch:
        if fetch_fn is None:
            from services.market_service import fetch_and_store as fetch_fn
        try:
            fetch_fn(db, "XAUUSD", BAR_TF, limit=100)
        except Exception:
            db.rollback()
    rc = RiskConfig()
    cfg = StrategyConfig()
    changed, age = [], 0.0
    for t in active:
        tf = "1" if t.strategy == "scalping" and "|M1|" in t.signal_key else BAR_TF
        minutes = int(tf)
        bars, rep = clean_candles(load_candles(db, "XAUUSD", tf, 3000), minutes, now)
        if bars.empty:
            continue
        age = rep.age_minutes or 0
        records = bars.to_dict("records")
        max_hold = timedelta(minutes=15 if t.strategy == "scalping" else cfg.max_hold_bars * cfg.primary_tf)
        prev_status = t.status
        pos = process(_to_pos(t), records, RiskConfig(spread=t.spread, slippage=t.slippage,
                                                      commission_per_lot=t.commission_per_lot or rc.commission_per_lot,
                                                      swap_long=rc.swap_long, swap_short=rc.swap_short,
                                                      contract_size=t.contract_size or rc.contract_size), minutes, max_hold)
        for k in ("status", "fill_price", "fill_time", "exit_price", "exit_time", "exit_reason", "r_multiple",
                  "pnl_usd", "costs_usd", "mfe_r", "mae_r", "bars_processed", "last_bar", "data_gap", "open_minutes"):
            setattr(t, k, getattr(pos, k))
        t.stop_loss = pos.stop_loss
        t.trailing_active, t.peak_net_usd = pos.trailing_active, pos.peak_net_usd
        if pos.status == "CLOSED" and pos.pnl_usd is not None:
            acc.balance = round(acc.balance + pos.pnl_usd, 2)
            acc.peak_balance = max(acc.peak_balance, acc.balance)
        changed.append({"id": t.id, "status": t.status, "prev_status": prev_status, "direction": t.direction,
                        "exit_reason": t.exit_reason, "r": t.r_multiple, "pnl_usd": t.pnl_usd,
                        "fill_price": t.fill_price, "exit_price": t.exit_price, "stop_loss": t.stop_loss,
                        "take_profit": t.take_profit, "lots": t.lots})
    db.commit()
    stale = age > 3 * BAR_MINUTES
    if stale:
        log.warning("Paper tick: M5 data is %.0f min old — positions only advanced to the last closed bar", age)
    return {"status": "stale_data" if stale else "ok", "data_age_minutes": age, "trades": changed}


def stats(db: Session) -> Dict[str, Any]:
    acc = account(db)
    closed = _closed(db, acc)
    rs = np.array([t.r_multiple for t in closed if t.r_multiple is not None])
    out = {"account": {"name": acc.name, "mode": acc.mode, "start_balance": acc.start_balance,
                       "balance": acc.balance, "peak_balance": acc.peak_balance, "halted": acc.halted,
                       "halt_reason": acc.halt_reason},
           "trades": int(len(rs)),
           "open_or_pending": db.query(PaperTrade).filter(PaperTrade.account_id == acc.id,
                                                          PaperTrade.status.in_(["PENDING", "OPEN"])).count(),
           "cancelled": db.query(PaperTrade).filter(PaperTrade.account_id == acc.id,
                                                    PaperTrade.status == "CANCELLED").count()}
    first = db.query(PaperTrade).filter(PaperTrade.account_id == acc.id).order_by(PaperTrade.created_at.asc()).first()
    out["days"] = (_now() - first.created_at).days if first else 0
    if len(rs):
        boot = np.random.default_rng(1).choice(rs, size=(2000, len(rs))).mean(axis=1)
        out.update({"win_rate": round(float((rs > 0).mean() * 100), 1),
                    "expectancy_r": round(float(rs.mean()), 3),
                    "expectancy_r_ci95": [round(float(np.percentile(boot, 2.5)), 3),
                                          round(float(np.percentile(boot, 97.5)), 3)],
                    "total_pnl_usd": round(float(sum(t.pnl_usd or 0 for t in closed)), 2),
                    "total_costs_usd": round(float(sum(t.costs_usd or 0 for t in closed)), 2),
                    "data_gap_trades": sum(1 for t in closed if t.data_gap)})
    else:
        out["note"] = "Hali yopilgan paper savdo yo'q — natija haqida xulosa qilib bo'lmaydi"
    return out


def trades_for_analysis(db: Session) -> List[Dict[str, Any]]:
    from strategy.run_lab import session
    acc = account(db)
    out = []
    for t in _closed(db, acc):
        out.append({"r": t.r_multiple, "mfe_r": t.mfe_r, "mae_r": t.mae_r, "regime": t.regime,
                    "direction": t.direction, "exit_reason": t.exit_reason,
                    "session": session(str(t.signal_time)),
                    "cost_r": (t.costs_usd or 0) / (t.risk_per_oz * 100 * t.lots) if t.lots else 0.0})
    return out
