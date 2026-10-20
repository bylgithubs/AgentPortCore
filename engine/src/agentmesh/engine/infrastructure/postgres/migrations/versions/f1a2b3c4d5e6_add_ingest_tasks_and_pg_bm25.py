"""ingest tasks and pg_bm25

Revision ID: f1a2b3c4d5e6
Revises: e9a1b2c3d4f5
Create Date: 2026-10-15 15:00:00.000000

"""

revision = "f1a2b3c4d5e6"
down_revision = "e9a1b2c3d4f5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    conn = op.get_bind()
    try:
        conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pg_bm25"))
        conn.commit()
    except Exception:
        conn.rollback()

    op.create_table(
        "knowledge_ingest_tasks",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("task_id", sa.String(64), unique=True, index=True, nullable=False),
        sa.Column("tenant_id", sa.String(64), index=True, nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("progress", sa.Float, server_default=sa.text("0.0")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
    )


def downgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    op.drop_table("knowledge_ingest_tasks")
    conn = op.get_bind()
    conn.execute(sa.text("DROP EXTENSION IF EXISTS pg_bm25"))
    conn.commit()
