"""initial tables

Revision ID: 0001
Revises:
Create Date: 2026-07-23 00:00:00

"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = "langgraph_pg"


def upgrade() -> None:
    op.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")

    op.create_table(
        "agent_runs",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("conversation_thread_id", sa.String(length=64), nullable=False, index=True),
        sa.Column("uid", sa.String(length=64), nullable=False, index=True),
        sa.Column("agent_slug", sa.String(length=64), nullable=False, index=True),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, default="queued", index=True),
        sa.Column("run_type", sa.String(length=32), nullable=False, default="chat"),
        sa.Column("created_by_run_id", sa.String(length=64), nullable=True),
        sa.Column("parent_thread_id", sa.String(length=64), nullable=True),
        sa.Column("owner_worker_id", sa.String(length=128), nullable=True, index=True),
        sa.Column("lease_expires_at", sa.DateTime(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, default=False),
        sa.Column("checkpoint_thread_id", sa.String(length=64), nullable=True),
        sa.Column("input_payload", JSONB(), nullable=False, default=dict),
        sa.Column("owner_info", JSONB(), nullable=False, default=dict),
        sa.Column("execution_history", JSONB(), nullable=False, default=list),
        sa.Column("execution_tree", JSONB(), nullable=False, default=dict),
        sa.Column("manifest", JSONB(), nullable=False, default=dict),
        sa.Column("manifest_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, default=0),
        sa.Column("max_retries", sa.Integer(), nullable=False, default=2),
        sa.Column("token_usage", JSONB(), nullable=False, default=dict),
        sa.Column("error_type", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        schema=SCHEMA,
    )

    op.create_table(
        "run_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(length=64), nullable=False, index=True),
        sa.Column("event_seq", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False, index=True),
        sa.Column("payload", JSONB(), nullable=False, default=dict),
        sa.Column("thread_id", sa.String(length=64), nullable=True, index=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("run_id", "event_seq", name="uq_run_events_seq"),
        schema=SCHEMA,
    )

    op.create_table(
        "agent_manifests",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("agent_slug", sa.String(length=64), nullable=False, unique=True),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("capabilities", JSONB(), nullable=False, default=list),
        sa.Column("system_prompt", sa.Text(), nullable=True),
        sa.Column("tools", JSONB(), nullable=False, default=list),
        sa.Column("memory_scope", sa.String(length=32), nullable=False, default="thread"),
        sa.Column("risk_level", sa.String(length=16), nullable=False, default="low"),
        sa.Column("version", sa.String(length=32), nullable=False, default="1.0.0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, default=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("agent_manifests", schema=SCHEMA)
    op.drop_table("run_events", schema=SCHEMA)
    op.drop_table("agent_runs", schema=SCHEMA)
