"""Automatic stream engine: catch-up, backtest parity, promotion/demotion, downtime, weekly lab."""
import json
import os
import sys
from datetime import datetime, timedelta

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from models.candle import Candle  # noqa: E402
from models.shadow import ShadowSignal  # noqa: E402
from models.system import Downtime, StrategyStream, SystemState  # noqa: E402
from services import shadow  # noqa: E402
from strategy import cross_lab  # noqa: E402

SYM = "TSTUSD"
START = datetime(2025, 1, 6)  # Monday


def _stub_builder(p, cfg, rc):
    c, atr = p["close"].to_numpy(), p["atr"].to_numpy()

    def d(i):
        if not np.isfinite(atr[i]) or (i * 7919) % 11:
            return None
        side = "BUY" if (i // 11) % 2 == 0 else "SELL"
        s = 1 if side == "BUY" else -1
        risk = 1.5 * atr[i]
        return {"action": side, "entry": float(c[i]), "stop_loss": float(c[i] - s * risk),
                "take_profit": float(c[i] + s * 2.5 * risk), "regime": "TEST"}
    return d


@pytest.fixture()
def isolated(monkeypatch):
    monkeypatch.setattr(cross_lab, "INSTRUMENTS", {SYM: {"prefix": "tst", "scale": 1.0, "spread": 0.3,
                                                          "slippage": 0.1, "max_spread": 0.6}})
    monkeypatch.setattr(cross_lab, "STRATEGIES", {"stub": ("H1", _stub_builder, "trend")})
    monkeypatch.setattr(shadow, "CATCH_UP", timedelta(days=400))


@pytest.fixture(scope="module")
def candles(TestingSessionLocal):
    db = TestingSessionLocal()
    rng = np.random.default_rng(7)
    t, k, px, ts = START, 0, 2000.0, []
    while k < 2600:
        if t.weekday() < 5:
            o = px
            px = px + rng.normal(0, 3)
            db.add(Candle(symbol=SYM, timeframe="60", timestamp=t, open=o, high=max(o, px) + rng.uniform(0.5, 3),
                          low=min(o, px) - rng.uniform(0.5, 3), close=px, volume=0))
            ts.append(t)
            k += 1
        t += timedelta(hours=1)
    db.commit()
    db.close()
    return ts


def test_streams_seeded_for_every_pair(db, isolated):
    rows = shadow.ensure_streams(db)
    assert {(r.strategy, r.symbol) for r in rows} >= {("stub", SYM)}


def test_first_run_starts_forward_without_backfill(db, isolated, candles):
    now = candles[-1] + timedelta(hours=1, minutes=2)
    s = [x for x in shadow.ensure_streams(db) if x.symbol == SYM][0]
    s.last_bar = None
    frames = shadow._frames(db, SYM, now)
    assert shadow._decide_stream(db, s, frames["60"], now, lambda m: None) == {"evaluated": 0, "signals": 0}
    assert s.last_bar == candles[-1] + timedelta(hours=1)
    assert db.query(ShadowSignal).filter_by(symbol=SYM).count() == 0


def test_catch_up_matches_backtest_simulate(db, isolated, candles):
    """Decisions computed late (after an outage) give exactly the trades simulate() would."""
    from strategy.backtest import simulate
    now = candles[-1] + timedelta(hours=1, minutes=2)
    s = [x for x in shadow.ensure_streams(db) if x.symbol == SYM][0]
    p, cfg = shadow._frames(db, SYM, now)["60"]
    k0 = 600
    s.last_bar = p["close_time"].iloc[k0].to_pydatetime()
    db.commit()
    shadow._decide_stream(db, s, (p, cfg), now, lambda m: None)

    rc = shadow.risk_config(SYM, scaled=True)
    sim = simulate(p, _stub_builder(p, cfg, rc), rc, cfg.max_hold_bars, k0 + 1, len(p))["trades"]
    sim = {str(t.signal_time): t.r for t in sim if t.exit_reason != "OPEN_AT_END"}
    ours = {str(r.bar_close - timedelta(hours=1)): r.outcome_r
            for r in db.query(ShadowSignal).filter_by(symbol=SYM, status="closed").all()}
    assert len(sim) > 20
    assert set(ours) == set(sim)
    for k in sim:
        assert ours[k] == pytest.approx(sim[k], abs=2e-3), k


def test_promotion_then_demotion(db, isolated):
    s = [x for x in shadow.ensure_streams(db) if x.symbol == SYM][0]
    s.status, s.control_p90_r = "shadow", 0.2
    db.query(ShadowSignal).filter_by(symbol=SYM).delete()
    base = datetime(2026, 1, 5, 10)
    for k in range(40):
        db.add(ShadowSignal(strategy=s.strategy, symbol=SYM, timeframe="60", signal_type="BUY",
                            bar_close=base + timedelta(hours=k), entry=1, stop_loss=0.9, take_profit=1.25,
                            status="closed", outcome="TP" if k % 3 else "SL", outcome_r=2.4 if k % 3 else -1.0))
    db.commit()
    sent = []
    now = base + timedelta(days=3)
    shadow.review(db, now, sent.append)
    db.refresh(s)
    assert s.status == "paper" and "Paper'ga" in sent[0]
    assert json.loads(db.get(SystemState, f"stream_ref:{s.id}").value)["expectancy_r"] > 0
    for k in range(10):   # losing streak after promotion → health SUSPENDED
        db.add(ShadowSignal(strategy=s.strategy, symbol=SYM, timeframe="60", signal_type="BUY",
                            bar_close=now + timedelta(hours=k + 1), entry=1, stop_loss=0.9, take_profit=1.25,
                            status="closed", outcome="SL", outcome_r=-1.0, mode="paper"))
    db.commit()
    shadow.review(db, now + timedelta(days=1), sent.append)
    db.refresh(s)
    assert s.status == "demoted" and "chiqarildi" in sent[-1]


def test_not_promoted_below_threshold(db, isolated):
    s = [x for x in shadow.ensure_streams(db) if x.symbol == SYM][0]
    s.status, s.status_since, s.control_p90_r = "demoted", datetime(2030, 1, 1), 5.0
    db.commit()
    shadow.review(db, datetime(2030, 2, 1), lambda m: None)
    db.refresh(s)
    assert s.status == "demoted"


class TestDowntime:
    def _factory(self, TestingSessionLocal):
        return TestingSessionLocal

    def test_gap_recorded_and_alerted(self, TestingSessionLocal):
        from services import watchdog
        db = TestingSessionLocal()
        db.query(SystemState).filter_by(key=watchdog.HEARTBEAT_KEY).delete()
        db.commit()
        sent = []
        t0 = datetime(2026, 3, 4, 6, 0)   # Wednesday
        assert watchdog.check_downtime(t0, TestingSessionLocal, sent.append) is None
        gap = watchdog.check_downtime(t0 + timedelta(hours=10), TestingSessionLocal, sent.append)
        assert gap["minutes"] == 600 and gap["market_minutes"] == 600 and gap["missed_h4_decisions"] == 3  # 08, 12, 16 UTC
        assert len(sent) == 1 and "10 soat" in sent[0]
        assert db.query(Downtime).filter(Downtime.start == t0).count() == 1
        assert watchdog.check_downtime(t0 + timedelta(hours=10, minutes=2), TestingSessionLocal, sent.append) is None
        db.close()

    def test_weekend_gap_not_alerted(self, TestingSessionLocal):
        from services import watchdog
        db = TestingSessionLocal()
        db.query(SystemState).filter_by(key=watchdog.HEARTBEAT_KEY).delete()
        db.commit()
        db.close()
        sent = []
        sat = datetime(2026, 3, 7, 6, 0)
        watchdog.check_downtime(sat, TestingSessionLocal, sent.append)
        gap = watchdog.check_downtime(sat + timedelta(hours=12), TestingSessionLocal, sent.append)
        assert gap["market_minutes"] == 0 and sent == []


def test_weekly_research_updates_streams(db, isolated, monkeypatch, tmp_path):
    from models.system import ResearchRun
    from services import research_runner
    fake = {"generated_at": "x", "instruments": {SYM: {"h1": ["a", "b"]}}, "summary": {"stub": {"robust": False}},
            "results": {"stub": {SYM: {"test": {"trades": 40, "expectancy_r": 0.2, "expectancy_r_ci95": [0.0, 0.4]},
                                       "control_test": {"p90": 0.11},
                                       "acceptance": {"passed": False, "checks": {"train_expectancy_gt_0": False}}}}}}
    monkeypatch.setattr(cross_lab, "run_study", lambda d, now, log=None: fake)
    sent = []
    summary = research_runner.run(db, download=False, data_dir=str(tmp_path), notify=sent.append)
    s = db.query(StrategyStream).filter_by(strategy="stub", symbol=SYM).first()
    assert s.control_p90_r == 0.11 and s.lab_test_expectancy_r == 0.2 and s.lab_passed == "false"
    assert summary["pairs"][f"stub/{SYM}"]["failed"] == ["train_expectancy_gt_0"]
    assert db.query(ResearchRun).order_by(ResearchRun.id.desc()).first().status == "ok" and "laboratoriya" in sent[0]


def test_history_replay_is_shown_but_never_used_for_decisions(db, isolated, candles):
    from strategy.backtest import simulate
    now = candles[-1] + timedelta(hours=1, minutes=2)
    s = [x for x in shadow.ensure_streams(db) if x.symbol == SYM][0]
    db.query(ShadowSignal).filter_by(symbol=SYM).delete()
    db.query(SystemState).filter(SystemState.key.like("history:%")).delete(synchronize_session=False)
    s.status, s.started_at, s.status_since, s.control_p90_r = "shadow", candles[-1] + timedelta(days=1), None, 0.0
    db.commit()
    out = shadow.build_history(db, now, download=False)
    n = out[f"stub/{SYM}"]
    p, cfg = shadow._frames(db, SYM, now, n=None)["60"]
    rc = shadow.risk_config(SYM, scaled=True)
    sim = [t for t in simulate(p, _stub_builder(p, cfg, rc), rc, cfg.max_hold_bars, cfg.min_history_bars, len(p))["trades"]
           if t.exit_reason != "OPEN_AT_END"]
    assert n == len(sim) > 20
    hist = db.query(ShadowSignal).filter_by(symbol=SYM, mode="history").all()
    assert len(hist) == n and all(h.status == "closed" for h in hist)
    # already built → no-op; history never counts as forward evidence and never blocks forward decisions
    assert shadow.build_history(db, now, download=False).get(f"stub/{SYM}") is None
    assert shadow._closed_rs(db, s) == []
    assert not shadow._blocked(db, s, now)
    shadow.review(db, now, lambda m: None)
    db.refresh(s)
    assert s.status == "shadow"
    perf = shadow.stream_performance(db, "stub", SYM)
    assert perf["history"]["trades"] == n and perf["forward"]["trades"] == 0
    assert {"train", "test"} >= set(perf["by_period"]) and perf["equity_curve"][-1]["period"] in ("train", "test")
