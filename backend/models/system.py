"""Operational state: key/value store, detected downtime, strategy streams, research runs."""
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Float, Integer, String, Text, UniqueConstraint

from database import Base


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class SystemState(Base):
    __tablename__ = "system_state"
    key = Column(String(120), primary_key=True)
    value = Column(Text, nullable=True)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class Downtime(Base):
    """A period in which the backend was not running (sleep, shutdown, crash)."""
    __tablename__ = "downtime"
    id = Column(Integer, primary_key=True)
    start = Column(DateTime, nullable=False, index=True)
    end = Column(DateTime, nullable=False)
    minutes = Column(Integer, nullable=False)
    market_minutes = Column(Integer, nullable=False)       # part of it while spot gold was open
    missed_h4_decisions = Column(Integer, nullable=False)  # H4 closes that the live cycle could not decide on
    created_at = Column(DateTime, default=_utcnow)


class StrategyStream(Base):
    """One (strategy, instrument) pair under automatic forward evaluation.

    status: shadow  — recorded and measured, nothing else
            paper   — passed the pre-registered forward criteria automatically:
                      signals go to Telegram and count in the paper portfolio
            demoted — failed the health check after promotion; still recorded,
                      may re-qualify on trades after the demotion
    Real-money trading is never decided here."""
    __tablename__ = "strategy_streams"
    __table_args__ = (UniqueConstraint("strategy", "symbol", name="uq_stream"),)
    id = Column(Integer, primary_key=True)
    strategy = Column(String(40), nullable=False)
    symbol = Column(String(20), nullable=False)
    timeframe = Column(String(10), nullable=False)
    status = Column(String(12), nullable=False, default="shadow")
    status_since = Column(DateTime, default=_utcnow)
    status_reason = Column(Text, nullable=True)
    control_p90_r = Column(Float, nullable=True)            # from the latest lab run (test period)
    lab_test_expectancy_r = Column(Float, nullable=True)
    lab_passed = Column(String(5), nullable=True)
    last_bar = Column(DateTime, nullable=True)              # last primary bar evaluated
    started_at = Column(DateTime, default=_utcnow)


class ResearchRun(Base):
    __tablename__ = "research_runs"
    id = Column(Integer, primary_key=True)
    kind = Column(String(40), nullable=False)
    created_at = Column(DateTime, default=_utcnow, index=True)
    status = Column(String(20), nullable=False)
    summary = Column(Text, nullable=True)                   # JSON
    error = Column(Text, nullable=True)
