"""ingest tasks and pg_search (formerly pg_bm25)

Revision ID: f1a2b3c4d5e6
Revises: e9a1b2c3d4f5
Create Date: 2026-10-15 15:00:00.000000

ParadeDB pg18 把 pg_bm25 重构为 pg_search —— 优先 pg_search，回退 pg_bm25，都没有则跳过。
"""

revision = "f1a2b3c4d5e6"
down_revision = "e9a1b2c3d4f5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    conn = op.get_bind()
    for ext_name in ("pg_search", "pg_bm25"):
        try:
            ac_conn = conn.execution_options(isolation_level="AUTOCOMMIT")
            ac_conn.execute(sa.text(f"CREATE EXTENSION IF NOT EXISTS {ext_name}"))
            break
        except Exception:
            pass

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
