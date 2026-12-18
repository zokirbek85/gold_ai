"""Separate, expiring arming gate for automated Exness demo execution."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict


def account_fingerprint(login: str, server: str) -> str:
    return hashlib.sha256(f"{login}|{server}".encode()).hexdigest()


def risk_fingerprint() -> str:
    from dataclasses import asdict
    from execution.risk import RiskPolicy
    return hashlib.sha256(json.dumps(asdict(RiskPolicy()), sort_keys=True).encode()).hexdigest()


def validation_record(login: str, server: str, *, validated_at: str) -> Dict[str, Any]:
    """Build the non-secret marker written only by the successful round-trip CLI."""
    return {"validation_status": "passed", "live_execution": False,
            "server": server, "account_fingerprint": account_fingerprint(login, server),
            "risk_fingerprint": risk_fingerprint(), "validated_at": validated_at}


def demo_arming_status() -> Dict[str, Any]:
    path = os.getenv("MT5_DEMO_VALIDATION_FILE", "").strip()
    armed_flag = os.getenv("MT5_DEMO_AUTO_ARMED", "false").lower() in ("1", "true", "yes")
    result = {"armed": False, "reason": "AUTO_ARM_FLAG_OFF", "validated_at": None}
    if not armed_flag:
        return result
    if not path or not os.path.isfile(path):
        result["reason"] = "VALIDATION_RECORD_MISSING"
        return result
    try:
        with open(path, encoding="utf-8") as handle:
            record = json.load(handle)
        login, server = os.getenv("MT5_LOGIN", "").strip(), os.getenv("MT5_SERVER", "").strip()
        stamp = datetime.fromisoformat(str(record.get("validated_at", "")).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        age_days = (datetime.now(timezone.utc) - stamp.astimezone(timezone.utc)).total_seconds() / 86400
        if record.get("validation_status") != "passed" or record.get("live_execution") is not False:
            result["reason"] = "VALIDATION_NOT_PASSED"
        elif record.get("server") != server or record.get("account_fingerprint") != account_fingerprint(login, server):
            result["reason"] = "DEMO_ACCOUNT_CHANGED"
        elif record.get("risk_fingerprint") != risk_fingerprint():
            result["reason"] = "RISK_POLICY_CHANGED"
        elif age_days < 0 or age_days > 30:
            result["reason"] = "VALIDATION_EXPIRED"
        else:
            return {"armed": True, "reason": "VALIDATED_DEMO_AUTO_ARMED",
                    "validated_at": stamp.isoformat()}
    except (OSError, ValueError, TypeError):
        result["reason"] = "VALIDATION_RECORD_INVALID"
    return result


def demo_armed() -> bool:
    return (os.getenv("MT5_DEMO_EXECUTION_ENABLED", "false").lower() in ("1", "true", "yes")
            and demo_arming_status()["armed"])
