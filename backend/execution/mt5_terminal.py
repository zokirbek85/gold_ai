"""Optional read-only MetaTrader 5 terminal adapter.

Install/configure this only next to a supported MT5 desktop terminal. All
credentials are read from environment variables; this adapter exposes no order
placement or modification methods.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any, Dict, List, Optional

from execution.mt5 import MT5Unavailable


def _plain(value: Any) -> Dict[str, Any]:
    if value is None:
        return {}
    return value._asdict() if hasattr(value, "_asdict") else dict(value)


def _mt5_password() -> str:
    password = os.getenv("MT5_PASSWORD", "")
    password_file = os.getenv("MT5_PASSWORD_FILE", "")
    if not password and password_file:
        try:
            with open(password_file, encoding="utf-8") as handle:
                password = handle.read().strip()
        except OSError:
            return ""
    return password


class MT5TerminalGateway:
    def __init__(self, terminal: Any = None) -> None:
        if terminal is None:
            try:
                import MetaTrader5 as terminal  # type: ignore
            except ImportError as exc:
                raise MT5Unavailable("MetaTrader5 Python package is unavailable on this host") from exc
        self._mt5 = terminal
        self._initialized = False

    def connect(self) -> bool:
        """Initialize an explicitly enabled terminal session. Never logs secrets."""
        if os.getenv("MT5_READONLY_ENABLED", "false").lower() not in ("1", "true", "yes"):
            return False
        kwargs: Dict[str, Any] = {}
        login = os.getenv("MT5_LOGIN")
        password = _mt5_password()
        server = os.getenv("MT5_SERVER")
        path = os.getenv("MT5_TERMINAL_PATH")
        if login and password and server:
            try:
                kwargs.update(login=int(login), password=password, server=server)
            except ValueError:
                return False
        if path:
            kwargs["path"] = path
        self._initialized = bool(self._mt5.initialize(**kwargs))
        return self._initialized

    def connected(self) -> bool:
        try:
            return bool(self._initialized and self._mt5.terminal_info() and self._mt5.account_info())
        except Exception:
            return False

    def account_info(self) -> Dict[str, Any]:
        self._require_connection()
        return _plain(self._mt5.account_info())

    def symbol_info(self, symbol: str) -> Dict[str, Any]:
        self._require_connection()
        if not self._mt5.symbol_select(symbol, True):
            raise MT5Unavailable(f"MT5 could not select symbol {symbol}")
        info = _plain(self._mt5.symbol_info(symbol))
        if not info:
            raise MT5Unavailable(f"MT5 symbol specification missing: {symbol}")
        # Normalize fields consumed by the deterministic risk engine.
        mapping = {
            "trade_tick_size": "trade_tick_size", "trade_tick_value_loss": "trade_tick_value_loss",
            "volume_min": "volume_min", "volume_step": "volume_step", "volume_max": "volume_max",
            "point": "point", "digits": "digits", "trade_contract_size": "trade_contract_size",
            "trade_stops_level": "trade_stops_level", "trade_tick_value": "trade_tick_value",
            "trade_freeze_level": "trade_freeze_level", "filling_mode": "filling_mode",
        }
        normalized = {target: info.get(source) for target, source in mapping.items()}
        # Some MT5 builds expose only trade_tick_value; use that as loss value.
        if not normalized.get("trade_tick_value_loss"):
            normalized["trade_tick_value_loss"] = normalized.get("trade_tick_value")
        normalized["broker_symbol"] = info.get("name", symbol)
        return normalized

    def quote(self, symbol: str) -> Dict[str, Any]:
        self._require_connection()
        tick = _plain(self._mt5.symbol_info_tick(symbol))
        if not tick:
            raise MT5Unavailable(f"MT5 quote missing: {symbol}")
        return tick

    def open_positions(self, symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        self._require_connection()
        rows = self._mt5.positions_get(symbol=symbol) if symbol else self._mt5.positions_get()
        return [_plain(row) for row in (rows or [])]

    def deal_history(self, since: datetime, until: datetime,
                     symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        self._require_connection()
        rows = self._mt5.history_deals_get(since, until)
        result = [_plain(row) for row in (rows or [])]
        return [row for row in result if not symbol or row.get("symbol") == symbol]

    def _require_connection(self) -> None:
        if not self.connected():
            raise MT5Unavailable("MT5 terminal is disconnected")
