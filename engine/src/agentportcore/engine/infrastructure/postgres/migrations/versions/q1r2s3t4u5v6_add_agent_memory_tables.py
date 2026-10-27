"""add agent_memory_entries + agent_procedural_entries

Revision ID: q1r2s3t4u5v6
Revises: merge_heads_001
Create Date: 2026-10-22 00:00:00.000000

为 Agent Memory 持久化层新增两张表。
pgvector 存在时用 VECTOR(384)，否则回退 FLOAT ARRAY。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "q1r2s3t4u5v6"
down_revision = "merge_heads_001"
branch_labels = None
depends_on = None


def _vector_col(conn, dim: int) -> sa.Column:
    row = conn.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')")
    ).scalar()
    if row:
        try:
            from pgvector.sqlalchemy import Vector
            return sa.Column("embedding", Vector(dim), nullable=True)
        except ImportError:
            pass
    return sa.Column("embedding", postgresql.ARRAY(sa.Float()), nullable=True)


def upgrade() -> None:
    conn = op.get_bind()
    vec_col = _vector_col(conn, 384)

    op.create_table(
        "agent_memory_entries",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("uid", sa.String(64), nullable=False, index=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source", sa.String(128), nullable=False, server_default="auto_distilled"),
        sa.Column("kind", sa.String(32), nullable=False, server_default="semantic"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default=sa.text("0.5")),
        sa.Column("tags", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("extra_metadata", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        vec_col.copy(),
        sa.Column("access_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("accessed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index(
        "ix_agent_memory_uid_kind", "agent_memory_entries", ["uid", "kind"], unique=False
    )

    op.create_table(
        "agent_procedural_entries",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("uid", sa.String(64), nullable=False, index=True),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("dag_plan", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("success_rate", sa.Float(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("usage_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("quality_score", sa.Float(), nullable=False, server_default=sa.text("0.5")),
        vec_col.copy(),
        sa.Column("extra_metadata", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index(
        "ix_agent_procedural_uid", "agent_procedural_entries", ["uid"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_agent_procedural_uid", table_name="agent_procedural_entries")
    op.drop_table("agent_procedural_entries")
    op.drop_index("ix_agent_memory_uid_kind", table_name="agent_memory_entries")
    op.drop_table("agent_memory_entries")
