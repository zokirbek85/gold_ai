"""durable idempotency/audit ledger for demo broker orders

Revision ID: 0009_demo_execution
Revises: 0008_streams_and_ops
"""
from alembic import op

revision = "0009_demo_execution"
down_revision = "0008_streams_and_ops"
branch_labels = None
depends_on = None


def upgrade() -> None:
    import os
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))
    from database import Base
    import models  # noqa: F401
    Base.metadata.tables["execution_orders"].create(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    op.drop_table("execution_orders")
