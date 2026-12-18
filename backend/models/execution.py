"""Durable idempotency/audit records for broker demo orders."""
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Float, Integer, String, Text, UniqueConstraint

from database import Base


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ExecutionOrder(Base):
    __tablename__ = "execution_orders"
    __table_args__ = (UniqueConstraint("client_id", name="uq_execution_client_id"),
                      UniqueConstraint("signal_key", name="uq_execution_signal_key"))

    id = Column(Integer, primary_key=True)
    client_id = Column(String(64), nullable=False, index=True)
    signal_key = Column(String(180), nullable=False)
    symbol = Column(String(20), nullable=False)
    direction = Column(String(4), nullable=False)
    volume = Column(Float, nullable=False)
    status = Column(String(20), nullable=False, index=True)  # SUBMITTING|FILLED|PARTIAL|REJECTED|UNCERTAIN|CLOSED
    position_ticket = Column(String(40), nullable=True)
    order_ticket = Column(String(40), nullable=True)
    deal_ticket = Column(String(40), nullable=True)
    stop_loss = Column(Float, nullable=False)
    take_profit = Column(Float, nullable=False)
    broker_reply = Column(Text, nullable=True)
    error = Column(String(240), nullable=True)
    realized_pnl = Column(Float, nullable=True)
    closed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)
