"""v35_user_phone — users 表新增 phone 字段支持手机号登录/注册.

- 为 users 表添加 phone 列 (String(32), nullable=True, index=True)
- 添加 (tenant_id, phone) 唯一约束
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "v35_user_phone"
down_revision: Union[str, None] = "v34_unified_resource_permissions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = [c["name"] for c in insp.get_columns(table_name)]
    return column_name in cols


def _constraint_exists(table_name: str, constraint_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    constraints = insp.get_unique_constraints(table_name)
    return any(c["name"] == constraint_name for c in constraints)


def upgrade() -> None:
    if not _column_exists("users", "phone"):
        op.add_column(
            "users",
            sa.Column("phone", sa.String(32), nullable=True, index=True),
        )
    if not _constraint_exists("users", "uq_users_tenant_phone"):
        op.create_unique_constraint(
            "uq_users_tenant_phone", "users", ["tenant_id", "phone"]
        )


def downgrade() -> None:
    if _constraint_exists("users", "uq_users_tenant_phone"):
        op.drop_constraint("uq_users_tenant_phone", "users", type_="unique")
    if _column_exists("users", "phone"):
        op.drop_column("users", "phone")