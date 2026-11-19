"""strategy streams, downtime, research runs, broker quotes, shadow signals (additive)

Revision ID: 0008_streams_and_ops
Revises: 0007_signal_outcomes

The running app creates these with create_all() and adds the nullable columns at
startup (main._add_missing_columns); this revision mirrors that for alembic users.
"""
import sqlalchemy as sa
from alembic import op

revision = "0008_streams_and_ops"
down_revision = "0007_signal_outcomes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    import sys, os
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))
    from database import Base
    import models  # noqa: F401  (registers every table)
    bind = op.get_bind()
    for name in ("shadow_signals", "broker_quotes", "system_state", "downtime", "strategy_streams", "research_runs"):
        Base.metadata.tables[name].create(bind=bind, checkfirst=True)
    insp = sa.inspect(bind)
    if "engine" not in {c["name"] for c in insp.get_columns("signals")}:
        op.add_column("signals", sa.Column("engine", sa.String(10), nullable=True))
    if "mode" not in {c["name"] for c in insp.get_columns("shadow_signals")}:
        op.add_column("shadow_signals", sa.Column("mode", sa.String(10), nullable=True))


def downgrade() -> None:
    op.drop_column("signals", "engine")
    for name in ("research_runs", "strategy_streams", "downtime", "system_state", "broker_quotes", "shadow_signals"):
        op.drop_table(name)
