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
                               set_emergency_stop, EmergencyStopIn)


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
    assert emergency_stop_status(session)["enabled"] is True


def test_execution_status_always_reports_live_disabled(session):
    out = execution_status(session)
    assert out["live_trading"] is False
    assert out["order_execution_available"] is False
    assert out["new_orders_allowed"] is False
