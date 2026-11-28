"""v46_resource_classification — 资源密级属性供给: knowledge_bases / projects 新增 classification 列.

背景: P1-a 资源密级/ABAC 属性供给。ABAC 策略 (risk_profile.abac_risk_gate) 依赖
resource.classification (public/internal/confidential/restricted) 驱动数据策略收紧。
此前资源元数据表无此字段, 导致密级属性无法供给、密级相关策略恒为死代码。

幂等: 兼容 create_all 已建列 / 已跑过迁移的环境; 存量行回填默认 internal, 不改变
现有授权行为 (authz_service_abac_mode 默认 off 时零开销)。
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "v46_resource_classification"
down_revision: Union[str, None] = "v45_groups_model"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = ("knowledge_bases", "projects")
_DEFAULT = "internal"


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    cols = [c["name"] for c in sa.inspect(bind).get_columns(table_name)]
    return column_name in cols


def upgrade() -> None:
    for table in _TABLES:
        if _column_exists(table, "classification"):
            continue
        # NOT NULL DEFAULT: PG 加列时存量行自动回填 internal, 无需单独 UPDATE
        op.add_column(
            table,
            sa.Column(
                "classification",
                sa.String(32),
                nullable=False,
                server_default=_DEFAULT,
            ),
        )


def downgrade() -> None:
    for table in _TABLES:
        if _column_exists(table, "classification"):
            op.drop_column(table, "classification")