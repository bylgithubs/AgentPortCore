"""v53_split_classification_matrix — 拆分矩阵8 EAV 表为两张平铺表.

原 authz_classification_rules 采用 (classification, rule_type, value) 的 EAV 结构,
value 列语义随行变化 (角色 / 动作), 是 ABAC 矩阵理解障碍的核心. 本次拆分为两张
语义单一的平铺表, 与矩阵2/4/7 保持统一的 "维度 → 集合" 心智模型:

  - authz_classification_allowed_roles (classification, role)
        某密级及以上允许访问的角色集合 (白名单)
  - authz_classification_denied_actions (classification, action)
        某密级及以上被禁止的动作集合 (黑名单)

热生效机制 (AuthzMatrixStore + Redis Pub/Sub) 不变, 仅表结构与读取方式调整.

升级 (幂等): 建新表 → 从旧表迁移数据 → 删旧表.
降级 (幂等): 重建旧表 → 回迁数据 → 删新表.

Revision ID: v53_split_classification_matrix
Revises: v52_authz_matrix_tables
Create Date: 2026-12-05
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from idempotent import table_exists
from sqlalchemy import text

revision: str = "v53_split_classification_matrix"
down_revision: str | None = "v52_authz_matrix_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _now_col() -> sa.Column:
    return sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("NOW()"),
    )


def upgrade() -> None:
    bind = op.get_bind()

    # ── 矩阵8a: 密级 → 允许访问的角色 ──
    if not table_exists(bind, "authz_classification_allowed_roles"):
        op.create_table(
            "authz_classification_allowed_roles",
            sa.Column("classification", sa.String(length=32), nullable=False),
            sa.Column("role", sa.String(length=32), nullable=False),
            _now_col(),
            sa.PrimaryKeyConstraint("classification", "role"),
        )

    # ── 矩阵8b: 密级 → 禁止的动作 ──
    if not table_exists(bind, "authz_classification_denied_actions"):
        op.create_table(
            "authz_classification_denied_actions",
            sa.Column("classification", sa.String(length=32), nullable=False),
            sa.Column("action", sa.String(length=64), nullable=False),
            _now_col(),
            sa.PrimaryKeyConstraint("classification", "action"),
        )

    # ── 从旧 EAV 表迁移数据 (旧表可能已被 v52 种子写入, 也可能被管理员改动过) ──
    if table_exists(bind, "authz_classification_rules"):
        bind.execute(
            text(
                "INSERT INTO authz_classification_allowed_roles "
                "(classification, role, updated_at) "
                "SELECT classification, value, NOW() FROM authz_classification_rules "
                "WHERE rule_type LIKE '%_allowed_role' "
                "ON CONFLICT DO NOTHING"
            )
        )
        bind.execute(
            text(
                "INSERT INTO authz_classification_denied_actions "
                "(classification, action, updated_at) "
                "SELECT classification, value, NOW() FROM authz_classification_rules "
                "WHERE rule_type NOT LIKE '%_allowed_role' "
                "ON CONFLICT DO NOTHING"
            )
        )
        op.drop_table("authz_classification_rules")


def downgrade() -> None:
    bind = op.get_bind()

    # ── 重建旧 EAV 表 ──
    if not table_exists(bind, "authz_classification_rules"):
        op.create_table(
            "authz_classification_rules",
            sa.Column("classification", sa.String(length=32), nullable=False),
            sa.Column("rule_type", sa.String(length=48), nullable=False),
            sa.Column("value", sa.String(length=64), nullable=False),
            _now_col(),
            sa.PrimaryKeyConstraint("classification", "rule_type", "value"),
        )

    # ── 回迁: 新表 → 旧表 (rule_type 还原为种子时的语义名称) ──
    if table_exists(bind, "authz_classification_allowed_roles"):
        bind.execute(
            text(
                "INSERT INTO authz_classification_rules "
                "(classification, rule_type, value, updated_at) "
                "SELECT classification, 'restricted_allowed_role', role, NOW() "
                "FROM authz_classification_allowed_roles "
                "ON CONFLICT DO NOTHING"
            )
        )
    if table_exists(bind, "authz_classification_denied_actions"):
        bind.execute(
            text(
                "INSERT INTO authz_classification_rules "
                "(classification, rule_type, value, updated_at) "
                "SELECT classification, 'confidential_write_action', action, NOW() "
                "FROM authz_classification_denied_actions "
                "ON CONFLICT DO NOTHING"
            )
        )

    for tbl in (
        "authz_classification_allowed_roles",
        "authz_classification_denied_actions",
    ):
        if table_exists(bind, tbl):
            op.drop_table(tbl)