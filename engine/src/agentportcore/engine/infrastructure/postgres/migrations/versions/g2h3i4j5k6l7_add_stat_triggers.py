"""stat triggers

Revision ID: g2h3i4j5k6l7
Revises: f1a2b3c4d5e6
Create Date: 2026-10-15 16:00:00.000000

"""

revision = "g2h3i4j5k6l7"
down_revision = "f1a2b3c4d5e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    op.create_table(
        "agent_stats",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("agent_slug", sa.String(128), unique=True, index=True, nullable=False),
        sa.Column("total_runs", sa.Integer, nullable=False, server_default="0"),
        sa.Column("success_runs", sa.Integer, nullable=False, server_default="0"),
        sa.Column("avg_duration_ms", sa.Float, nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade() -> None:
    from alembic import op

    op.drop_table("agent_stats")
