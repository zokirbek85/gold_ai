"""Risk management API — daily loss limits, open trade counts, weekly drawdown."""
from __future__ import annotations

from fastapi import APIRouter, Query
from core.risk_tracker import get_risk_tracker
from execution.risk import RiskPolicy

router = APIRouter()


@router.get("/status")
def risk_status(
    account_id: str = Query("default"),
    account_balance: float = Query(500.0, ge=1),
):
    """Return current risk metrics for an account."""
    return get_risk_tracker().status(account_id, account_balance)


@router.get("/can-trade")
def can_trade(
    account_id: str = Query("default"),
    account_balance: float = Query(500.0, ge=1),
    symbol: str = Query("XAUUSD"),
):
    """Check whether opening a new trade is permitted given current risk state."""
    return get_risk_tracker().can_trade(account_id, account_balance, symbol)


@router.get("/policy")
def execution_risk_policy():
    """Authoritative scalping execution limits; broker volume data is runtime-only."""
    from dataclasses import asdict
    return {"policy": asdict(RiskPolicy()), "live_trading": False,
            "broker_parameters": "MT5 runtime discovery required"}
