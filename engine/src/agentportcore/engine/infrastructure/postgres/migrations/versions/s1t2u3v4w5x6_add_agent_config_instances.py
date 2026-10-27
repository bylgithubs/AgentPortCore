"""add agent_config_instances table.

Revision ID: s1t2u3v4w5x6
Revises: r1s2t3u4v5w6
Create Date: 2026-10-27 21:00:00.000000

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "s1t2u3v4w5x6"
down_revision = "r1s2t3u4v5w6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_config_instances",
        sa.Column("id", sa.String(length=64), primary_key=True, nullable=False),
        sa.Column("manifest_slug", sa.String(length=256), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("owner_user_id", sa.String(length=64), nullable=False),
        sa.Column("config_overrides_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("share_scope", sa.String(length=32), nullable=False, server_default="private"),
        sa.Column("share_allowed_users_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("share_allowed_depts_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("is_subagent", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("referenced_subagents", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("version", sa.String(length=32), nullable=False, server_default="1.0.0"),
        sa.Column("icon_url", sa.String(length=512), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("preferred_execution_mode", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_agent_config_manifest", "agent_config_instances", ["manifest_slug"])
    op.create_index("ix_agent_config_tenant_owner", "agent_config_instances", ["tenant_id", "owner_user_id"])


def downgrade() -> None:
    op.drop_index("ix_agent_config_tenant_owner", "agent_config_instances")
    op.drop_index("ix_agent_config_manifest", "agent_config_instances")
    op.drop_table("agent_config_instances")
