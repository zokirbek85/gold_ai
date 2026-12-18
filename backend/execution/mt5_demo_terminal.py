"""Demo-only order adapter for a locally installed MetaTrader 5 terminal."""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any, Dict, List, Optional

from execution.mt5 import MT5Unavailable
from execution.mt5_terminal import MT5TerminalGateway, _mt5_password, _plain


class MT5DemoExecutionAdapter(MT5TerminalGateway):
    """Order-capable gateway that refuses every non-Exness demo account.

    It is deliberately configured by a separate flag from the read-only
    gateway. There is no LIVE mode or LIVE account path in this adapter.
    """
    _FILLED = ("TRADE_RETCODE_DONE", "TRADE_RETCODE_DONE_PARTIAL")

    def __init__(self, terminal: Any = None) -> None:
        super().__init__(terminal)
        self.last_error: Optional[str] = None
        self.last_heartbeat: Optional[datetime] = None

    def connect(self) -> bool:
        validation_session = os.getenv("MT5_DEMO_VALIDATION_SESSION", "false").lower() in ("1", "true", "yes")
        from execution.demo_arming import demo_armed
        execution_enabled = os.getenv("MT5_DEMO_EXECUTION_ENABLED", "false").lower() in ("1", "true", "yes")
        if not execution_enabled or not (demo_armed() or validation_session):
            self.last_error = "Demo execution requires a passing round-trip record and separate auto-arm, or a one-time validation session"
            return False
        login, server = (os.getenv(k, "").strip() for k in ("MT5_LOGIN", "MT5_SERVER"))
        password = _mt5_password()
        if not (login.isdigit() and password and server and os.getenv("MT5_TERMINAL_PATH")):
            self.last_error = "Demo execution requires login, password, server, and terminal path configuration"
            return False
        try:
            self._initialized = bool(self._mt5.initialize(path=os.getenv("MT5_TERMINAL_PATH"), login=int(login),
                                                         password=password, server=server))
            if not self._initialized:
                self.last_error = str(self._mt5.last_error())
                return False
            account = _plain(self._mt5.account_info())
            expected_server = server.casefold()
            actual_server = str(account.get("server", "")).strip()
            company = str(account.get("company", ""))
            trade_mode = account.get("trade_mode")
            demo_mode = getattr(self._mt5, "ACCOUNT_TRADE_MODE_DEMO", 0)
            if trade_mode != demo_mode or actual_server.casefold() != expected_server:
                self._mt5.shutdown()
                self._initialized = False
                self.last_error = "Connected account is not the explicitly configured demo server"
                return False
            if "exness" not in company.casefold() and "exness" not in actual_server.casefold():
                self._mt5.shutdown()
                self._initialized = False
                self.last_error = "Connected broker/server is not identified as Exness"
                return False
            self.last_error = None
            self.last_heartbeat = datetime.utcnow()
            return True
        except Exception as exc:
            self._initialized = False
            self.last_error = type(exc).__name__
            return False

    def reconnect(self, attempts: int = 3) -> bool:
        for _ in range(max(1, min(int(attempts), 3))):
            if self.connected() or self.connect():
                return True
        return False

    def connected(self) -> bool:
        try:
            info = _plain(self._mt5.account_info()) if self._initialized else {}
            server = os.getenv("MT5_SERVER", "").casefold()
            return bool(info and info.get("trade_mode") == getattr(self._mt5, "ACCOUNT_TRADE_MODE_DEMO", 0)
                        and str(info.get("server", "")).casefold() == server
                        and ("exness" in str(info.get("company", "")).casefold() or "exness" in server))
        except Exception:
            return False

    def account_info(self) -> Dict[str, Any]:
        info = super().account_info()
        return {k: info.get(k) for k in ("login", "server", "company", "currency", "balance", "equity",
                                         "margin", "margin_free", "margin_level", "trade_mode")}

    def place_order(self, order: Dict[str, Any], client_id: str) -> Dict[str, Any]:
        self._require_connection()
        from execution.demo_arming import demo_armed
        validation_session = os.getenv("MT5_DEMO_VALIDATION_SESSION", "false").lower() in ("1", "true", "yes")
        execution_enabled = os.getenv("MT5_DEMO_EXECUTION_ENABLED", "false").lower() in ("1", "true", "yes")
        validation_order = validation_session and str(client_id).startswith("G14-VALIDATION-")
        if not execution_enabled or not (demo_armed() or validation_order):
            return {"accepted": False, "status": "REJECTED", "reason": "DEMO_AUTO_ARM_NOT_VALIDATED"}
        side = str(order.get("side", "")).upper()
        symbol = str(order.get("symbol", "XAUUSD"))
        volume, sl, tp = float(order.get("volume") or 0), float(order.get("stop_loss") or 0), float(order.get("take_profit") or 0)
        if side not in ("BUY", "SELL") or volume <= 0 or sl <= 0 or tp <= 0:
            return {"accepted": False, "status": "REJECTED", "reason": "INVALID_ORDER_OR_MISSING_PROTECTIVE_LEVELS"}
        spec, quote = self.symbol_info(symbol), self.quote(symbol)
        if volume < spec["volume_min"] or volume > spec["volume_max"]:
            return {"accepted": False, "status": "REJECTED", "reason": "VOLUME_OUT_OF_RANGE"}
        step = float(spec["volume_step"])
        if abs(volume / step - round(volume / step)) > 1e-6:
            return {"accepted": False, "status": "REJECTED", "reason": "VOLUME_STEP_INVALID"}
        is_buy = side == "BUY"
        price = float(quote["ask"] if is_buy else quote["bid"])
        if (is_buy and not (sl < float(quote["bid"]) and tp > float(quote["ask"]))) or \
                (not is_buy and not (sl > float(quote["ask"]) and tp < float(quote["bid"]))):
            return {"accepted": False, "status": "REJECTED", "reason": "INVALID_SL_TP_DIRECTION"}
        minimum_stop = float(spec.get("trade_stops_level") or 0) * float(spec["point"])
        stop_distance = (float(quote["bid"]) - sl) if is_buy else (sl - float(quote["ask"]))
        target_distance = (tp - float(quote["ask"])) if is_buy else (float(quote["bid"]) - tp)
        if (stop_distance < minimum_stop or target_distance < minimum_stop):
            return {"accepted": False, "status": "REJECTED", "reason": "BROKER_MIN_STOP_DISTANCE"}
        constants = self._mt5
        filling = self._filling_type(spec)
        if filling is None:
            return {"accepted": False, "status": "REJECTED", "reason": "BROKER_FILLING_MODE_UNSUPPORTED"}
        request = {"action": constants.TRADE_ACTION_DEAL, "symbol": symbol, "volume": volume,
                   "type": constants.ORDER_TYPE_BUY if is_buy else constants.ORDER_TYPE_SELL,
                   "price": price, "sl": round(sl, int(spec["digits"])), "tp": round(tp, int(spec["digits"])),
                   "deviation": int(os.getenv("MT5_MAX_DEVIATION_POINTS", "20")),
                   "magic": int(os.getenv("MT5_DEMO_MAGIC", "813047")),
                   "comment": "G13-" + str(client_id)[:24],
                   "type_time": constants.ORDER_TIME_GTC, "type_filling": filling}
        reply = self._send_and_confirm(request, expected_volume=volume)
        if not reply.get("accepted"):
            return reply
        # A successful send is not enough: verify that the resulting live
        # position exposes both server-side protective levels.
        rows = self._mt5.positions_get(symbol=symbol) or ()
        comment = request["comment"]
        match = next((row for row in rows if str(_plain(row).get("comment", "")) == comment), None)
        if match is None and reply.get("order"):
            match = next((row for row in rows if int(_plain(row).get("ticket", 0)) == int(reply["order"])), None)
        if match is None:
            reply.update(status="UNCONFIRMED", protection_confirmed=False,
                         reason="FILLED_ORDER_POSITION_NOT_FOUND")
            return reply
        pos = _plain(match)
        confirmed = (abs(float(pos.get("sl") or 0) - request["sl"]) <= spec["point"] / 2 and
                     abs(float(pos.get("tp") or 0) - request["tp"]) <= spec["point"] / 2)
        reply.update(position=pos.get("ticket"), protection_confirmed=confirmed)
        if not confirmed:
            # Do not report a protected trade if broker omitted requested SL/TP.
            self.close_position(str(pos.get("ticket")))
            reply.update(status="UNPROTECTED", accepted=False,
                         reason="SERVER_SIDE_SL_TP_NOT_CONFIRMED")
        return reply

    def _send_and_confirm(self, request: Dict[str, Any], expected_volume: float = 0) -> Dict[str, Any]:
        result = self._mt5.order_send(request)
        if result is None:
            return {"accepted": False, "status": "REJECTED", "reason": "NO_BROKER_RESPONSE"}
        raw = _plain(result)
        done = getattr(self._mt5, "TRADE_RETCODE_DONE", 10009)
        partial = getattr(self._mt5, "TRADE_RETCODE_DONE_PARTIAL", 10010)
        code = raw.get("retcode")
        accepted = code in (done, partial)
        filled = float(raw.get("volume") or 0) if accepted else 0.0
        return {"accepted": accepted, "status": "FILLED" if accepted and code == done else
                ("PARTIAL" if accepted else "REJECTED"), "retcode": code,
                "order": raw.get("order"), "deal": raw.get("deal"), "volume": filled,
                "expected_volume": expected_volume, "price": raw.get("price"),
                "comment": raw.get("comment"), "broker_reply": raw}

    def _filling_type(self, spec: Dict[str, Any]) -> Optional[int]:
        supported = int(spec.get("filling_mode") or 0)
        if supported & int(getattr(self._mt5, "SYMBOL_FILLING_IOC", 2)):
            return self._mt5.ORDER_FILLING_IOC
        if supported & int(getattr(self._mt5, "SYMBOL_FILLING_FOK", 1)):
            return self._mt5.ORDER_FILLING_FOK
        return None

    def modify_stop(self, position_id: str, stop_loss: float) -> Dict[str, Any]:
        return self.modify_position(position_id, stop_loss=stop_loss)

    def modify_position(self, position_id: str, *, stop_loss: Optional[float] = None,
                        take_profit: Optional[float] = None) -> Dict[str, Any]:
        self._require_connection()
        rows = self._mt5.positions_get(ticket=int(position_id)) or ()
        if not rows:
            return {"accepted": False, "reason": "POSITION_NOT_FOUND"}
        position = _plain(rows[0])
        spec = self.symbol_info(position["symbol"])
        desired_sl = float(position.get("sl") or 0) if stop_loss is None else float(stop_loss)
        desired_tp = float(position.get("tp") or 0) if take_profit is None else float(take_profit)
        if stop_loss is not None:
            quote = self.quote(position["symbol"])
            point = float(spec["point"])
            freeze = float(spec.get("trade_freeze_level") or 0) * point
            stop_level = float(spec.get("trade_stops_level") or 0) * point
            is_buy = position.get("type") == getattr(self._mt5, "POSITION_TYPE_BUY", 0)
            distance = float(quote["bid"]) - desired_sl if is_buy else desired_sl - float(quote["ask"])
            if distance <= max(freeze, stop_level):
                return {"accepted": False, "stop_loss": position.get("sl"),
                        "reason": "BROKER_STOP_OR_FREEZE_DISTANCE"}
        request = {"action": self._mt5.TRADE_ACTION_SLTP, "symbol": position["symbol"],
                   "position": int(position_id), "sl": round(desired_sl, int(spec["digits"])),
                   "tp": round(desired_tp, int(spec["digits"]))}
        result = self._mt5.order_send(request)
        if result is None or _plain(result).get("retcode") != getattr(self._mt5, "TRADE_RETCODE_DONE", 10009):
            return {"accepted": False, "reason": "BROKER_REJECTED_SL_CHANGE", "broker_reply": _plain(result)}
        verified = self._mt5.positions_get(ticket=int(position_id)) or ()
        actual = float(_plain(verified[0]).get("sl") or 0) if verified else 0
        actual_tp = float(_plain(verified[0]).get("tp") or 0) if verified else 0
        accepted = (abs(actual - request["sl"]) <= float(spec["point"]) / 2 and
                    abs(actual_tp - request["tp"]) <= float(spec["point"]) / 2)
        return {"accepted": accepted, "stop_loss": actual if accepted else None,
                "reason": None if accepted else "SL_CHANGE_NOT_VISIBLE_ON_SERVER"}

    def close_position(self, position_id: str) -> Dict[str, Any]:
        self._require_connection()
        rows = self._mt5.positions_get(ticket=int(position_id)) or ()
        if not rows:
            return {"accepted": False, "reason": "POSITION_NOT_FOUND"}
        p = _plain(rows[0])
        quote = self.quote(p["symbol"])
        fill = self._filling_type(self.symbol_info(p["symbol"]))
        if fill is None:
            return {"accepted": False, "reason": "BROKER_FILLING_MODE_UNSUPPORTED"}
        buy_type = getattr(self._mt5, "POSITION_TYPE_BUY", 0)
        is_buy = p.get("type") == buy_type
        request = {"action": self._mt5.TRADE_ACTION_DEAL, "symbol": p["symbol"], "position": int(position_id),
                   "volume": float(p["volume"]), "type": self._mt5.ORDER_TYPE_SELL if is_buy else self._mt5.ORDER_TYPE_BUY,
                   "price": float(quote["bid"] if is_buy else quote["ask"]),
                   "deviation": int(os.getenv("MT5_MAX_DEVIATION_POINTS", "20")),
                   "magic": int(os.getenv("MT5_DEMO_MAGIC", "813047")),
                   "type_time": self._mt5.ORDER_TIME_GTC, "type_filling": fill}
        reply = self._send_and_confirm(request, expected_volume=float(p["volume"]))
        if reply.get("accepted"):
            remaining_rows = self._mt5.positions_get(ticket=int(position_id)) or ()
            remaining = float(_plain(remaining_rows[0]).get("volume") or 0) if remaining_rows else 0.0
            reply.update(position_closed=remaining <= 1e-9, remaining_volume=remaining,
                         close_confirmed=remaining < float(p["volume"]))
            if not reply["close_confirmed"]:
                reply.update(accepted=False, status="UNCONFIRMED", reason="CLOSE_NOT_CONFIRMED_BY_POSITION_READBACK")
        return reply

    def order_history(self, since: datetime, until: datetime, symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        self._require_connection()
        rows = self._mt5.history_orders_get(since, until) or ()
        return [r for r in (_plain(x) for x in rows) if not symbol or r.get("symbol") == symbol]
