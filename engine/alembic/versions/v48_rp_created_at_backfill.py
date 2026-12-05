"""v48_rp_created_at_backfill — 回填 resource_permissions.created_at 空值.

v41 (kb_owner_backfill) 通过原生 INSERT ... ON CONFLICT 写入部分行时未经过 ORM,
绕过了 created_at 的 Python 端默认值 (utc_now), 导致个别行 created_at 为 NULL,
知识库已授权列表的授权时间因此显示为空. 本迁移将空值回填为 now() 并保持幂等.
后续 grant/revoke 均经 ORM 写入 (default=utc_now), 不会再产生空值.

Revision ID: v48_rp_created_at_backfill
Revises: v47_swarm_schema_rename
Create Date: 2026-12-02
"""
from typing import Sequence, Union

from alembic import op

revision: str = "v48_rp_created_at_backfill"
down_revision: Union[str, None] = "v47_swarm_schema_rename"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "UPDATE resource_permissions SET created_at = now() WHERE created_at IS NULL;"
    )


def downgrade() -> None:
    pass