"""add embedding_backends to knowledge_bases for multi-vector hybrid retrieval

Revision ID: r1s2t3u4v5w6
Revises: q1r2s3t4u5v6
Create Date: 2026-10-22 00:00:00.000000

支持同一 KB 注册多个 embedding backend：
- 每个 backend 含 model / dim / weight
- dense_retrieve 并行召回后 RRF 融合

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "r1s2t3u4v5w6"
down_revision = "q1r2s3t4u5v6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "knowledge_bases",
        sa.Column(
            "embedding_backends",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="Optional list of additional embedding backends: [{model, dim, weight}]",
        ),
    )
    op.add_column(
        "knowledge_bases",
        sa.Column(
            "multi_backend_rrf_k",
            sa.Integer(),
            nullable=True,
            server_default="60",
            comment="RRF k for fusing multi-backend dense results",
        ),
    )


def downgrade() -> None:
    op.drop_column("knowledge_bases", "multi_backend_rrf_k")
    op.drop_column("knowledge_bases", "embedding_backends")
