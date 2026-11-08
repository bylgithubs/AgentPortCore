"""v36_user_app_id — users 表新增 app_id 字段实现产品端账号隔离.

- 为 users 表添加 app_id 列 (String(64), nullable=True, index=True)
- app_id 取值: console / product-a / product-b / ...
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "v36_user_app_id"
down_revision: Union[str, None] = "v35_user_phone"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = [c["name"] for c in insp.get_columns(table_name)]
    return column_name in cols


def upgrade() -> None:
    if not _column_exists("users", "app_id"):
        op.add_column(
            "users",
            sa.Column("app_id", sa.String(64), nullable=True, index=True),
        )


def downgrade() -> None:
    if _column_exists("users", "app_id"):
        op.drop_column("users", "app_id")