"""v52_authz_matrix_tables — 权限矩阵动态化: 4 张配置表 + 种子数据.

将矩阵2 (系统动作→角色) / 矩阵4 (资源类型×角色→动作) / 矩阵7 (风险收紧集) /
矩阵8 (密级约束) 从代码常量表化, 作为可动态配置的唯一真源; 代码常量保留为兜底.

- 建表: authz_system_action_roles / authz_resource_role_actions /
        authz_risk_gate_rules / authz_classification_rules
- 种子: 从 roles.py / risk_profile.py 现有常量生成, ON CONFLICT DO NOTHING,
        保证与当前线上行为完全一致; 后续可经 IAM 管理接口增量修改.

幂等: 表已存在 (create_all 建出) 则跳过建表, 种子仍幂等写入.

Revision ID: v52_authz_matrix_tables
Revises: v51_users_mfa_recovery
Create Date: 2026-12-05
"""
from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op
from idempotent import table_exists
from sqlalchemy import text

revision: str = "v52_authz_matrix_tables"
down_revision: str | None = "v51_users_mfa_recovery"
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
    # ── 矩阵2: 系统动作 → 允许角色 ──
    if not table_exists(op.get_bind(), "authz_system_action_roles"):
        op.create_table(
            "authz_system_action_roles",
            sa.Column("action", sa.String(length=64), nullable=False),
            sa.Column("role", sa.String(length=32), nullable=False),
            sa.Column("description", sa.String(length=256), nullable=True),
            _now_col(),
            sa.PrimaryKeyConstraint("action", "role"),
        )

    # ── 矩阵4: 资源类型 × 角色 → 动作 ──
    if not table_exists(op.get_bind(), "authz_resource_role_actions"):
        op.create_table(
            "authz_resource_role_actions",
            sa.Column("resource_type", sa.String(length=32), nullable=False),
            sa.Column("role", sa.String(length=32), nullable=False),
            sa.Column("action", sa.String(length=64), nullable=False),
            _now_col(),
            sa.PrimaryKeyConstraint("resource_type", "role", "action"),
        )

    # ── 矩阵7: 风险等级 → 收紧动作 ──
    if not table_exists(op.get_bind(), "authz_risk_gate_rules"):
        op.create_table(
            "authz_risk_gate_rules",
            sa.Column("risk_level", sa.String(length=16), nullable=False),
            sa.Column("action", sa.String(length=64), nullable=False),
            _now_col(),
            sa.PrimaryKeyConstraint("risk_level", "action"),
        )

    # ── 矩阵8: 密级 → 约束规则 ──
    if not table_exists(op.get_bind(), "authz_classification_rules"):
        op.create_table(
            "authz_classification_rules",
            sa.Column("classification", sa.String(length=32), nullable=False),
            sa.Column("rule_type", sa.String(length=48), nullable=False),
            sa.Column("value", sa.String(length=64), nullable=False),
            _now_col(),
            sa.PrimaryKeyConstraint("classification", "rule_type", "value"),
        )

    # ── 种子数据 (从代码常量生成, 与当前行为一致; ON CONFLICT DO NOTHING) ──
    from agentportcore.engine.domain.value_objects.roles import (
        RESOURCE_ROLE_PERMISSIONS,
        SYSTEM_ACTION_ROLES,
    )
    from agentportcore.engine.infrastructure.authz.risk_profile import (
        _CONFIDENTIAL_WRITE_ACTIONS,
        _ELEVATED_RESTRICTED_ACTIONS,
        _HIGH_RESTRICTED_ACTIONS,
        _RESTRICTED_ALLOWED_ROLES,
    )

    conn = op.get_bind()

    sys_rows = [
        {"action": action, "role": role}
        for action, roles in SYSTEM_ACTION_ROLES.items()
        for role in roles
    ]
    if sys_rows:
        conn.execute(
            text(
                "INSERT INTO authz_system_action_roles (action, role, updated_at) "
                "VALUES (:action, :role, NOW()) ON CONFLICT DO NOTHING"
            ),
            sys_rows,
        )

    res_rows = [
        {"resource_type": rt, "role": role, "action": action}
        for rt, matrix in RESOURCE_ROLE_PERMISSIONS.items()
        for role, actions in matrix.items()
        for action in actions
    ]
    if res_rows:
        conn.execute(
            text(
                "INSERT INTO authz_resource_role_actions (resource_type, role, action, updated_at) "
                "VALUES (:resource_type, :role, :action, NOW()) ON CONFLICT DO NOTHING"
            ),
            res_rows,
        )

    risk_rows = [
        {"risk_level": "elevated", "action": a} for a in _ELEVATED_RESTRICTED_ACTIONS
    ] + [
        {"risk_level": "high", "action": a} for a in _HIGH_RESTRICTED_ACTIONS
    ]
    if risk_rows:
        conn.execute(
            text(
                "INSERT INTO authz_risk_gate_rules (risk_level, action, updated_at) "
                "VALUES (:risk_level, :action, NOW()) ON CONFLICT DO NOTHING"
            ),
            risk_rows,
        )

    cls_rows = [
        {"classification": "restricted", "rule_type": "restricted_allowed_role", "value": r}
        for r in _RESTRICTED_ALLOWED_ROLES
    ] + [
        {"classification": "confidential", "rule_type": "confidential_write_action", "value": a}
        for a in _CONFIDENTIAL_WRITE_ACTIONS
    ]
    if cls_rows:
        conn.execute(
            text(
                "INSERT INTO authz_classification_rules (classification, rule_type, value, updated_at) "
                "VALUES (:classification, :rule_type, :value, NOW()) ON CONFLICT DO NOTHING"
            ),
            cls_rows,
        )


def downgrade() -> None:
    for tbl in (
        "authz_classification_rules",
        "authz_risk_gate_rules",
        "authz_resource_role_actions",
        "authz_system_action_roles",
    ):
        if table_exists(op.get_bind(), tbl):
            op.drop_table(tbl)
