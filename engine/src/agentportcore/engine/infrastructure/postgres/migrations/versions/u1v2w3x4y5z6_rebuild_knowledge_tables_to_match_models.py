"""rebuild knowledge tables to match current SQLAlchemy models

Revision ID: u1v2w3x4y5z6
Revises: t1u2v3w4x5y6
Create Date: 2026-10-28 15:00:00.000000

Root cause:
  knowledge_bases, knowledge_ingest_tasks, knowledge_file_versions were created
  by early migrations (d8e9f0a1b2c3, f1a2b3c4d5e6, e9a1b2c3d4f5) with schemas
  that no longer match the current SQLAlchemy models.  The models evolved to
  use String(64) primary keys, added uid/project_id/... columns, renamed keys
  (task_id -> uid + kb_id), and removed tenant_id from these three tables.

  The t1u2v3w4x5y6 "add missing model tables" migration only created brand-new
  tables and skipped existing ones — so the old three kept their obsolete
  shape.  create_all() also never alters existing tables.

Fix:
  DROP + CREATE the three tables to match models.py exactly.  Safe because
  all three tables are currently empty (0 rows confirmed before this
  migration was authored).

Tables rebuilt:
  - knowledge_bases        (was INTEGER PK + tenant_id + kb_id → now String(64) PK + uid + project_id + full knowledge schema)
  - knowledge_ingest_tasks (was INTEGER PK + task_id + tenant_id → now String(64) PK + kb_id + uid + full ingest schema)
  - knowledge_file_versions (was INTEGER PK + tenant_id → now String(64) PK + uid + snapshot)
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "u1v2w3x4y5z6"
down_revision = "t1u2v3w4x5y6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS knowledge_bases")
    op.execute("DROP TABLE IF EXISTS knowledge_ingest_tasks")
    op.execute("DROP TABLE IF EXISTS knowledge_file_versions")

    op.create_table(
        "knowledge_bases",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("chunk_size", sa.Integer(), nullable=True, server_default="512"),
        sa.Column("chunk_overlap", sa.Integer(), nullable=True, server_default="64"),
        sa.Column("chunking_strategy", sa.String(32), nullable=True, server_default="recursive"),
        sa.Column("embedding_model", sa.String(128), nullable=True, server_default="text-embedding-3-small"),
        sa.Column("embedding_dim", sa.Integer(), nullable=True, server_default="1536"),
        sa.Column("embedding_backends", postgresql.JSONB, nullable=True),
        sa.Column("multi_backend_rrf_k", sa.Integer(), nullable=True, server_default="60"),
        sa.Column("retrieval_strategy", sa.String(32), nullable=True, server_default="hybrid_rerank"),
        sa.Column("reranker_enabled", sa.Boolean(), nullable=True, server_default=sa.text("false")),
        sa.Column("reranker_model", sa.String(128), nullable=True, server_default="bge-reranker-v2-m3"),
        sa.Column("bm25_weight", sa.Float(), nullable=True, server_default="0.4"),
        sa.Column("vector_weight", sa.Float(), nullable=True, server_default="0.6"),
        sa.Column("rrf_k", sa.Integer(), nullable=True, server_default="60"),
        sa.Column("max_chunks", sa.Integer(), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("file_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("extra_metadata", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_knowledge_bases_uid_deleted", "knowledge_bases", ["uid", "is_deleted"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_bases_embedding", "knowledge_bases", ["embedding_model"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_bases_uid", "knowledge_bases", ["uid"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_bases_project_id", "knowledge_bases", ["project_id"], unique=False, if_not_exists=True)

    op.create_table(
        "knowledge_ingest_tasks",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("kb_id", sa.String(64), nullable=False),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("file_path", sa.String(1024), nullable=False),
        sa.Column("file_name", sa.String(512), nullable=True),
        sa.Column("chunking_strategy", sa.String(32), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("file_id", sa.String(64), nullable=True),
        sa.Column("chunks_written", sa.Integer(), nullable=True, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("parent_id", sa.String(64), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lock_owner", sa.String(128), nullable=True),
        sa.Column("lock_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("progress_percent", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_knowledge_ingest_tasks_status_kb", "knowledge_ingest_tasks", ["status", "kb_id"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_ingest_tasks_kb_id", "knowledge_ingest_tasks", ["kb_id"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_ingest_tasks_uid", "knowledge_ingest_tasks", ["uid"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_ingest_tasks_status", "knowledge_ingest_tasks", ["status"], unique=False, if_not_exists=True)

    op.create_table(
        "knowledge_file_versions",
        sa.Column("id", sa.String(64), nullable=False),
        sa.Column("file_id", sa.String(64), nullable=False),
        sa.Column("kb_id", sa.String(64), nullable=False),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column("file_size", sa.Integer(), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(32), nullable=True),
        sa.Column("snapshot", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_knowledge_file_versions_file", "knowledge_file_versions", ["file_id", "version"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_file_versions_kb_id", "knowledge_file_versions", ["kb_id"], unique=False, if_not_exists=True)
    op.create_index("ix_knowledge_file_versions_uid", "knowledge_file_versions", ["uid"], unique=False, if_not_exists=True)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS knowledge_file_versions")
    op.execute("DROP TABLE IF EXISTS knowledge_ingest_tasks")
    op.execute("DROP TABLE IF EXISTS knowledge_bases")
