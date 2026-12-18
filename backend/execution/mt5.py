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
    return {"symbol": symbol, "account": account, "symbol_spec": spec,
            "quote": quote, "spread_points": (ask - bid) / float(spec["point"])
            if float(spec.get("point", 0)) > 0 else None}
