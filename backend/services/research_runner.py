"""
Weekly automatic laboratory (Sunday, market closed).

Downloads fresh H1 history for every instrument, re-runs the pre-registered
cross-asset study (strategy.cross_lab — frozen parameters, random control,
fixed acceptance), stores the result in ``research_runs``, refreshes each
stream's lab reference (control p90 used by the automatic promotion threshold)
and sends a short Telegram summary.

The lab never promotes anything by itself: promotion is decided only by
FORWARD results (services.shadow.review). The lab keeps the reference numbers
current and shows when the historical picture changes.

H4 files are resampled from H1 (labels and closes identical to the live
decision frames). Twelvedata: ~9 requests per instrument, 8 s apart.
"""
from __future__ import annotations

import csv
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

import httpx
import pandas as pd

log = logging.getLogger(__name__)

DATA_DIR = os.environ.get("RESEARCH_DATA_DIR", "/app/research_data")
PAGES = 9


def _download(symbol_td: str, out: str, api_key: str, pages: int = PAGES, pause: float = 8.0) -> int:
    rows: Dict[str, dict] = {}
    end = None
    for _ in range(pages):
        params = {"symbol": symbol_td, "interval": "1h", "outputsize": 5000, "apikey": api_key, "format": "JSON",
                  "timezone": "UTC", "order": "desc"}
        if end:
            params["end_date"] = end
        d = httpx.get("https://api.twelvedata.com/time_series", params=params, timeout=60).json()
        if d.get("status") == "error":
            raise RuntimeError(f"Twelvedata {symbol_td}: {d.get('code')} {str(d.get('message'))[:100]}")
        vals = d.get("values", [])
        for v in vals:
            rows[v["datetime"]] = v
        if len(vals) < 5000:
            break
        end = vals[-1]["datetime"]
        time.sleep(pause)
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["timestamp", "open", "high", "low", "close", "volume"])
        for k in sorted(rows):
            v = rows[k]
            w.writerow([k, v["open"], v["high"], v["low"], v["close"], v.get("volume", 0) or 0])
    return len(rows)


def _h4_from_h1(src: str, dst: str) -> None:
    from strategy.research import resample
    df = pd.read_csv(src, parse_dates=["timestamp"])
    resample(df, 240).to_csv(dst, index=False)


def run(db, now: Optional[datetime] = None, download: bool = True, data_dir: str = DATA_DIR,
        notify: Optional[Callable[[str], Any]] = None, pause: float = 8.0) -> Dict[str, Any]:
    from models.system import ResearchRun, StrategyStream
    from services.market_service import TD_SYMBOL_MAP, _get_api_key
    from services.watchdog import md
    from strategy import cross_lab

    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    if notify is None:
        from services.telegram_service import broadcast as notify
    run_row = ResearchRun(kind="cross_lab_weekly", status="running")
    db.add(run_row)
    db.commit()
    try:
        os.makedirs(data_dir, exist_ok=True)
        if download:
            key = _get_api_key()
            if not key:
                raise RuntimeError("TWELVEDATA_API_KEY yo'q")
            for sym, inst in cross_lab.INSTRUMENTS.items():
                h1 = os.path.join(data_dir, f"{inst['prefix']}_1h.csv")
                n = _download(TD_SYMBOL_MAP.get(sym, sym), h1, key, pause=pause)
                _h4_from_h1(h1, os.path.join(data_dir, f"{inst['prefix']}_4h.csv"))
                log.info("research: %s %d H1 bars", sym, n)
                time.sleep(pause)
        out = cross_lab.run_study(data_dir, now, log=log.info)
        pairs = {}
        for strat, per in out["results"].items():
            for sym, r in per.items():
                t = r["test"]
                pairs[f"{strat}/{sym}"] = {"test_trades": t["trades"], "test_expectancy_r": t["expectancy_r"],
                                           "test_ci95": t["expectancy_r_ci95"], "control_p90": r["control_test"]["p90"],
                                           "passed": r["acceptance"]["passed"],
                                           "failed": [k for k, v in r["acceptance"]["checks"].items() if not v]}
                s = db.query(StrategyStream).filter_by(strategy=strat, symbol=sym).first()
                if s is not None:
                    s.control_p90_r = r["control_test"]["p90"]
                    s.lab_test_expectancy_r = t["expectancy_r"]
                    s.lab_passed = str(bool(r["acceptance"]["passed"])).lower()
        summary = {"generated_at": out["generated_at"], "pairs": pairs, "by_strategy": out["summary"],
                   "data": {k: v["h1"] for k, v in out["instruments"].items()}}
        run_row.status, run_row.summary = "ok", json.dumps(summary, default=str)
        db.commit()
        passed = [k for k, v in pairs.items() if v["passed"]]
        robust = [k for k, v in out["summary"].items() if v["robust"]]
        notify(f"🔬 *Haftalik laboratoriya*: {len(pairs)} ta strategiya×instrument qayta tekshirildi.\n"
               f"Qabul mezonlaridan o'tgan: {md(', '.join(passed)) if passed else 'yo‘q'}\n"
               f"Robust (≥2 instrument): {md(', '.join(robust)) if robust else 'yo‘q'}\n"
               "_Paper'ga o'tkazish faqat forward natija bo'yicha avtomatik hal qilinadi._")
        return summary
    except Exception as exc:
        db.rollback()
        run_row.status, run_row.error = "failed", f"{type(exc).__name__}: {exc}"[:500]
        db.commit()
        log.exception("weekly research failed")
        try:
            notify(f"⚠️ Haftalik laboratoriya xato bilan tugadi: {md(run_row.error)}")
        except Exception:
            pass
        raise
