"""vector extension for pgvector

Revision ID: c7d8e9f0a1b2
Revises: a1b2c3d4e5f6
Create Date: 2026-10-15 12:05:00.000000

pgvector 在 ParadeDB / 某些云 Postgres 中不可用 —— 静默跳过不阻断迁移。
"""

revision = "c7d8e9f0a1b2"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    try:
        op.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
    except Exception:
        pass


def downgrade() -> None:
    import sqlalchemy as sa
    from alembic import op

    conn = op.get_bind()
    # SOP: conn.execute + sa.text 用于需要 fetch 结果的查询（op.execute 不支持 fetchone）
    row = conn.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_search') AS has_search")
    ).fetchone()
    has_search = bool(row and row[0])
    if has_search:
        return
    op.execute(sa.text("DROP EXTENSION IF EXISTS vector"))
