"""add instance_id to agent_runs

Revision ID: v2w3x4y5z6a7
Revises: u1v2w3x4y5z6
Create Date: 2026-10-28 10:00:00.000000

AgentRun 记录追溯 AgentConfigInstance。Run 通过实例创建时写入 instance_id，
可回溯到用户级 config_overrides、share_scope、owner 等维度。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "v2w3x4y5z6a7"
down_revision = "u1v2w3x4y5z6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_runs",
        sa.Column("instance_id", sa.String(64), nullable=True, index=True),
    )
    op.create_index(
        "ix_agent_runs_instance_id",
        "agent_runs",
        ["instance_id"],
        unique=False,
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index("ix_agent_runs_instance_id", table_name="agent_runs", if_exists=True)
    op.drop_column("agent_runs", "instance_id")
