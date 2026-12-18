"""Read-only execution and MT5 readiness diagnostics."""
from typing import Any, Dict

from fastapi import APIRouter, Query

from execution.mt5 import MT5Unavailable, broker_snapshot
from execution.risk import RiskPolicy

router = APIRouter()


@router.get("/execution/risk-policy")
def risk_policy() -> Dict[str, Any]:
    """Return the deterministic policy currently required for an order."""
    from dataclasses import asdict
    return {"policy": asdict(RiskPolicy()), "live_trading": False,
            "broker_parameters": "read dynamically from connected MT5 terminal"}


@router.get("/execution/mt5/status")
def mt5_status(symbol: str = Query("XAUUSD")) -> Dict[str, Any]:
    """Report terminal availability and, if enabled, sanitized broker metadata."""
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
                "equity": account.get("equity"), "balance": account.get("balance"),
                "symbol_spec": spec, "bid": quote.get("bid"), "ask": quote.get("ask"),
                "spread_points": snap["spread_points"]}
    except MT5Unavailable as exc:
        return {"connected": False, "read_only": True, "execution_enabled": False,
                "reason": str(exc)}
