"""add circuit_breaker_event to checkpoint_deltas

Revision ID: circuit_breaker_event_v1
Revises: w1x2y3z4a5b6
Create Date: 2026-11-01 02:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

revision = "circuit_breaker_event_v1"
down_revision = "w1x2y3z4a5b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    r = conn.execute(sa.text("SELECT COUNT(*) FROM information_schema.columns WHERE table_name='checkpoint_deltas' AND column_name='circuit_breaker_event'"))
    if r.scalar() == 0:
        op.add_column("checkpoint_deltas", sa.Column("circuit_breaker_event", sa.JSON, nullable=True))


def downgrade() -> None:
    op.drop_column("checkpoint_deltas", "circuit_breaker_event")
