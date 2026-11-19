"""
Automatic forward evaluation of every candidate (strategy × instrument) stream.

Loop (hourly at :02, see services.scheduler):
  1. refresh H1 bars for every instrument (bigger fetch after a sleep/outage)
  2. for each stream, decide on EVERY primary bar that closed since its last
     evaluated bar — after the Mac slept nothing is lost: rules and parameters
     are frozen, so a decision computed late on a bar that closed while asleep is
     exactly the decision the strategy would have made (still out-of-sample)
  3. resolve positions with the backtest's rules (strategy.backtest.simulate
     parity: next-bar-open fill, entry zone when the strategy defines one, SL first
     inside a bar, gap through SL, 48-bar time exit, one position at a time,
     instrument costs)
  4. promotion / demotion — automatic, pre-registered:
       shadow|demoted → paper : ≥ 30 forward trades (since start / since demotion),
                                CI95 lower bound > 0 and expectancy above
                                max(0, lab random-control p90)
       paper → demoted         : strategy.health SUSPENDED on trades since promotion
                                (reference = the forward stats it was promoted on)
     Paper streams send their signals and results to Telegram and count in the
     paper portfolio. Real-money trading is NEVER switched on here.

Instruments and frozen strategies come from strategy.cross_lab. FX prices are
scaled (pips) inside the decision step only; stored levels are real prices.
"""
from __future__ import annotations

import json
import logging
import math
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models.shadow import ShadowSignal
from models.system import StrategyStream, SystemState
from sqlalchemy import or_

_FORWARD = or_(ShadowSignal.mode.is_(None), ShadowSignal.mode != "history")   # promotion uses forward rows only

log = logging.getLogger(__name__)

MIN_FORWARD_TRADES = 30
CATCH_UP = timedelta(days=7)
H1_HISTORY = 9000            # raw H1 rows (incl. flat weekend bars) ≈ 270 trading days: D1 EMA-200 + slope
BACKFILL_PAGES = 2           # 2 × 5000 H1 bars from Twelvedata on first run
RISK_PCT = 0.5               # paper portfolio sizing (same as RiskConfig default)

# Lab (docs/research/cross_lab.json, test period) — replaced by the weekly lab run.
INITIAL_LAB: Dict[Tuple[str, str], Tuple[Optional[float], Optional[float], bool]] = {
    # (strategy, symbol): (control_p90_r, lab_test_expectancy_r, lab_passed)
    ("trend_pullback", "XAUUSD"): (0.496, 0.47, False), ("trend_pullback", "EURUSD"): (0.393, -0.084, False),
    ("trend_pullback", "GBPUSD"): (0.176, -0.274, False), ("trend_pullback", "USDJPY"): (0.478, 0.078, False),
    ("donchian_break", "XAUUSD"): (0.554, 0.345, False), ("donchian_break", "EURUSD"): (0.28, 0.202, False),
    ("donchian_break", "GBPUSD"): (0.015, -0.102, False), ("donchian_break", "USDJPY"): (0.004, -0.243, False),
    ("squeeze_trend", "XAUUSD"): (0.306, 0.381, False), ("squeeze_trend", "EURUSD"): (0.165, -0.023, False),
    ("squeeze_trend", "GBPUSD"): (-0.045, -0.014, False), ("squeeze_trend", "USDJPY"): (0.055, -0.029, False),
    ("range_fade", "XAUUSD"): (None, None, False), ("range_fade", "EURUSD"): (None, None, False),
    ("range_fade", "GBPUSD"): (None, None, False), ("range_fade", "USDJPY"): (None, None, False),
}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _lab():
    from strategy import cross_lab
    return cross_lab


def _tf_of(strategy: str) -> str:
    return "240" if _lab().STRATEGIES[strategy][0] == "H4" else "60"


def risk_config(symbol: str, scaled: bool):
    from strategy.config import RiskConfig
    inst = _lab().INSTRUMENTS[symbol]
    k = 1.0 if scaled else 1.0 / inst["scale"]
    return replace(RiskConfig(), spread=inst["spread"] * k, slippage=inst["slippage"] * k,
                   max_spread=inst["max_spread"] * k, swap_long=0.0, swap_short=0.0)


# ── streams ──────────────────────────────────────────────────────────────────

def ensure_streams(db: Session) -> List[StrategyStream]:
    have = {(s.strategy, s.symbol): s for s in db.query(StrategyStream).all()}
    for sym in _lab().INSTRUMENTS:
        for strat in _lab().STRATEGIES:
            if (strat, sym) not in have:
                p90, exp, passed = INITIAL_LAB.get((strat, sym), (None, None, False))
                row = StrategyStream(strategy=strat, symbol=sym, timeframe=_tf_of(strat), status="shadow",
                                     status_reason="Boshlang'ich holat: forward kuzatuv", control_p90_r=p90,
                                     lab_test_expectancy_r=exp, lab_passed=str(passed).lower())
                db.add(row)
                have[(strat, sym)] = row
    db.commit()
    return list(have.values())


# ── data ─────────────────────────────────────────────────────────────────────

def _h1(db: Session, symbol: str, n: Optional[int] = H1_HISTORY) -> list:
    from services.signal_cycle import load_candles
    return load_candles(db, symbol, "60", n)


def refresh_data(db: Session, now: datetime, fetch_fn: Optional[Callable] = None) -> Dict[str, int]:
    """Top up H1 for every instrument; full backfill when history is too short."""
    from models.candle import Candle
    from sqlalchemy import func
    real_fetch = fetch_fn is None
    if fetch_fn is None:
        from services.market_service import fetch_and_store as fetch_fn
    out = {}
    for sym in _lab().INSTRUMENTS:
        n, last = db.query(func.count(Candle.id), func.max(Candle.timestamp)).filter(
            Candle.symbol == sym, Candle.timeframe == "60").one()
        if (n or 0) < H1_HISTORY and real_fetch:
            import time
            out[sym] = _backfill(db, sym)   # a rate-limited page simply retries on the next hourly run
            time.sleep(10)                  # Twelvedata free tier: 8 requests / minute
            continue
        if (n or 0) < H1_HISTORY - 500:
            limit = 5000
        else:
            gap_h = (now - last).total_seconds() / 3600 if last else 5000
            limit = int(min(5000, max(5, gap_h + 3)))
        try:
            fetch_fn(db, sym, "60", limit=limit)
            out[sym] = limit
        except Exception:
            db.rollback()
            log.warning("shadow: H1 fetch failed for %s", sym)
    return out


def _backfill(db: Session, symbol: str, pages: int = BACKFILL_PAGES, pause: float = 8.0) -> int:
    """Page H1 history backwards (Twelvedata caps one request at 5000 bars)."""
    import time
    from services.market_service import fetch_twelvedata, upsert_candles
    end, total = None, 0
    for k in range(pages):
        rows = fetch_twelvedata(symbol, "1h", 5000, end_date=end)
        if not rows:
            break
        upsert_candles(db, symbol, "60", rows)
        total += len(rows)
        if len(rows) < 5000:
            break
        end = rows[0]["timestamp"].strftime("%Y-%m-%d %H:%M:%S")
        time.sleep(pause)
    log.info("shadow: backfilled %d H1 bars for %s", total, symbol)
    return total


def _frames(db: Session, symbol: str, now: datetime, n: Optional[int] = H1_HISTORY):
    """{'60': (p1, cfg1), '240': (p4, cfg4)} on SCALED prices (decision step only)."""
    from strategy.data_quality import clean_candles
    from strategy.engine import attach_context, prepare_context, prepare_primary
    from strategy.lab import default_cfg
    from strategy.research import resample

    scale = _lab().INSTRUMENTS[symbol]["scale"]
    raw = _h1(db, symbol, n)
    if not raw:
        return None
    df = pd.DataFrame(raw)
    for k in ("open", "high", "low", "close"):
        df[k] = df[k] * scale
    h1, _ = clean_candles(df, 60, now)
    if len(h1) < 2000:
        return None
    h4, _ = clean_candles(resample(h1, 240), 240, now)
    d1, _ = clean_candles(resample(h4, 1440), 1440, now)
    c1, c4 = default_cfg(60, 1440), default_cfg(240, 1440)
    ctx1, ctx4 = prepare_context(d1, c1), prepare_context(d1, c4)
    if ctx1.empty or not ctx1["c_ema_trend"].notna().iloc[-1]:
        # without the D1 EMA-200 every trend strategy is silently blocked — make it loud
        log.warning("shadow: %s has too little history for the D1 trend context (%d D1 bars)", symbol, len(d1))
    return {"60": (attach_context(prepare_primary(h1, c1), ctx1), c1),
            "240": (attach_context(prepare_primary(h4, c4), ctx4), c4)}


def _bars(db: Session, symbol: str, tf: str, start: datetime, now: datetime) -> List[Dict[str, Any]]:
    """Real-price bars for resolution (H4 = H1 resampled, as in the decision frames)."""
    from models.candle import Candle
    from strategy.data_quality import clean_candles
    from strategy.research import resample
    rows = (db.query(Candle).filter(Candle.symbol == symbol, Candle.timeframe == "60", Candle.timestamp >= start)
            .order_by(Candle.timestamp.asc()).all())
    raw = [{"open": r.open, "high": r.high, "low": r.low, "close": r.close, "volume": r.volume,
            "timestamp": r.timestamp} for r in rows]
    h1, _ = clean_candles(raw, 60, now)
    if h1.empty:
        return []
    if tf == "240":
        h4, _ = clean_candles(resample(h1, 240), 240, now)
        return h4.to_dict("records")
    return h1.to_dict("records")


# ── resolution ───────────────────────────────────────────────────────────────

def _resolve_row(r: ShadowSignal, bars: List[Dict[str, Any]], now: datetime) -> bool:
    from paper.broker import Position, process
    from strategy.config import StrategyConfig

    tf = int(r.timeframe)
    zone = (json.loads(r.details or "{}") or {}).get("entry_zone") or {}
    pos = Position(direction=r.signal_type, status="PENDING", signal_time=r.bar_close,
                   expires_at=r.bar_close + timedelta(minutes=tf),        # fill on the very next bar or never
                   entry_ref=r.entry, zone_low=zone.get("low", float("-inf")), zone_high=zone.get("high", float("inf")),
                   stop_loss=r.stop_loss, take_profit=r.take_profit, risk_per_oz=abs(r.entry - r.stop_loss), lots=0.01)
    pos = process(pos, bars, risk_config(r.symbol, scaled=False), tf,
                  timedelta(minutes=StrategyConfig().max_hold_bars * tf), max_gap=timedelta(minutes=3 * tf))
    if pos.status not in ("CLOSED", "CANCELLED"):
        return False
    filled = pos.fill_price is not None
    r.status = "closed" if pos.status == "CLOSED" else "not_filled"
    r.outcome, r.outcome_r = pos.exit_reason, pos.r_multiple
    r.mfe_r = round(pos.mfe_r, 3) if filled else None
    r.mae_r = round(pos.mae_r, 3) if filled else None
    r.fill_price, r.fill_time, r.exit_price, r.exit_time = pos.fill_price, pos.fill_time, pos.exit_price, pos.exit_time
    r.data_gap, r.resolved_at = pos.data_gap, now
    return True


def resolve(db: Session, now: Optional[datetime] = None, symbol: Optional[str] = None,
            strategy: Optional[str] = None) -> Dict[str, Any]:
    now = now or _now()
    q = db.query(ShadowSignal).filter(ShadowSignal.status == "open")
    if symbol:
        q = q.filter(ShadowSignal.symbol == symbol)
    if strategy:
        q = q.filter(ShadowSignal.strategy == strategy)
    rows: List[ShadowSignal] = q.all()
    if not rows:
        return {"status": "idle", "closed": []}
    cache: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    closed = []
    for r in rows:
        key = (r.symbol, r.timeframe)
        if key not in cache:
            start = min(x.bar_close for x in rows if (x.symbol, x.timeframe) == key) - timedelta(hours=8)
            cache[key] = _bars(db, r.symbol, r.timeframe, start, now)
        if _resolve_row(r, cache[key], now):
            closed.append(r)
    db.commit()
    return {"status": "ok", "closed": closed, "open": len(rows) - len(closed)}


def _blocked(db: Session, stream: StrategyStream, close_t: datetime) -> bool:
    """One position at a time, exactly as simulate(): a trade blocks every decision
    until the close of its exit bar; an unfilled signal blocks nothing."""
    rows = (db.query(ShadowSignal).filter(ShadowSignal.strategy == stream.strategy, ShadowSignal.symbol == stream.symbol,
                                          ShadowSignal.bar_close < close_t, ShadowSignal.status != "not_filled",
                                          _FORWARD).all())
    return any(r.status == "open" or (r.exit_time is not None and r.exit_time > close_t) for r in rows)


# ── decisions ────────────────────────────────────────────────────────────────

def _decide_stream(db: Session, stream: StrategyStream, frame, now: datetime,
                   notify: Callable[[str], Any]) -> Dict[str, Any]:
    p, cfg = frame
    scale = _lab().INSTRUMENTS[stream.symbol]["scale"]
    closes = p["close_time"]
    done_until = closes.iloc[-1].to_pydatetime()
    if stream.last_bar is None:               # first run: start forward from now, never backfill history
        stream.last_bar = done_until
        return {"evaluated": 0, "signals": 0}
    start = max(stream.last_bar, now - CATCH_UP)
    idx = [i for i in range(len(p)) if start < closes.iloc[i].to_pydatetime() <= now]
    if not idx:
        return {"evaluated": 0, "signals": 0}
    build = _lab().STRATEGIES[stream.strategy][1]
    dec = build(p, cfg, risk_config(stream.symbol, scaled=True))
    signals = 0
    for i in idx:
        close_t = closes.iloc[i].to_pydatetime()
        resolve(db, now, stream.symbol, stream.strategy)
        if _blocked(db, stream, close_t):
            continue
        d = dec(i) or {}
        if d.get("action") not in ("BUY", "SELL"):
            continue
        zone = d.get("entry_zone")
        details = {"bar_open": str(p["timestamp"].iloc[i]), "late_minutes": int((now - close_t).total_seconds() // 60)}
        if zone:
            details["entry_zone"] = {"low": zone["low"] / scale, "high": zone["high"] / scale}
        row = ShadowSignal(strategy=stream.strategy, symbol=stream.symbol, timeframe=stream.timeframe,
                           signal_type=d["action"], bar_close=close_t, entry=float(d["entry"]) / scale,
                           stop_loss=float(d["stop_loss"]) / scale, take_profit=float(d["take_profit"]) / scale,
                           atr=float(p["atr"].iloc[i]) / scale, regime=d.get("regime"),
                           context_trend=str(p["c_trend"].iloc[i]), details=json.dumps(details),
                           mode="paper" if stream.status == "paper" else "shadow")
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            continue
        signals += 1
        log.info("Stream %s/%s %s: %s @ %s", stream.strategy, stream.symbol, row.mode, row.signal_type, row.entry)
        if row.mode == "paper":
            late = details["late_minutes"]
            notify(f"📗 *Paper signal* — {stream.symbol} {row.signal_type} ({_md(stream.strategy)}, "
                   f"{'H4' if stream.timeframe == '240' else 'H1'})\nKirish ~{row.entry:.5g} · SL {row.stop_loss:.5g} · "
                   f"TP {row.take_profit:.5g}" + (f"\n⚠️ {late} daqiqa kechikib hisoblandi" if late > 90 else "")
                   + "\n_Avtomatik tasdiqlangan strategiya, virtual hisob — real buyurtma yo'q._")
        resolve(db, now, stream.symbol, stream.strategy)
    stream.last_bar = closes.iloc[idx[-1]].to_pydatetime()
    db.commit()
    return {"evaluated": len(idx), "signals": signals}


def _md(s: Any) -> str:
    from services.watchdog import md
    return md(s)


# ── promotion / demotion ─────────────────────────────────────────────────────

def _closed_rs(db: Session, stream: StrategyStream, since: Optional[datetime] = None) -> List[float]:
    q = db.query(ShadowSignal).filter(ShadowSignal.strategy == stream.strategy, ShadowSignal.symbol == stream.symbol,
                                      ShadowSignal.status == "closed", ShadowSignal.outcome_r.isnot(None),
                                      _FORWARD)
    if since is not None:
        q = q.filter(ShadowSignal.bar_close >= since)
    return [r.outcome_r for r in q.order_by(ShadowSignal.bar_close.asc()).all()]


def _state(db: Session, key: str, value: Optional[str] = None) -> Optional[str]:
    row = db.get(SystemState, key)
    if value is None:
        return row.value if row else None
    if row is None:
        db.add(SystemState(key=key, value=value))
    else:
        row.value = value
    return value


def threshold(stream: StrategyStream) -> float:
    return max(0.0, stream.control_p90_r or 0.0)


def review(db: Session, now: datetime, notify: Callable[[str], Any]) -> List[str]:
    from services.signal_outcomes import summarize
    from strategy.health import SUSPENDED, evaluate
    events = []
    for s in db.query(StrategyStream).all():
        if s.status in ("shadow", "demoted"):
            since = s.status_since if s.status == "demoted" else None
            rs = _closed_rs(db, s, since)
            st = summarize(rs)
            ci = st.get("ci95_r")
            if st["trades"] >= MIN_FORWARD_TRADES and ci and ci[0] > 0 and st["expectancy_r"] > threshold(s):
                ref = {"expectancy_r": st["expectancy_r"], "std_r": _std(rs),
                       "max_drawdown_r": abs(st["max_drawdown_r"]), "max_consecutive_losses": st["max_consecutive_losses"]}
                _state(db, f"stream_ref:{s.id}", json.dumps(ref))
                s.status, s.status_since = "paper", now
                s.status_reason = (f"Avtomatik: {st['trades']} forward savdo, {st['expectancy_r']:+.2f}R, "
                                   f"CI95 [{ci[0]:+.2f}; {ci[1]:+.2f}] > chegara {threshold(s):+.2f}R")
                events.append(f"🟢 *Paper'ga o'tkazildi*: {s.symbol} {_md(s.strategy)}\n{_md(s.status_reason)}\n"
                              "_Faqat virtual hisob. Real pulga o'tish — faqat sizning qaroringiz._")
        elif s.status == "paper":
            ref = json.loads(_state(db, f"stream_ref:{s.id}") or "{}")
            rs = _closed_rs(db, s, s.status_since)
            rep = evaluate(rs, ref)
            if rep.status == SUSPENDED:
                s.status, s.status_since = "demoted", now
                s.status_reason = "Avtomatik: " + "; ".join(rep.reasons)
                events.append(f"🔴 *Paper'dan chiqarildi*: {s.symbol} {_md(s.strategy)}\n{_md(s.status_reason)}")
    db.commit()
    for e in events:
        try:
            notify(e)
        except Exception:
            log.exception("stream review notify failed")
    return events


def _std(rs: List[float]) -> float:
    if len(rs) < 2:
        return 1.5
    m = sum(rs) / len(rs)
    return round(math.sqrt(sum((r - m) ** 2 for r in rs) / (len(rs) - 1)), 3)


def _notify_paper_closes(closed: List[ShadowSignal], notify: Callable[[str], Any]) -> None:
    for r in closed:
        if r.mode != "paper":
            continue
        if r.status == "closed":
            notify(f"📗 *Paper natija* — {r.symbol} {r.signal_type} ({_md(r.strategy)}): {_md(r.outcome)} "
                   f"*{r.outcome_r:+.2f}R*")
        else:
            notify(f"📗 Paper — {r.symbol} {r.signal_type} ({_md(r.strategy)}): kirilmadi ({_md(r.outcome)})")


# ── entry point ──────────────────────────────────────────────────────────────

def run_all(db: Session, now: Optional[datetime] = None, fetch: bool = True, fetch_fn: Optional[Callable] = None,
            notify: Optional[Callable[[str], Any]] = None) -> Dict[str, Any]:
    now = now or _now()
    if notify is None:
        from services.telegram_service import broadcast as notify
    streams = ensure_streams(db)
    if fetch:
        refresh_data(db, now, fetch_fn)
    out: Dict[str, Any] = {}
    for sym in _lab().INSTRUMENTS:
        frames = _frames(db, sym, now)
        if frames is None:
            out[sym] = "insufficient_data"
            continue
        for s in [x for x in streams if x.symbol == sym]:
            out[f"{s.strategy}/{sym}"] = _decide_stream(db, s, frames[s.timeframe], now, notify)
    res = resolve(db, now)
    # every paper position resolved in this run (resolved_at is stamped with this run's ``now``)
    _notify_paper_closes(db.query(ShadowSignal).filter(ShadowSignal.mode == "paper",
                                                       ShadowSignal.resolved_at == now).all(), notify)
    out["review"] = review(db, now, notify)
    out["open"] = res.get("open", 0)
    return out


# ── history: learn the past, then continue forward ───────────────────────────

HISTORY_START = "2020-01-01"
HISTORY_PAGES = 9            # 9 × 5000 H1 ≈ 2020-01 → today
HISTORY_VERSION = "2"        # bump to rebuild every stream's history replay


def ensure_deep_history(db: Session, pause: float = 8.0) -> Dict[str, int]:
    """One-time: page H1 back to 2020 for every instrument (≈ 7 requests each)."""
    import time
    from models.candle import Candle
    from sqlalchemy import func
    from services.market_service import fetch_twelvedata, upsert_candles
    out = {}
    for sym in _lab().INSTRUMENTS:
        added = 0
        for _ in range(HISTORY_PAGES):
            first = db.query(func.min(Candle.timestamp)).filter(Candle.symbol == sym, Candle.timeframe == "60").scalar()
            if first is not None and first <= datetime.fromisoformat(HISTORY_START) + timedelta(days=40):
                break
            rows = fetch_twelvedata(sym, "1h", 5000, end_date=first.strftime("%Y-%m-%d %H:%M:%S") if first else None)
            if not rows:                     # rate limit / provider error → retried on the next run
                break
            upsert_candles(db, sym, "60", rows)
            added += len(rows)
            time.sleep(pause)
            if len(rows) < 5000:
                break
        out[sym] = added
    return out


def _history_tag(db: Session, symbol: str) -> str:
    """Version + first stored H1 date: deeper data later (e.g. after a rate-limited
    backfill finishes) automatically triggers a fresh replay."""
    from models.candle import Candle
    from sqlalchemy import func
    first = db.query(func.min(Candle.timestamp)).filter(Candle.symbol == symbol, Candle.timeframe == "60").scalar()
    return f"{HISTORY_VERSION}:{first.date() if first else '-'}"


def replay_history(db: Session, stream: StrategyStream, now: datetime, frame=None) -> int:
    """Backtest the frozen strategy over all stored history up to the start of forward
    tracking and store the trades as mode='history' (shown on the page, never used
    for promotion: these bars were available when the strategies were designed)."""
    from strategy.backtest import simulate
    from strategy.vol_lab import _idx

    key = f"history:{stream.strategy}:{stream.symbol}"
    tag = _history_tag(db, stream.symbol)
    if _state(db, key) == tag:
        return 0
    if frame is None:
        frames = _frames(db, stream.symbol, now, n=None)
        if frames is None:
            return 0
        frame = frames[stream.timeframe]
    p, cfg = frame
    scale = _lab().INSTRUMENTS[stream.symbol]["scale"]
    tf = int(stream.timeframe)
    forward_from = stream.started_at or now
    end = _idx(p, str(forward_from - timedelta(minutes=tf)))      # bars whose decision precedes forward tracking
    db.query(ShadowSignal).filter(ShadowSignal.strategy == stream.strategy, ShadowSignal.symbol == stream.symbol,
                                  ShadowSignal.mode == "history").delete()
    rc = risk_config(stream.symbol, scaled=True)
    split = {"60": "2024-01-01", "240": "2024-07-01"}[stream.timeframe]
    trades = simulate(p, _lab().STRATEGIES[stream.strategy][1](p, cfg, rc), rc, cfg.max_hold_bars,
                      cfg.min_history_bars, end)["trades"]
    ctx_at = dict(zip(p["timestamp"].astype(str), p["c_trend"].astype(str)))
    n = 0
    for t in trades:
        if t.exit_reason == "OPEN_AT_END":
            continue
        sig_open = pd.Timestamp(t.signal_time).to_pydatetime()
        db.add(ShadowSignal(
            strategy=stream.strategy, symbol=stream.symbol, timeframe=stream.timeframe, signal_type=t.direction,
            bar_close=sig_open + timedelta(minutes=tf), entry=t.entry_ref / scale, stop_loss=t.sl / scale,
            take_profit=t.tp / scale, regime=t.regime, context_trend=ctx_at.get(str(t.signal_time)),
            mode="history", status="closed", outcome=t.exit_reason,
            outcome_r=t.r, mfe_r=t.mfe_r, mae_r=t.mae_r, fill_price=t.fill / scale,
            fill_time=pd.Timestamp(t.entry_time).to_pydatetime(), exit_price=t.exit_price / scale,
            exit_time=pd.Timestamp(t.exit_time).to_pydatetime() + timedelta(minutes=tf), resolved_at=now,
            details=json.dumps({"period": "train" if t.signal_time < split else "test", "source": "backtest_replay"})))
        n += 1
    _state(db, key, tag)
    db.commit()
    log.info("history replay %s/%s: %d trades", stream.strategy, stream.symbol, n)
    return n


def build_history(db: Session, now: Optional[datetime] = None, download: bool = True) -> Dict[str, Any]:
    now = now or _now()
    streams = ensure_streams(db)
    got = ensure_deep_history(db) if download else {}
    out: Dict[str, Any] = {"downloaded": got}
    for sym in _lab().INSTRUMENTS:
        tag = _history_tag(db, sym)
        todo = [s for s in streams if s.symbol == sym and _state(db, f"history:{s.strategy}:{sym}") != tag]
        if not todo:
            continue
        frames = _frames(db, sym, now, n=None)
        if frames is None:
            continue
        for s in todo:
            out[f"{s.strategy}/{sym}"] = replay_history(db, s, now, frames[s.timeframe])
    return out


def stream_performance(db: Session, strategy: str, symbol: str) -> Dict[str, Any]:
    """Page view of one stream: backtest history + forward (shadow/paper), separately labelled."""
    from services.signal_outcomes import summarize
    rows: List[ShadowSignal] = (db.query(ShadowSignal).filter(ShadowSignal.strategy == strategy, ShadowSignal.symbol == symbol)
                                .order_by(ShadowSignal.bar_close.asc()).all())
    closed = [r for r in rows if r.status == "closed" and r.outcome_r is not None]
    closed.sort(key=lambda r: r.exit_time or r.bar_close)

    def period(r):
        if r.mode != "history":
            return "forward"
        return (json.loads(r.details or "{}") or {}).get("period", "train")

    def grp(key):
        g: Dict[str, List[ShadowSignal]] = {}
        for r in closed:
            g.setdefault(str(key(r)), []).append(r)
        return {k: summarize([x.outcome_r for x in v], [x.mfe_r for x in v]) for k, v in sorted(g.items())}

    hist = [r for r in closed if r.mode == "history"]
    fwd = [r for r in closed if r.mode != "history"]
    outcomes: Dict[str, int] = {}
    for r in rows:
        k = r.outcome or ("OPEN" if r.status == "open" else "?")
        outcomes[k] = outcomes.get(k, 0) + 1
    eq, curve = 0.0, []
    for r in closed:
        eq += r.outcome_r
        curve.append({"time": (r.exit_time or r.bar_close).isoformat(), "cum_r": round(eq, 3), "r": round(r.outcome_r, 3),
                      "id": r.id, "timeframe": r.timeframe, "side": r.signal_type, "period": period(r)})
    from services.signal_outcomes import session_of
    s = db.query(StrategyStream).filter_by(strategy=strategy, symbol=symbol).first()
    notes = []
    f = summarize([r.outcome_r for r in fwd])
    notes.append(f"Tarix (backtest qayta o'ynatildi): {len(hist)} savdo — o'rganish uchun; avtomatik qarorda hisobga olinmaydi.")
    notes.append(f"Forward (real vaqt): {f['trades']}/{MIN_FORWARD_TRADES} savdo — paper'ga o'tish faqat shu bo'yicha.")
    return {
        "strategy": strategy, "symbol": symbol, "status": s.status if s else None,
        "forward_since": s.started_at.isoformat() if s and s.started_at else None,
        "signals": len(rows), "outcomes": outcomes,
        "fill_rate": round(len(closed) / max(1, len([r for r in rows if r.status != "open"])) * 100, 1),
        "overall": summarize([r.outcome_r for r in closed], [r.mfe_r for r in closed]),
        "history": summarize([r.outcome_r for r in hist], [r.mfe_r for r in hist]),
        "forward": f,
        "by_period": grp(period),
        "by_side": grp(lambda r: r.signal_type),
        "by_session": grp(lambda r: session_of(r.bar_close.hour)),
        "by_year": grp(lambda r: r.bar_close.year),
        "by_d1_trend": grp(lambda r: r.context_trend or "?"),
        "equity_curve": curve, "notes": notes,
        "trades": [{"id": r.id, "side": r.signal_type, "bar_close": r.bar_close.isoformat(), "entry": r.entry,
                    "stop_loss": r.stop_loss, "take_profit": r.take_profit, "status": r.status, "outcome": r.outcome,
                    "r": r.outcome_r, "mfe_r": r.mfe_r, "mode": r.mode, "period": period(r)} for r in reversed(rows[-300:])],
    }


# ── reporting ────────────────────────────────────────────────────────────────

def streams_report(db: Session) -> Dict[str, Any]:
    from services.signal_outcomes import summarize
    rows = []
    for s in ensure_streams(db):
        all_rs = _closed_rs(db, s)
        st = summarize(all_rs)
        hist = [r.outcome_r for r in db.query(ShadowSignal).filter(
            ShadowSignal.strategy == s.strategy, ShadowSignal.symbol == s.symbol, ShadowSignal.mode == "history",
            ShadowSignal.outcome_r.isnot(None)).all()]
        q = db.query(ShadowSignal).filter(ShadowSignal.strategy == s.strategy, ShadowSignal.symbol == s.symbol, _FORWARD)
        rows.append({
            "id": s.id, "strategy": s.strategy, "symbol": s.symbol, "timeframe": s.timeframe, "status": s.status,
            "status_since": s.status_since.isoformat() if s.status_since else None, "status_reason": s.status_reason,
            "signals": q.count(), "open": q.filter(ShadowSignal.status == "open").count(),
            "forward": st, "history": summarize(hist), "threshold_r": threshold(s),
            "progress": f"{st['trades']}/{MIN_FORWARD_TRADES}",
            "lab": {"control_p90_r": s.control_p90_r, "test_expectancy_r": s.lab_test_expectancy_r, "passed": s.lab_passed},
            "last_bar": s.last_bar.isoformat() if s.last_bar else None,
        })
    paper = (db.query(ShadowSignal).filter(ShadowSignal.mode == "paper", ShadowSignal.status == "closed")
             .order_by(ShadowSignal.exit_time.asc()).all())
    eq, curve = 0.0, []
    for r in paper:
        eq += (r.outcome_r or 0) * RISK_PCT
        curve.append({"time": r.exit_time.isoformat() if r.exit_time else None, "equity_pct": round(eq, 3),
                      "symbol": r.symbol, "strategy": r.strategy, "r": r.outcome_r})
    recent = (db.query(ShadowSignal).filter(_FORWARD).order_by(ShadowSignal.bar_close.desc()).limit(60).all())
    return {
        "criteria": {"min_trades": MIN_FORWARD_TRADES, "ci95_low_gt": 0, "expectancy_gt": "max(0, lab control p90)",
                     "demotion": "strategy.health SUSPENDED after promotion"},
        "streams": sorted(rows, key=lambda r: ({"paper": 0, "demoted": 1, "shadow": 2}[r["status"]], r["symbol"], r["strategy"])),
        "paper_portfolio": {"trades": len(paper), "return_pct": round(eq, 2), "risk_pct_per_trade": RISK_PCT, "curve": curve},
        "recent": [{"id": r.id, "strategy": r.strategy, "symbol": r.symbol, "side": r.signal_type, "mode": r.mode,
                    "bar_close": r.bar_close.isoformat(), "entry": r.entry, "stop_loss": r.stop_loss,
                    "take_profit": r.take_profit, "status": r.status, "outcome": r.outcome, "r": r.outcome_r}
                   for r in recent],
    }
