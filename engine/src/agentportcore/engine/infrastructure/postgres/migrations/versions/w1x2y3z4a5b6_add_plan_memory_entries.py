"""add plan_memory_entries table.

Revision ID: w1x2y3z4a5b6
Revises: v2w3x4y5z6a7
Create Date: 2026-10-30 17:45:00.000000

"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "w1x2y3z4a5b6"
down_revision = "v2w3x4y5z6a7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plan_memory_entries",
        sa.Column("id", sa.String(length=64), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("user_query", sa.Text(), nullable=False),
        sa.Column("query_embedding", Vector(384), nullable=True),
        sa.Column("dag_plan_json", sa.Text(), nullable=False),
        sa.Column("complexity_level", sa.String(length=16), nullable=False, server_default="L2"),
        sa.Column("plan_type", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("primary_agent", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("sub_agents", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("success", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("total_latency_ms", sa.Float(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("wave_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("node_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "ix_plan_memory_tenant_created",
        "plan_memory_entries",
        ["tenant_id", "created_at"],
    )

    try:
        op.create_index(
            "ix_plan_memory_embedding_cosine",
            "plan_memory_entries",
            ["query_embedding"],
            postgresql_using="ivfflat",
            postgresql_ops={"query_embedding": "vector_cosine_ops"},
            postgresql_with={"lists": 100},
            if_not_exists=True,
        )
    except Exception:
        pass


def downgrade() -> None:
    try:
        op.drop_index("ix_plan_memory_embedding_cosine", if_exists=True)
    except Exception:
        pass
    op.drop_index("ix_plan_memory_tenant_created", table_name="plan_memory_entries")
    op.drop_table("plan_memory_entries")
