"""v50_conversation_pinned — 会话置顶字段.

为 conversations 表新增 is_pinned / pinned_at, 支持会话置顶功能:
- is_pinned: 置顶标记, 列表排序时置顶优先
- pinned_at: 置顶时间, 同置顶状态下按置顶时间倒序

Revision ID: v50_conversation_pinned
Revises: v49_minio_resource_id_slash
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "v50_conversation_pinned"
down_revision: Union[str, None] = "v49_minio_resource_id_slash"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("is_pinned", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column("conversations", sa.Column("pinned_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_conversations_pinned", "conversations", ["is_pinned", "pinned_at"])


def downgrade() -> None:
    op.drop_index("ix_conversations_pinned", table_name="conversations")
    op.drop_column("conversations", "pinned_at")
    op.drop_column("conversations", "is_pinned")