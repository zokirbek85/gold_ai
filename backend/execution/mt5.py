"""MT5 execution boundary.

The adapter is deliberately a protocol only until an MT5 terminal is available
and separately authorized. Data/spec discovery may be provided by a concrete
connector; this module has no order-send implementation.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Protocol, runtime_checkable


@runtime_checkable
class MT5Gateway(Protocol):
    def connected(self) -> bool: ...
    def account_info(self) -> Dict[str, Any]: ...
    def symbol_info(self, symbol: str) -> Dict[str, Any]: ...
    def quote(self, symbol: str) -> Dict[str, Any]: ...
    def open_positions(self, symbol: Optional[str] = None) -> List[Dict[str, Any]]: ...
    def deal_history(self, since: Any, until: Any, symbol: Optional[str] = None) -> List[Dict[str, Any]]: ...


@runtime_checkable
class MT5ExecutionGateway(MT5Gateway, Protocol):
    """Contract for a future separately reviewed demo execution adapter."""
    def place_order(self, order: Dict[str, Any], client_id: str) -> Dict[str, Any]: ...
    def modify_stop(self, position_id: str, stop_loss: float) -> Dict[str, Any]: ...
    def close_position(self, position_id: str) -> Dict[str, Any]: ...
    def close_all(self) -> Dict[str, Any]: ...


class MT5Unavailable(RuntimeError):
    pass


def broker_snapshot(gateway: MT5Gateway, symbol: str = "XAUUSD") -> Dict[str, Any]:
    """Read dynamic broker state and fail closed on missing or disconnected MT5."""
    if not gateway.connected():
        raise MT5Unavailable("MT5 terminal is disconnected; execution must remain stopped")
    account = gateway.account_info()
    spec = gateway.symbol_info(symbol)
    quote = gateway.quote(symbol)
    if not account or not spec or not quote:
        raise MT5Unavailable("MT5 account, symbol specification, or quote is unavailable")
    bid, ask = float(quote.get("bid", 0)), float(quote.get("ask", 0))
    if bid <= 0 or ask < bid:
        raise MT5Unavailable("MT5 quote is invalid")
    commission = estimate_round_turn_commission(gateway, symbol)
    return {"symbol": symbol, "account": account, "symbol_spec": spec,
            "quote": quote, "spread_points": (ask - bid) / float(spec["point"])
            if float(spec.get("point", 0)) > 0 else None,
            "commission_per_lot_round_turn": commission}


def estimate_round_turn_commission(gateway: MT5Gateway, symbol: str,
                                   lookback_days: int = 90) -> Optional[float]:
    """Estimate commission from completed position deal groups; unknown if absent.

    MT5 reports commission per deal. Sum the absolute entry/exit commissions
    for each closed position and normalize by its traded volume. If no complete
    round turns exist, do not assume zero commission.
    """
    from datetime import datetime, timedelta, timezone
    try:
        now = datetime.now(timezone.utc)
        deals = gateway.deal_history(now - timedelta(days=lookback_days), now, symbol)
    except Exception:
        return None
    groups: Dict[Any, List[Dict[str, Any]]] = {}
    for deal in deals or []:
        try:
            pos_id = deal.get("position_id") or deal.get("position")
            if pos_id is None:
                continue
            groups.setdefault(pos_id, []).append(deal)
        except AttributeError:
            continue
    estimates = []
    for rows in groups.values():
        # Require at least an entry and exit deal. MT5 DEAL_ENTRY_OUT is 1;
        # fake/alternate gateways may provide a canonical "is_exit" boolean.
        has_exit = any(row.get("is_exit") is True or row.get("entry") in (1, 3, "OUT", "OUT_BY") for row in rows)
        if not has_exit or len(rows) < 2:
            continue
        try:
            volume = max(float(row.get("volume") or 0) for row in rows)
            commission = sum(abs(float(row.get("commission") or 0)) for row in rows)
            if volume > 0:
                estimates.append(commission / volume)
        except (TypeError, ValueError):
            continue
    return round(sum(estimates) / len(estimates), 6) if estimates else None


def confirmed_deal_pnl(gateway: MT5Gateway, position_id: int, since: Any, until: Any,
                       symbol: str = "XAUUSD") -> Optional[Dict[str, Any]]:
    """Return final net P/L only when deal history confirms the position closed."""
    try:
        rows = [row for row in gateway.deal_history(since, until, symbol)
                if row.get("position_id", row.get("position")) == position_id]
    except Exception:
        return None
    closed = any(row.get("is_exit") is True or row.get("entry") in (1, 3, "OUT", "OUT_BY")
                 for row in rows)
    if not rows or not closed:
        return None
    try:
        profit = sum(float(row.get("profit") or 0) for row in rows)
        commission = sum(float(row.get("commission") or 0) for row in rows)
        swap = sum(float(row.get("swap") or 0) for row in rows)
        fee = sum(float(row.get("fee") or 0) for row in rows)
    except (TypeError, ValueError):
        return None
    return {"position_id": position_id, "symbol": symbol,
            "profit": round(profit, 2), "commission": round(commission, 2),
            "swap": round(swap, 2), "fee": round(fee, 2),
            "net_pnl": round(profit + commission + swap + fee, 2),
            "source": "mt5_deal_history", "confirmed_closed": True}
