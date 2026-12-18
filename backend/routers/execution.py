"""Read-only execution and MT5 readiness diagnostics."""
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, Query, Header, HTTPException
from jose import JWTError
from pydantic import BaseModel
from sqlalchemy.orm import Session

from execution.mt5 import MT5Unavailable, broker_snapshot
from execution.risk import RiskPolicy
from database import get_db
from models.candle import Candle
from models.system import SystemState
from models.user import User

router = APIRouter()
EMERGENCY_KEY = "execution.emergency_stop"


class EmergencyStopIn(BaseModel):
    enabled: bool


def _require_user(authorization: Optional[str], db: Session) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        from routers.auth import decode_token
        payload = decode_token(authorization.split(" ", 1)[1])
        if payload.get("type") != "access":
            raise HTTPException(status_code=401, detail="Access token required")
        user = db.query(User).filter(User.id == int(payload.get("sub"))).first()
    except (JWTError, TypeError, ValueError):
        user = None
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Invalid user")
    return user


def _require_admin(authorization: Optional[str], db: Session) -> User:
    user = _require_user(authorization, db)
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Administrator role required")
    return user


@router.get("/execution/risk-policy")
def risk_policy(authorization: Optional[str] = Header(None), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Return the deterministic policy currently required for an order."""
    _require_user(authorization, db)
    from dataclasses import asdict
    from execution.gate import current_mode
    return {"policy": asdict(RiskPolicy()), "mode": current_mode(), "live_trading": False,
            "broker_parameters": "read dynamically from connected MT5 terminal"}


@router.get("/execution/trailing-policy")
def trailing_policy(authorization: Optional[str] = Header(None), db: Session = Depends(get_db)) -> Dict[str, Any]:
    _require_user(authorization, db)
    return {"activation_net_usd": 0.50, "distance_usd": 0.25,
            "server_side_stop_required": True, "broker_ack_required": True,
            "final_pnl_source": "MT5 deal history", "execution_enabled": False}


@router.get("/execution/status")
def execution_status(authorization: Optional[str] = Header(None), db: Session = Depends(get_db)) -> Dict[str, Any]:
    _require_user(authorization, db)
    from execution.gate import current_mode
    row = db.query(SystemState).filter(SystemState.key == EMERGENCY_KEY).first()
    stopped = bool(row and row.value == "true")
    return {"mode": current_mode(), "live_trading": False, "order_execution_available": False,
            "emergency_stop": stopped, "new_orders_allowed": False,
            "reason": "No verified MT5 order adapter is installed"}


@router.get("/execution/scalping-status")
def scalping_status(authorization: Optional[str] = Header(None), db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Paper automation heartbeat and persisted lifecycle telemetry."""
    _require_user(authorization, db)
    from paper.scalping import status
    return status(db)


@router.get("/execution/emergency-stop")
def emergency_stop_status(authorization: Optional[str] = Header(None), db: Session = Depends(get_db)) -> Dict[str, Any]:
    _require_user(authorization, db)
    row = db.query(SystemState).filter(SystemState.key == EMERGENCY_KEY).first()
    return {"enabled": bool(row and row.value == "true"),
            "scope": "blocks new execution; broker-side position close requires an execution adapter"}


@router.post("/execution/emergency-stop")
def set_emergency_stop(payload: EmergencyStopIn,
                       authorization: Optional[str] = Header(None),
                       db: Session = Depends(get_db)) -> Dict[str, Any]:
    _require_admin(authorization, db)
    row = db.query(SystemState).filter(SystemState.key == EMERGENCY_KEY).first()
    if row is None:
        row = SystemState(key=EMERGENCY_KEY, value=str(payload.enabled).lower())
        db.add(row)
    else:
        row.value = str(payload.enabled).lower()
    db.commit()
    try:
        from services.notify import notify_emergency_stop
        notify_emergency_stop(payload.enabled)
    except Exception:
        pass  # operational state is persisted even when Telegram is unavailable
    return {"enabled": payload.enabled, "updated": True,
            "scope": "blocks new execution; broker-side position close requires an execution adapter"}


@router.get("/execution/mt5/status")
def mt5_status(symbol: str = Query("XAUUSD"), authorization: Optional[str] = Header(None),
               db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Report terminal availability and, if enabled, sanitized broker metadata."""
    _require_user(authorization, db)
    try:
        from execution.mt5_terminal import MT5TerminalGateway
        gateway = MT5TerminalGateway()
        connected = gateway.connect()
        if not connected:
            return {"connected": False, "read_only": True, "execution_enabled": False,
                    "reason": "MT5_READONLY_ENABLED is false or terminal initialization failed"}
        snap = broker_snapshot(gateway, symbol)
        account, spec, quote = snap["account"], snap["symbol_spec"], snap["quote"]
        return {"connected": True, "read_only": True, "execution_enabled": False,
                "symbol": symbol, "broker": account.get("company"), "server": account.get("server"),
                "is_demo": bool(account.get("trade_mode") == 0),
                "account_currency": account.get("currency"),
                "equity": account.get("equity"), "balance": account.get("balance"),
                "symbol_spec": spec, "bid": quote.get("bid"), "ask": quote.get("ask"),
                "spread_points": snap["spread_points"]}
    except MT5Unavailable as exc:
        return {"connected": False, "read_only": True, "execution_enabled": False,
                "reason": str(exc)}
    except Exception:
        return {"connected": False, "read_only": True, "execution_enabled": False,
                "reason": "MT5 read-only terminal initialization failed"}


def _scalping_signal_data(timeframe: int, db: Session) -> Dict[str, Any]:
    """Build the signal payload after the HTTP auth boundary has passed."""
    from datetime import datetime, timezone
    from strategy.scalping import generate
    tfs = (str(timeframe), "15", "60")
    frames = []
    for tf, limit in zip(tfs, (500, 250, 250)):
        rows = (db.query(Candle).filter(Candle.symbol == "XAUUSD", Candle.timeframe == tf)
                .order_by(Candle.timestamp.desc()).limit(limit).all())
        frames.append([{"timestamp": row.timestamp, "open": row.open, "high": row.high,
                        "low": row.low, "close": row.close} for row in reversed(rows)])
    try:
        from execution.mt5_terminal import MT5TerminalGateway
        gateway = MT5TerminalGateway()
        if not gateway.connect():
            raise MT5Unavailable("MT5_READONLY_ENABLED is false or terminal unavailable")
        snap = broker_snapshot(gateway)
        spread_price = float(snap["quote"]["ask"]) - float(snap["quote"]["bid"])
        contract_size = float(snap["symbol_spec"].get("trade_contract_size") or 0)
        commission = snap["commission_per_lot_round_turn"]
        commission_price = float(commission) / contract_size if commission is not None and contract_size > 0 else None
        result = generate(*frames, timeframe=timeframe, spread_price=spread_price,
                           commission_price_per_unit=commission_price,
                           now=datetime.now(timezone.utc))
        result["cost_source"] = "mt5_runtime"
        result["execution_enabled"] = False
        return result
    except Exception as exc:
        result = generate(*frames, timeframe=timeframe, spread_price=None,
                          commission_price_per_unit=None, now=datetime.now(timezone.utc))
        result["broker_status"] = "DISCONNECTED"
        result["broker_reason"] = str(exc)
        result["execution_enabled"] = False
        return result


@router.get("/execution/scalping-signal")
def scalping_signal(timeframe: Literal[1, 5] = Query(1), authorization: Optional[str] = Header(None),
                    db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Authenticated M1/M5 signal candidate; no order is placed."""
    _require_user(authorization, db)
    return _scalping_signal_data(timeframe, db)


@router.post("/execution/scalping-signal/notify")
def notify_scalping_signal(timeframe: Literal[1, 5] = Query(1),
                           authorization: Optional[str] = Header(None),
                           db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Admin-triggered Telegram alert, deduplicated per closed signal bar."""
    _require_admin(authorization, db)
    signal = _scalping_signal_data(timeframe, db)
    if signal.get("direction") not in ("BUY", "SELL") or not signal.get("bar_time"):
        return {"sent": False, "reason": "No confirmed scalp candidate", "signal": signal}
    key = f"telegram.scalp.{timeframe}.{signal['bar_time']}"
    if db.query(SystemState).filter(SystemState.key == key).first():
        return {"sent": False, "reason": "Already notified for this bar", "signal": signal}
    row = SystemState(key=key, value=signal["direction"])
    db.add(row)
    db.commit()
    from services.notify import notify_scalp_signal
    sent = notify_scalp_signal(signal)
    return {"sent": sent, "reason": "Telegram sent" if sent else "Telegram unavailable or no recipients",
            "signal": signal}
