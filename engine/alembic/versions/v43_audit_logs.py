"""v43_audit_logs — 权限审计落库表 (7.9).

阶段三 (7.9): 分层归因审计表, 字段 event_type/tenant_id/uid/resource_type/resource_id/
action/result/layer(rbac|rebac|abac|infra)/metadata_json(JSONB)/ip.

幂等: 表已存在则跳过, 兼容 create_all 已建表的环境.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "v43_audit_logs"
down_revision: Union[str, None] = "v42_users_auth_fields"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return table_name in insp.get_table_names()


def upgrade() -> None:
    if _table_exists("audit_logs"):
        return
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False, server_default=sa.text("'global'")),
        sa.Column("uid", sa.String(length=64), nullable=True),
        sa.Column("resource_type", sa.String(length=64), nullable=True),
        sa.Column("resource_id", sa.String(length=256), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=True),
        sa.Column("result", sa.String(length=16), nullable=True),
        sa.Column("layer", sa.String(length=16), nullable=True),
        sa.Column("metadata_json", JSONB(), nullable=True),
        sa.Column("ip", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_audit_logs_event_type", "audit_logs", ["event_type"])
    op.create_index("ix_audit_logs_tenant_id", "audit_logs", ["tenant_id"])
    op.create_index("ix_audit_logs_uid", "audit_logs", ["uid"])
    op.create_index("ix_audit_logs_resource_type", "audit_logs", ["resource_type"])
    op.create_index("ix_audit_logs_resource_id", "audit_logs", ["resource_id"])
    op.create_index("ix_audit_logs_layer", "audit_logs", ["layer"])
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"])
    op.create_index("ix_audit_logs_tenant_event", "audit_logs", ["tenant_id", "event_type"])


def downgrade() -> None:
    if _table_exists("audit_logs"):
        op.drop_table("audit_logs")