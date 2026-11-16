"""v37_cognitive_memory — 认知记忆架构数据库迁移.

更新后的 schema：
- conversations: 新增 summary / summary_version / summary_updated_at / is_archived / archived_at
- messages: 新增 embedding / content_tsv
- agent_memory_entries: 新增 agent_slug / scope / name / entity / content_tsv /
  quality_score / valid_from / valid_to / known_at / is_core / core_priority /
  last_accessed_at / is_archived 等字段及索引
- agent_procedural_entries: content / trigger / name / scope / agent_slug / plan_graph /
  content_tsv / quality_score / confidence / success_count / fail_count / access_count /
  last_accessed_at / is_archived
- conversation_summary_nodes（摘要树）: id / conversation_thread_id / parent_id /
  node_type / message_id / level / position / content / embedding / token_count /
  created_at / updated_at
- episodic_memory_entries（情景记忆）: id / uid / agent_slug / scope / title / content /
  scene_tags / context_constraints / outcome / embedding / content_tsv / confidence /
  quality_score / source_run_id / source_thread_id / occurred_at / access_count /
  last_accessed_at / is_archived / created_at / updated_at
- memory_audit_logs（记忆审计）: id / memory_type / memory_id / action / old_value /
  new_value / source / operator_uid / run_id / created_at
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


def _get_columns(table_name: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table_name)}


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
    ame_cols = _get_columns("agent_memory_entries")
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

    # 删除旧列
    for old_col in ("accessed_at",):
        if old_col in ame_cols:
            op.drop_column("agent_memory_entries", old_col)

    # content → value 重命名（规范字段名）
    if "content" in ame_cols and "value" not in ame_cols:
        op.alter_column("agent_memory_entries", "content", new_column_name="value")
    # name 改为 NOT NULL
    if "name" in ame_cols:
        op.alter_column("agent_memory_entries", "name", nullable=False, server_default="")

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

    # ── agent_procedural_entries ──────────────────────────────────────
    ape_cols = _get_columns("agent_procedural_entries")
    old_ape_cols = {"description", "dag_plan", "success_rate", "usage_count", "last_used_at", "accessed_at"}
    new_ape_cols = {
        "agent_slug": sa.Column("agent_slug", sa.String(128), nullable=True),
        "content": sa.Column("content", sa.Text(), nullable=False, server_default=""),
        "trigger": sa.Column("trigger", sa.String(512), nullable=True),
        "name": sa.Column("name", sa.String(256), nullable=True),
        "scope": sa.Column("scope", sa.String(32), nullable=False, server_default="agent"),
        "plan_graph": sa.Column("plan_graph", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        "content_tsv": sa.Column("content_tsv", postgresql.TSVECTOR(), nullable=True),
        "confidence": sa.Column("confidence", sa.Float(), nullable=False, server_default="0.6"),
        "quality_score": sa.Column("quality_score", sa.Float(), nullable=False, server_default="0.5"),
        "success_count": sa.Column("success_count", sa.Integer(), nullable=False, server_default="0"),
        "fail_count": sa.Column("fail_count", sa.Integer(), nullable=False, server_default="0"),
        "access_count": sa.Column("access_count", sa.Integer(), nullable=False, server_default="0"),
        "last_accessed_at": sa.Column("last_accessed_at", sa.DateTime(timezone=True), nullable=True),
        "is_archived": sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    }

    for col_name, col in new_ape_cols.items():
        if col_name not in ape_cols:
            op.add_column("agent_procedural_entries", col)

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
            sa.Column("parent_id", sa.String(64), nullable=True, index=True),
            sa.Column("node_type", sa.String(16), nullable=False, server_default="turn"),
            sa.Column("message_id", sa.Integer(), nullable=True, index=True),
            sa.Column("level", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("summary", sa.Text(), nullable=True),
            sa.Column("embedding", Vector(1024), nullable=True),
            sa.Column("token_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        )
        op.create_index(
            "ix_csn_thread_parent",
            "conversation_summary_nodes",
            ["conversation_thread_id", "parent_id"],
        )
    else:
        # 旧表已存在，做增量迁移
        csn_cols = _get_columns("conversation_summary_nodes")
        if "parent_id" not in csn_cols and "parent_node_id" in csn_cols:
            op.alter_column("conversation_summary_nodes", "parent_node_id", new_column_name="parent_id")
        elif "parent_id" not in csn_cols:
            op.add_column("conversation_summary_nodes", sa.Column("parent_id", sa.String(64), nullable=True))
        new_csn_cols = {
            "node_type": sa.Column("node_type", sa.String(16), nullable=False, server_default="turn"),
            "message_id": sa.Column("message_id", sa.Integer(), nullable=True),
            "level": sa.Column("level", sa.Integer(), nullable=False, server_default="0"),
            "position": sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
            "summary": sa.Column("summary", sa.Text(), nullable=True),
            "embedding": sa.Column("embedding", Vector(1024), nullable=True),
            "token_count": sa.Column("token_count", sa.Integer(), nullable=False, server_default="0"),
        }
        for col_name, col in new_csn_cols.items():
            if col_name not in csn_cols:
                op.add_column("conversation_summary_nodes", col)
        # 用 content 内容填充 summary（如果 content 存在且 summary 为空）
        if "content" in csn_cols and "summary" in _get_columns("conversation_summary_nodes"):
            op.execute("UPDATE conversation_summary_nodes SET summary = content WHERE summary IS NULL")
        # 修正 message_id 类型为 Integer
        if "message_id" in csn_cols:
            op.execute("ALTER TABLE conversation_summary_nodes ALTER COLUMN message_id TYPE INTEGER USING message_id::integer")
        # 删除旧列
        for old_col in ("content", "start_message_seq", "end_message_seq", "version", "metadata"):
            if old_col in csn_cols:
                op.drop_column("conversation_summary_nodes", old_col)

    # ── episodic_memory_entries ───────────────────────────────────────
    if not _table_exists("episodic_memory_entries"):
        op.create_table(
            "episodic_memory_entries",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("uid", sa.String(64), nullable=False, index=True),
            sa.Column("agent_slug", sa.String(128), nullable=True, index=True),
            sa.Column("scope", sa.String(32), nullable=False, server_default="user"),
            sa.Column("title", sa.String(512), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("scene_tags", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("context_constraints", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("outcome", sa.Text(), nullable=True),
            sa.Column("embedding", Vector(1024), nullable=True),
            sa.Column("content_tsv", postgresql.TSVECTOR(), nullable=True),
            sa.Column("confidence", sa.Float(), nullable=False, server_default="0.5"),
            sa.Column("quality_score", sa.Float(), nullable=False, server_default="0.5"),
            sa.Column("source_run_id", sa.String(64), nullable=True, index=True),
            sa.Column("source_thread_id", sa.String(64), nullable=True, index=True),
            sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("access_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_accessed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        )
        op.create_index("ix_eme_uid", "episodic_memory_entries", ["uid"])
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_eme_tsv ON episodic_memory_entries USING GIN (content_tsv)"
        )
    else:
        # 旧表已存在，做增量迁移
        eme_cols = _get_columns("episodic_memory_entries")
        # 新增列
        new_eme_cols = {
            "scope": sa.Column("scope", sa.String(32), nullable=False, server_default="user"),
            "content": sa.Column("content", sa.Text(), nullable=False, server_default=""),
            "scene_tags": sa.Column("scene_tags", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            "context_constraints": sa.Column("context_constraints", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            "confidence": sa.Column("confidence", sa.Float(), nullable=False, server_default="0.5"),
            "quality_score": sa.Column("quality_score", sa.Float(), nullable=False, server_default="0.5"),
            "source_run_id": sa.Column("source_run_id", sa.String(64), nullable=True),
            "source_thread_id": sa.Column("source_thread_id", sa.String(64), nullable=True),
            "occurred_at": sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            "access_count": sa.Column("access_count", sa.Integer(), nullable=False, server_default="0"),
            "last_accessed_at": sa.Column("last_accessed_at", sa.DateTime(timezone=True), nullable=True),
            "is_archived": sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        }
        for col_name, col in new_eme_cols.items():
            if col_name not in eme_cols:
                op.add_column("episodic_memory_entries", col)
        # 迁移旧数据：summary -> content, run_id -> source_run_id, conversation_thread_id -> source_thread_id
        cur_cols = _get_columns("episodic_memory_entries")
        if "summary" in cur_cols and "content" in cur_cols:
            op.execute("UPDATE episodic_memory_entries SET content = summary WHERE content = ''")
        if "run_id" in cur_cols and "source_run_id" in cur_cols:
            op.execute("UPDATE episodic_memory_entries SET source_run_id = run_id WHERE source_run_id IS NULL")
        if "conversation_thread_id" in cur_cols and "source_thread_id" in cur_cols:
            op.execute("UPDATE episodic_memory_entries SET source_thread_id = conversation_thread_id WHERE source_thread_id IS NULL")
        if "happened_at" in cur_cols and "occurred_at" in cur_cols:
            op.execute("UPDATE episodic_memory_entries SET occurred_at = happened_at WHERE occurred_at = now()")
        # 删除旧列
        for old_col in ("conversation_thread_id", "run_id", "summary", "key_insights",
                        "participants", "tags", "extra_metadata", "happened_at"):
            if old_col in cur_cols:
                op.drop_column("episodic_memory_entries", old_col)

    # ── memory_audit_logs ─────────────────────────────────────────────
    if not _table_exists("memory_audit_logs"):
        op.create_table(
            "memory_audit_logs",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("memory_type", sa.String(32), nullable=False),
            sa.Column("memory_id", sa.String(64), nullable=False, server_default=""),
            sa.Column("action", sa.String(32), nullable=False),
            sa.Column("old_value", sa.Text(), nullable=True),
            sa.Column("new_value", sa.Text(), nullable=True),
            sa.Column("source", sa.String(64), nullable=False, server_default="manual"),
            sa.Column("operator_uid", sa.String(64), nullable=True, index=True),
            sa.Column("run_id", sa.String(64), nullable=True, index=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        )
        op.create_index("ix_mal_operator", "memory_audit_logs", ["operator_uid"])
        op.create_index("ix_mal_memory", "memory_audit_logs", ["memory_type", "memory_id"])
    else:
        # 旧表已存在，做增量迁移
        mal_cols = _get_columns("memory_audit_logs")
        new_mal_cols = {
            "memory_type": sa.Column("memory_type", sa.String(32), nullable=False, server_default=""),
            "memory_id": sa.Column("memory_id", sa.String(64), nullable=False, server_default=""),
            "action": sa.Column("action", sa.String(32), nullable=False, server_default="update"),
            "old_value": sa.Column("old_value", sa.Text(), nullable=True),
            "new_value": sa.Column("new_value", sa.Text(), nullable=True),
            "source": sa.Column("source", sa.String(64), nullable=False, server_default="manual"),
            "operator_uid": sa.Column("operator_uid", sa.String(64), nullable=True),
            "run_id": sa.Column("run_id", sa.String(64), nullable=True),
        }
        for col_name, col in new_mal_cols.items():
            if col_name not in mal_cols:
                op.add_column("memory_audit_logs", col)
        # 迁移旧数据
        cur_cols = _get_columns("memory_audit_logs")
        if "operation" in cur_cols and "action" in cur_cols:
            op.execute("UPDATE memory_audit_logs SET action = operation WHERE action = 'update'")
        if "content_snapshot" in cur_cols and "new_value" in cur_cols:
            op.execute("UPDATE memory_audit_logs SET new_value = content_snapshot WHERE new_value IS NULL")
        if "uid" in cur_cols and "operator_uid" in cur_cols:
            op.execute("UPDATE memory_audit_logs SET operator_uid = uid WHERE operator_uid IS NULL")
        # 删除旧列
        for old_col in ("uid", "operation", "content_snapshot", "extra_metadata"):
            if old_col in cur_cols:
                op.drop_column("memory_audit_logs", old_col)


def downgrade() -> None:
    if _table_exists("memory_audit_logs"):
        op.drop_table("memory_audit_logs")
    if _table_exists("episodic_memory_entries"):
        op.drop_table("episodic_memory_entries")
    if _table_exists("conversation_summary_nodes"):
        op.drop_table("conversation_summary_nodes")

    ape_cols = _get_columns("agent_procedural_entries")
    for col in ("agent_slug", "trigger", "name", "scope", "plan_graph", "content_tsv",
                "confidence", "quality_score", "success_count", "fail_count",
                "access_count", "last_accessed_at", "is_archived"):
        if col in ape_cols:
            op.drop_column("agent_procedural_entries", col)
    if "content" in ape_cols:
        op.drop_column("agent_procedural_entries", "content")

    ame_cols = _get_columns("agent_memory_entries")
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