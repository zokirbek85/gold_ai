#!/usr/bin/env python3
"""Secrets-safe Windows/Exness MT5 preflight; order sending is opt-in and separate."""
from __future__ import annotations

import argparse
import json
import os
import platform
import struct
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))


def discover_terminal() -> Optional[str]:
    env_path = os.getenv("MT5_TERMINAL_PATH", "").strip()
    candidates = [env_path,
        r"C:\Program Files\MetaTrader 5\terminal64.exe",
        r"C:\Program Files\Exness MT5\terminal64.exe",
        str(Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "MetaTrader 5" / "terminal64.exe")]
    if os.name == "nt":
        try:
            import winreg
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for base in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                             r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"):
                    try:
                        root = winreg.OpenKey(hive, base)
                    except OSError:
                        continue
                    for idx in range(winreg.QueryInfoKey(root)[0]):
                        try:
                            child = winreg.OpenKey(root, winreg.EnumKey(root, idx))
                            name = str(winreg.QueryValueEx(child, "DisplayName")[0])
                            loc = str(winreg.QueryValueEx(child, "InstallLocation")[0])
                            if "exness" in name.casefold() or "metatrader 5" in name.casefold():
                                candidates.append(str(Path(loc) / "terminal64.exe"))
                        except OSError:
                            pass
        except ImportError:
            pass
    return next((str(Path(p)) for p in candidates if p and Path(p).is_file()), None)


def _check(ok: bool, detail: str) -> Dict[str, Any]:
    return {"passed": bool(ok), "detail": detail}


def _utc_tick(quote: Dict[str, Any]) -> Optional[datetime]:
    try:
        epoch = float(quote.get("time_msc", 0)) / 1000 if quote.get("time_msc") else float(quote.get("time", 0))
        return datetime.fromtimestamp(epoch, timezone.utc) if epoch > 0 else None
    except (TypeError, ValueError, OSError):
        return None


def run_preflight() -> Dict[str, Any]:
    terminal_path = discover_terminal()
    if terminal_path:
        os.environ["MT5_TERMINAL_PATH"] = terminal_path
    # This command is strictly read-only; it never sets the demo order-session flag.
    os.environ["MT5_READONLY_ENABLED"] = "true"
    pyver = platform.python_version()
    result: Dict[str, Any] = {"created_at": datetime.now(timezone.utc).isoformat(),
        "host": {"os": platform.platform(), "python": pyver, "architecture_bits": struct.calcsize("P") * 8},
        "terminal_path": Path(terminal_path).name if terminal_path else None, "checks": {}, "account": None,
        "symbol": None, "live_execution": False, "preflight_passed": False}
    version = sys.version_info
    try:
        win_build = int(sys.getwindowsversion().build) if os.name == "nt" else 0
    except AttributeError:
        win_build = 0
    is_windows_11 = os.name == "nt" and platform.system() == "Windows" and (platform.release() == "11" or win_build >= 22000)
    result["checks"]["windows_11"] = _check(is_windows_11,
        "Windows 11 x64 is required for MT5 Python integration")
    result["checks"]["python_compatibility"] = _check(
        platform.python_implementation() == "CPython" and version.major == 3 and 9 <= version.minor <= 14 and struct.calcsize("P") == 8,
        "Use 64-bit CPython 3.9–3.14; Python 3.11 x64 is the project deployment recommendation")
    result["checks"]["terminal_present"] = _check(bool(terminal_path), "MT5 terminal64.exe discovered")
    password_file = os.getenv("MT5_PASSWORD_FILE", "").strip()
    password_available = bool(os.getenv("MT5_PASSWORD")) or bool(password_file and Path(password_file).is_file()
                              and Path(password_file).stat().st_size > 0)
    result["checks"]["credentials_configured"] = _check(
        bool(os.getenv("MT5_LOGIN", "").isdigit() and os.getenv("MT5_SERVER") and password_available),
        "MT5 login/password source/server present; values are withheld")
    try:
        import MetaTrader5 as mt5
        result["mt5_package"] = {"available": True, "version": getattr(mt5, "__version__", None)}
    except ImportError:
        result["mt5_package"] = {"available": False}
        result["checks"]["mt5_package"] = _check(False, "Install the official MetaTrader5 wheel in the Windows venv")
        return result
    if os.name != "nt" or not terminal_path:
        result["checks"]["terminal_connection"] = _check(False, "Preflight must run on the Windows host with an installed terminal")
        return result
    from execution.mt5 import broker_snapshot
    from execution.mt5_terminal import MT5TerminalGateway
    gateway = MT5TerminalGateway(mt5)
    if not gateway.connect():
        result["checks"]["terminal_connection"] = _check(False, "MT5 initialize/account connection failed; see terminal error locally")
        try:
            last_error = mt5.last_error()
            result["mt5_last_error_code"] = last_error[0] if isinstance(last_error, (tuple, list)) else None
        except Exception:
            result["mt5_last_error_code"] = None
        return result
    result["checks"]["terminal_connection"] = _check(gateway.connected(), "Connected to the local MT5 terminal")
    try:
        snap = broker_snapshot(gateway, "XAUUSD")
        account, spec, quote = snap["account"], snap["symbol_spec"], snap["quote"]
        server = str(account.get("server", ""))
        company = str(account.get("company", ""))
        demo = account.get("trade_mode") == getattr(mt5, "ACCOUNT_TRADE_MODE_DEMO", 0)
        exness = "exness" in server.casefold() or "exness" in company.casefold()
        tick_time = _utc_tick(quote)
        tick_age = (datetime.now(timezone.utc) - tick_time).total_seconds() if tick_time else None
        checks = result["checks"]
        checks["exness_identity"] = _check(exness, "Broker company/server identifies Exness" if exness else "Not identified as Exness")
        checks["demo_account"] = _check(demo, "MT5 account trade mode is DEMO" if demo else "Account trade mode is not DEMO")
        checks["account_currency"] = _check(str(account.get("currency", "")).upper() == "USD",
            "Account currency is USD" if str(account.get("currency", "")).upper() == "USD" else "Risk Engine requires USD account currency")
        checks["margin_info"] = _check(all(account.get(k) is not None for k in ("margin", "margin_free", "margin_level")),
            "Margin, free margin, and margin level read from MT5")
        checks["balance_equity"] = _check(all(account.get(k) is not None and float(account[k]) > 0 for k in ("balance", "equity")),
            "Balance and equity read from MT5")
        checks["xauusd"] = _check(spec.get("broker_symbol", "").casefold() == "xauusd", str(spec.get("broker_symbol")))
        checks["tick_freshness"] = _check(tick_age is not None and -5 <= tick_age <= 30,
            "Last Bid/Ask tick is at most 30 seconds old" if tick_age is not None else "Tick timestamp missing")
        for key in ("trade_tick_size", "trade_tick_value_loss", "trade_contract_size", "volume_min",
                    "volume_max", "volume_step", "trade_stops_level", "trade_freeze_level", "point"):
            val = spec.get(key)
            result["checks"][key] = _check(val is not None and float(val) >= 0 and
                (float(val) > 0 if key not in ("trade_stops_level", "trade_freeze_level") else True),
                "Available from MT5" if val is not None else "Missing from symbol specification")
        spread_points = snap.get("spread_points")
        result["checks"]["spread"] = _check(spread_points is not None and spread_points >= 0,
                                              "Current MT5 spread in points" if spread_points is not None else "Missing")
        commission = snap.get("commission_per_lot_round_turn")
        result["checks"]["commission"] = _check(commission is not None,
            "Estimated from completed MT5 round-turn deals" if commission is not None else "No completed deals to estimate; execution remains blocked")
        result["symbol"] = {"name": spec.get("broker_symbol"),
            "bid": quote.get("bid"), "ask": quote.get("ask"), "last_tick_utc": tick_time.isoformat() if tick_time else None,
            "spread_points": spread_points, "trade_tick_size": spec.get("trade_tick_size"),
            "trade_tick_value_loss": spec.get("trade_tick_value_loss"),
            "contract_size": spec.get("trade_contract_size"), "volume_min": spec.get("volume_min"),
            "volume_max": spec.get("volume_max"), "volume_step": spec.get("volume_step"),
            "stops_level": spec.get("trade_stops_level"), "freeze_level": spec.get("trade_freeze_level"),
            "commission_per_lot_round_turn": commission}
        result["account"] = {"company": company, "server": server, "trade_mode": "DEMO" if demo else "NON_DEMO",
            "currency": account.get("currency"), "balance": account.get("balance"),
            "equity": account.get("equity"), "margin": account.get("margin"),
            "margin_free": account.get("margin_free"), "margin_level": account.get("margin_level")}
    except Exception as exc:
        result["checks"]["snapshot"] = _check(False, f"{type(exc).__name__}: broker snapshot unavailable")
    finally:
        try: mt5.shutdown()
        except Exception: pass
    required = ("windows_11", "python_compatibility", "terminal_present", "credentials_configured",
                "terminal_connection", "exness_identity", "demo_account", "account_currency", "margin_info",
                "balance_equity", "xauusd", "tick_freshness",
                "trade_tick_size", "trade_tick_value_loss", "trade_contract_size", "volume_min",
                "volume_max", "volume_step", "trade_stops_level", "trade_freeze_level", "spread", "commission")
    result["preflight_passed"] = all(result["checks"].get(k, {}).get("passed") for k in required)
    return result


def render_markdown_report(result: Dict[str, Any]) -> str:
    """Render only fields produced by the secrets-safe preflight serializer."""
    lines = ["# Windows MT5 preflight diagnostic", "",
             f"- Created: `{result.get('created_at', 'unknown')}`",
             f"- Preflight passed: **{bool(result.get('preflight_passed'))}**",
             f"- Live execution: **OFF**",
             f"- Host: `{result.get('host', {}).get('os', 'unknown')}`",
             f"- Python: `{result.get('host', {}).get('python', 'unknown')}` ({result.get('host', {}).get('architecture_bits', 'unknown')}-bit)",
             f"- Terminal: `{result.get('terminal_path') or 'not found'}`",
             f"- MetaTrader5 package: `{(result.get('mt5_package') or {}).get('available', False)}`", "",
             "## Checks", "", "| Check | Result | Detail |", "| --- | --- | --- |"]
    for name, check in result.get("checks", {}).items():
        detail = str(check.get("detail", "")).replace("|", "\\|").replace("\n", " ")
        lines.append(f"| `{name}` | {'PASS' if check.get('passed') else 'FAIL'} | {detail} |")
    account = result.get("account") or {}
    symbol = result.get("symbol") or {}
    if account:
        lines.extend(["", "## Account", "", "| Field | Value |", "| --- | --- |"])
        for name in ("company", "server", "trade_mode", "currency", "balance", "equity", "margin", "margin_free", "margin_level"):
            if name in account:
                lines.append(f"| `{name}` | `{account[name]}` |")
    if symbol:
        lines.extend(["", "## XAUUSD", "", "| Field | Value |", "| --- | --- |"])
        for name, value in symbol.items():
            lines.append(f"| `{name}` | `{value}` |")
    validation = result.get("demo_validation")
    if validation:
        lines.extend(["", "## Controlled demo validation", "", f"- Result: **{validation.get('roundtrip', 'not_run')}**",
                      f"- Server SL acknowledged: **{validation.get('stop_acknowledged', False)}**",
                      f"- Trailing acknowledged: **{validation.get('trailing_acknowledged', False)}**",
                      f"- Close acknowledged: **{validation.get('close_acknowledged', False)}**",
                      f"- Deal P/L: `{validation.get('deal_pnl', 'not available')}`"])
    lines.extend(["", "> This diagnostic does not authorize LIVE trading. A failed or incomplete DEMO verification must not be treated as successful.", ""])
    return "\n".join(lines)


def _emergency_stop_clear(db) -> bool:
    from models.system import SystemState
    row = db.query(SystemState).filter_by(key="execution.emergency_stop").first()
    return not row or row.value != "true"


def run_roundtrip(preflight: Dict[str, Any], trailing_timeout: int) -> Dict[str, Any]:
    """One explicitly confirmed, risk-sized demo open→trail→close validation."""
    if not preflight.get("preflight_passed"):
        raise RuntimeError("Preflight did not pass")
    if os.getenv("MT5_DEMO_EXECUTION_ENABLED", "false").lower() not in ("1", "true", "yes"):
        raise RuntimeError("MT5_DEMO_EXECUTION_ENABLED must be true for this one-off validation")
    if os.getenv("MT5_DEMO_AUTO_ARMED", "false").lower() in ("1", "true", "yes"):
        raise RuntimeError("Disarm scheduler auto execution before the one-off validation run")
    os.environ["MT5_DEMO_VALIDATION_SESSION"] = "true"  # child process only; never starts the scheduler
    from database import SessionLocal
    from execution.demo import submit_signal
    from execution.demo_arming import validation_record
    from execution.mt5 import broker_snapshot, confirmed_deal_pnl
    from execution.mt5_demo_terminal import MT5DemoExecutionAdapter
    from execution.risk import RiskPolicy, RiskState, evaluate_order
    from models.execution import ExecutionOrder
    from models.system import SystemState
    import MetaTrader5 as mt5

    gateway = MT5DemoExecutionAdapter(mt5)
    if not gateway.connect():
        raise RuntimeError("Demo execution adapter could not verify the Exness demo account")
    db = SessionLocal()
    trade_result = None
    output: Dict[str, Any] = {"roundtrip": "started", "stop_acknowledged": False,
                              "trailing_acknowledged": False, "close_acknowledged": False,
                              "deal_pnl": None}
    position_ticket = None
    try:
        if not _emergency_stop_clear(db):
            raise RuntimeError("Emergency Stop is active; validation order was not sent")
        snap = broker_snapshot(gateway)
        account, quote, spec = snap["account"], snap["quote"], snap["symbol_spec"]
        if not account.get("trade_mode") == getattr(mt5, "ACCOUNT_TRADE_MODE_DEMO", 0):
            raise RuntimeError("Runtime recheck refused a non-demo account")
        if gateway.open_positions("XAUUSD"):
            raise RuntimeError("Close all XAUUSD demo positions before controlled round-trip validation")
        now = datetime.now(timezone.utc)
        point = float(spec["point"])
        distance = max(float(spec.get("trade_stops_level") or 0) * point * 3,
                       (float(quote["ask"]) - float(quote["bid"])) * 4, 1.0)
        entry = float(quote["ask"])
        stop, target = entry - distance, entry + 2 * distance
        # Preflight the exact order with the shared Risk Engine; submit_signal
        # repeats the same checks immediately before order_send.
        policy = RiskPolicy()
        equity = float(account.get("equity") or 0)
        sizing = evaluate_order(side="BUY", entry=entry, stop_loss=stop,
            state=RiskState(equity=equity, day_start_equity=equity, week_start_equity=equity,
                high_water_equity=equity, feed_healthy=True,
                account_currency=str(account.get("currency", "USD"))),
            symbol_spec=spec, spread_points=snap.get("spread_points"),
            commission_per_lot_round_turn=snap.get("commission_per_lot_round_turn"), policy=policy)
        output["risk_precheck"] = sizing.to_dict()
        if not sizing.approved:
            raise RuntimeError("Risk Engine rejected validation order: " + ",".join(sizing.reasons))
        # Interactive confirmation prevents a copied CLI command silently trading.
        print("Verified account is Exness DEMO. This sends one risk-sized XAUUSD BUY and closes it.")
        if not sys.stdin.isatty() or input("Type EXNESS DEMO ROUNDTRIP to continue: ").strip() != "EXNESS DEMO ROUNDTRIP":
            raise RuntimeError("Interactive demo-order confirmation was not provided")
        signal_key = "G14-VALIDATION-" + now.strftime("%Y%m%dT%H%M%S")
        trade_result = submit_signal(db, gateway,
            signal={"direction": "BUY", "stop_loss": stop, "take_profit": target},
            signal_key=signal_key, now=now.replace(tzinfo=None))
        output["open"] = trade_result
        output["risk"] = trade_result.get("risk")
        if trade_result.get("status") != "filled" or not trade_result.get("protection_confirmed"):
            raise RuntimeError("Broker did not confirm a protected full fill: " + str(trade_result.get("reason")))
        position_ticket = str(trade_result.get("ticket"))
        output["stop_acknowledged"] = True
        output["server_stop_loss"] = stop
        output["server_take_profit"] = target
        from execution.demo import manage_positions
        deadline = time.monotonic() + max(10, min(trailing_timeout, 900))
        while time.monotonic() < deadline:
            monitor = manage_positions(db, gateway)
            row = next((p for p in monitor.get("managed", []) if str(p.get("ticket")) == position_ticket), None)
            if row and row.get("protected"):
                output["trailing_acknowledged"] = True
                output["trailing"] = row
                break
            if not any(str(p.get("ticket")) == position_ticket for p in gateway.open_positions("XAUUSD")):
                raise RuntimeError("Position closed before trailing stop could be acknowledged")
            time.sleep(1)
        if not output["trailing_acknowledged"]:
            raise RuntimeError("+$0.50 net trailing activation was not reached before timeout")
        close = gateway.close_position(position_ticket)
        output["close_acknowledged"] = bool(close.get("accepted") and close.get("close_confirmed"))
        output["close"] = {k: close.get(k) for k in ("accepted", "status", "close_confirmed", "remaining_volume", "reason")}
        if not output["close_acknowledged"]:
            raise RuntimeError("Broker did not confirm full position close")
        for _ in range(30):
            pnl = confirmed_deal_pnl(gateway, int(position_ticket), now - __import__("datetime").timedelta(minutes=2),
                                     datetime.now(timezone.utc), "XAUUSD")
            if pnl:
                output["deal_pnl"] = pnl
                break
            time.sleep(1)
        if not output["deal_pnl"]:
            raise RuntimeError("MT5 deal history did not confirm final P/L")
        db.query(ExecutionOrder).filter_by(signal_key=signal_key).update({"realized_pnl": output["deal_pnl"]["net_pnl"],
            "status": "CLOSED", "closed_at": datetime.now(timezone.utc).replace(tzinfo=None)})
        db.commit()
        output["roundtrip"] = "passed"
        output["validation_record"] = validation_record(str(account["login"]), str(account["server"]),
                                                        validated_at=datetime.now(timezone.utc).isoformat())
    except Exception as exc:
        db.rollback()
        output["roundtrip"] = "failed"
        # Exception text from DB/MT5 libraries can include connection details.
        output["error"] = type(exc).__name__ + ": validation step failed; secrets omitted"
        # Best-effort cleanup, still report close status honestly.
        if position_ticket:
            try:
                reply = gateway.close_position(position_ticket)
                output["cleanup_close"] = {"accepted": reply.get("accepted"),
                                           "close_confirmed": reply.get("close_confirmed")}
            except Exception:
                output["cleanup_close"] = {"accepted": False, "close_confirmed": False}
    finally:
        db.close()
        try: mt5.shutdown()
        except Exception: pass
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="Secrets-free output JSON path")
    parser.add_argument("--markdown-report", type=Path, help="Secrets-free Markdown report path (defaults beside JSON)")
    parser.add_argument("--execute-roundtrip", action="store_true", help="Explicitly authorize one demo validation round-trip")
    parser.add_argument("--trailing-timeout", type=int, default=180, help="Seconds to wait for +$0.50 net trailing trigger")
    args = parser.parse_args()
    os.chdir(ROOT)
    if args.execute_roundtrip and not os.getenv("MT5_DEMO_VALIDATION_FILE"):
        os.environ["MT5_DEMO_VALIDATION_FILE"] = str(ROOT / "reports" / "mt5_demo_validation.json")
    result = run_preflight()
    if args.execute_roundtrip:
        try:
            result["demo_validation"] = run_roundtrip(result, args.trailing_timeout)
        except Exception as exc:
            result["demo_validation"] = {"roundtrip": "not_run", "error": type(exc).__name__ + ": validation not completed; secrets omitted"}
        marker_path = os.getenv("MT5_DEMO_VALIDATION_FILE", "").strip()
        if marker_path:
            marker = Path(marker_path)
            if (result.get("demo_validation") or {}).get("roundtrip") == "passed":
                record = result["demo_validation"].pop("validation_record")
                try:
                    marker.parent.mkdir(parents=True, exist_ok=True)
                    marker.write_text(json.dumps(record, indent=2), encoding="utf-8")
                    result["demo_validation"]["validation_record_written"] = True
                except OSError:
                    result["demo_validation"]["roundtrip"] = "passed_marker_write_failed"
                    result["demo_validation"]["validation_record_written"] = False
            else:
                # A failed revalidation invalidates any older arming record.
                try: marker.unlink(missing_ok=True)
                except OSError: pass
                result["demo_validation"]["validation_record_written"] = False
    result["auto_arming"] = {"enabled": False, "note": "Requires successful roundtrip, matching validation record, and separate MT5_DEMO_AUTO_ARMED=true"}
    dest = args.report or ROOT / "reports" / ("g14_mt5_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    markdown_dest = args.markdown_report or dest.with_suffix(".md")
    markdown_dest.parent.mkdir(parents=True, exist_ok=True)
    markdown_dest.write_text(render_markdown_report(result), encoding="utf-8")
    print(json.dumps({"report": str(dest), "markdown_report": str(markdown_dest), "preflight_passed": result.get("preflight_passed", False),
                      "demo_roundtrip": (result.get("demo_validation") or {}).get("roundtrip", "not_requested"),
                      "live_execution": False}, indent=2))
    return 0 if result.get("preflight_passed") and (not args.execute_roundtrip or
        ((result.get("demo_validation") or {}).get("roundtrip") == "passed" and
         (result.get("demo_validation") or {}).get("validation_record_written") is True)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
