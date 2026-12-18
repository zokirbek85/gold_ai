import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
import models.system  # noqa: F401
import models.user  # noqa: F401
from models.user import User
from routers.auth import create_token
from routers.execution import (emergency_stop_status, execution_status,
                               set_emergency_stop, EmergencyStopIn,
                               notify_scalping_signal)


@pytest.fixture
def session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'execution.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    yield db
    db.close()


def test_emergency_stop_requires_admin_and_persists(session):
    user = User(email="member@example.test", password_hash="x", is_admin=False)
    session.add(user)
    session.commit()
    member_token = create_token(str(user.id), "access", 5)
    with pytest.raises(Exception) as exc:
        set_emergency_stop(EmergencyStopIn(enabled=True), f"Bearer {member_token}", session)
    assert getattr(exc.value, "status_code", None) == 403

    user.is_admin = True
    session.commit()
    admin_token = create_token(str(user.id), "access", 5)
    out = set_emergency_stop(EmergencyStopIn(enabled=True), f"Bearer {admin_token}", session)
    assert out["enabled"] is True
    assert emergency_stop_status(f"Bearer {admin_token}", session)["enabled"] is True


def test_execution_status_always_reports_live_disabled(session):
    user = User(email="member2@example.test", password_hash="x", is_admin=False)
    session.add(user)
    session.commit()
    token = create_token(str(user.id), "access", 5)
    out = execution_status(f"Bearer {token}", session)
    assert out["live_trading"] is False
    assert out["order_execution_available"] is False
    assert out["new_orders_allowed"] is False


def test_scalping_telegram_notify_is_admin_only_and_deduplicated(session, monkeypatch):
    import routers.execution as route
    user = User(email="admin2@example.test", password_hash="x", is_admin=True)
    session.add(user)
    session.commit()
    token = create_token(str(user.id), "access", 5)
    monkeypatch.setattr(route, "_scalping_signal_data", lambda timeframe, db: {
        "direction": "BUY", "bar_time": "2026-12-18T10:00:00+00:00", "timeframe": timeframe})
    sent = []
    monkeypatch.setattr("services.notify.notify_scalp_signal", lambda signal: sent.append(signal) or True)
    first = notify_scalping_signal(1, f"Bearer {token}", session)
    second = notify_scalping_signal(1, f"Bearer {token}", session)
    assert first["sent"] is True
    assert second["sent"] is False
    assert second["reason"] == "Already notified for this bar"
    assert len(sent) == 1
