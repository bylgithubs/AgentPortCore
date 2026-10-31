"""add execution_mode_snapshot to checkpoint_deltas

Revision ID: g7h8i9j0k1l2
Revises: e13156338761
Create Date: 2026-11-01 01:55:00

"""
import sqlalchemy as sa
from alembic import op

revision = 'g7h8i9j0k1l2'
down_revision = 'e13156338761'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    result = conn.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='checkpoint_deltas' AND column_name='execution_mode_snapshot')"
    ))
    if not result.scalar():
        conn.execute(sa.text("ALTER TABLE checkpoint_deltas ADD COLUMN execution_mode_snapshot JSONB"))


def downgrade():
    op.drop_column('checkpoint_deltas', 'execution_mode_snapshot')
