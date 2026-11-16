"""v37_cognitive_memory — 认知记忆架构数据库迁移.

- conversations: 新增 summary / summary_version / summary_updated_at / is_archived / archived_at
- messages: 新增 embedding / content_tsv
- agent_memory_entries: 新增 agent_slug / scope / name / entity / content_tsv /
  quality_score / valid_from / valid_to / known_at / is_core / core_priority /
  last_accessed_at / is_archived 等字段及索引
- agent_procedural_entries: 重构为 content / trigger / scope / content_tsv /
  quality_score / access_count / accessed_at / last_accessed_at / is_archived
- 新建 conversation_summary_nodes（摘要树）
- 新建 episodic_memory_entries（情景记忆）
- 新建 memory_audit_logs（记忆审计）
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "v37_cognitive_memory"
down_revision: Union[str, None] = "v36_user_app_id"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = [c["name"] for c in insp.get_columns(table_name)]
    return column_name in cols


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return table_name in insp.get_table_names()


def upgrade() -> None:
    # ── conversations ─────────────────────────────────────────────────
    if not _column_exists("conversations", "summary"):
        op.add_column("conversations", sa.Column("summary", sa.Text(), nullable=True))
    if not _column_exists("conversations", "summary_version"):
        op.add_column(
            "conversations",
            sa.Column("summary_version", sa.Integer(), nullable=False, server_default="0"),
        )
    if not _column_exists("conversations", "summary_updated_at"):
        op.add_column("conversations", sa.Column("summary_updated_at", sa.DateTime(timezone=True), nullable=True))
    if not _column_exists("conversations", "is_archived"):
        op.add_column(
            "conversations",
            sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        )
        op.create_index("ix_conversations_is_archived", "conversations", ["is_archived"])
    if not _column_exists("conversations", "archived_at"):
        op.add_column("conversations", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))

    # ── messages ──────────────────────────────────────────────────────
    if not _column_exists("messages", "embedding"):
        op.add_column("messages", sa.Column("embedding", Vector(1024), nullable=True))
    if not _column_exists("messages", "content_tsv"):
        op.add_column("messages", sa.Column("content_tsv", postgresql.TSVECTOR(), nullable=True))
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_messages_tsv ON messages USING GIN (content_tsv)"
        )

    # ── agent_memory_entries ──────────────────────────────────────────
    ame_cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("agent_memory_entries")}
    new_ame_cols = {
        "agent_slug": sa.Column("agent_slug", sa.String(128), nullable=True),
        "scope": sa.Column("scope", sa.String(32), nullable=False, server_default="user"),
        "name": sa.Column("name", sa.String(512), nullable=True),
        "entity": sa.Column("entity", sa.String(256), nullable=True),
        "content_tsv": sa.Column("content_tsv", postgresql.TSVECTOR(), nullable=True),
        "quality_score": sa.Column("quality_score", sa.Float(), nullable=False, server_default="0.5"),
        "valid_from": sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        "valid_to": sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        "known_at": sa.Column("known_at", sa.DateTime(timezone=True), nullable=True),
        "is_core": sa.Column("is_core", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        "core_priority": sa.Column("core_priority", sa.Integer(), nullable=False, server_default="0"),
        "last_accessed_at": sa.Column("last_accessed_at", sa.DateTime(timezone=True), nullable=True),
        "is_archived": sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    }
    for col_name, col in new_ame_cols.items():
        if col_name not in ame_cols:
            op.add_column("agent_memory_entries", col)

    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ame_uid_kind_scope ON agent_memory_entries (uid, kind, scope)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ame_entity ON agent_memory_entries (entity)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ame_tsv ON agent_memory_entries USING GIN (content_tsv)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ame_is_archived ON agent_memory_entries (is_archived)"
    )

    # ── agent_procedural_entries: 重构 ────────────────────────────────
    ape_cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("agent_procedural_entries")}
    old_ape_cols = {"name", "description", "dag_plan", "success_rate", "usage_count", "last_used_at"}
    new_ape_cols = {
        "agent_slug": sa.Column("agent_slug", sa.String(128), nullable=True),
        "content": sa.Column("content", sa.Text(), nullable=False, server_default=""),
        "trigger": sa.Column("trigger", sa.String(512), nullable=True),
        "scope": sa.Column("scope", sa.String(32), nullable=False, server_default="user"),
        "content_tsv": sa.Column("content_tsv", postgresql.TSVECTOR(), nullable=True),
        "quality_score": sa.Column("quality_score", sa.Float(), nullable=False, server_default="0.5"),
        "access_count": sa.Column("access_count", sa.Integer(), nullable=False, server_default="0"),
        "accessed_at": sa.Column("accessed_at", sa.DateTime(timezone=True), nullable=True),
        "last_accessed_at": sa.Column("last_accessed_at", sa.DateTime(timezone=True), nullable=True),
        "is_archived": sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    }

    if "content" not in ape_cols:
        op.add_column("agent_procedural_entries", new_ape_cols["content"])
    for col_name in ("agent_slug", "trigger", "scope", "content_tsv", "quality_score",
                     "access_count", "accessed_at", "last_accessed_at", "is_archived"):
        if col_name not in ape_cols:
            op.add_column("agent_procedural_entries", new_ape_cols[col_name])

    for old_col in old_ape_cols:
        if old_col in ape_cols:
            op.drop_column("agent_procedural_entries", old_col)

    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ape_uid_scope ON agent_procedural_entries (uid, scope)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ape_tsv ON agent_procedural_entries USING GIN (content_tsv)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_ape_is_archived ON agent_procedural_entries (is_archived)"
    )

    # ── conversation_summary_nodes ────────────────────────────────────
    if not _table_exists("conversation_summary_nodes"):
        op.create_table(
            "conversation_summary_nodes",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("conversation_thread_id", sa.String(64), nullable=False, index=True),
            sa.Column("parent_node_id", sa.String(64), nullable=True, index=True),
            sa.Column("summary", sa.Text(), nullable=False),
            sa.Column("start_message_seq", sa.Integer(), nullable=False),
            sa.Column("end_message_seq", sa.Integer(), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        )
        op.create_index(
            "ix_csn_thread_parent",
            "conversation_summary_nodes",
            ["conversation_thread_id", "parent_node_id"],
        )

    # ── episodic_memory_entries ───────────────────────────────────────
    if not _table_exists("episodic_memory_entries"):
        op.create_table(
            "episodic_memory_entries",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("conversation_thread_id", sa.String(64), nullable=False, index=True),
            sa.Column("uid", sa.String(64), nullable=False, index=True),
            sa.Column("agent_slug", sa.String(128), nullable=True, index=True),
            sa.Column("run_id", sa.String(64), nullable=True, index=True),
            sa.Column("title", sa.String(512), nullable=False),
            sa.Column("summary", sa.Text(), nullable=False),
            sa.Column("key_insights", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("participants", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("outcome", sa.String(64), nullable=True),
            sa.Column("embedding", Vector(1024), nullable=True),
            sa.Column("content_tsv", postgresql.TSVECTOR(), nullable=True),
            sa.Column("tags", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("extra_metadata", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("happened_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        )
        op.create_index("ix_eme_uid_thread", "episodic_memory_entries", ["uid", "conversation_thread_id"])
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_eme_tsv ON episodic_memory_entries USING GIN (content_tsv)"
        )

    # ── memory_audit_logs ─────────────────────────────────────────────
    if not _table_exists("memory_audit_logs"):
        op.create_table(
            "memory_audit_logs",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("uid", sa.String(64), nullable=True, index=True),
            sa.Column("operation", sa.String(32), nullable=False),
            sa.Column("memory_type", sa.String(32), nullable=False),
            sa.Column("memory_id", sa.String(64), nullable=True, index=True),
            sa.Column("content_snapshot", sa.Text(), nullable=True),
            sa.Column("extra_metadata", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        )
        op.create_index("ix_mal_uid_op", "memory_audit_logs", ["uid", "operation"])


def downgrade() -> None:
    if _table_exists("memory_audit_logs"):
        op.drop_table("memory_audit_logs")
    if _table_exists("episodic_memory_entries"):
        op.drop_table("episodic_memory_entries")
    if _table_exists("conversation_summary_nodes"):
        op.drop_table("conversation_summary_nodes")

    ape_cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("agent_procedural_entries")}
    for col in ("agent_slug", "trigger", "scope", "content_tsv", "quality_score",
                "access_count", "accessed_at", "last_accessed_at", "is_archived"):
        if col in ape_cols:
            op.drop_column("agent_procedural_entries", col)
    if "content" in ape_cols:
        op.drop_column("agent_procedural_entries", "content")

    ame_cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("agent_memory_entries")}
    for col in ("agent_slug", "scope", "name", "entity", "content_tsv", "quality_score",
                "valid_from", "valid_to", "known_at", "is_core", "core_priority",
                "last_accessed_at", "is_archived"):
        if col in ame_cols:
            op.drop_column("agent_memory_entries", col)

    if _column_exists("messages", "content_tsv"):
        op.drop_column("messages", "content_tsv")
    if _column_exists("messages", "embedding"):
        op.drop_column("messages", "embedding")

    if _column_exists("conversations", "archived_at"):
        op.drop_column("conversations", "archived_at")
    if _column_exists("conversations", "is_archived"):
        op.drop_index("ix_conversations_is_archived", table_name="conversations")
        op.drop_column("conversations", "is_archived")
    if _column_exists("conversations", "summary_updated_at"):
        op.drop_column("conversations", "summary_updated_at")
    if _column_exists("conversations", "summary_version"):
        op.drop_column("conversations", "summary_version")
    if _column_exists("conversations", "summary"):
        op.drop_column("conversations", "summary")