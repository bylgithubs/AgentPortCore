"""v44_tenant_api_key_rotation — tenants 表新增 api_key_hash_secondary (7.10 双 key 轮换).

阶段三 (7.10): tenant api_key 支持双 key 过渡期: rotate 写入 secondary, promote 提升为 primary.
幂等: 列已存在则跳过, 兼容 create_all 已建表的环境.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "v44_tenant_api_key_rotation"
down_revision: Union[str, None] = "v43_audit_logs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if table_name not in insp.get_table_names():
        return False
    cols = [c["name"] for c in insp.get_columns(table_name)]
    return column_name in cols


def upgrade() -> None:
    if not _column_exists("tenants", "api_key_hash_secondary"):
        with op.batch_alter_table("tenants") as batch:
            batch.add_column(sa.Column("api_key_hash_secondary", sa.String(length=128), nullable=True))
        op.create_index("ix_tenants_api_key_hash_secondary", "tenants", ["api_key_hash_secondary"])


def downgrade() -> None:
    if _column_exists("tenants", "api_key_hash_secondary"):
        with op.batch_alter_table("tenants") as batch:
            batch.drop_column("api_key_hash_secondary")