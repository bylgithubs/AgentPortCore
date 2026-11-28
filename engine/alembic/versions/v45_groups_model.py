"""v45_groups_model — 部门(department)对齐为组(group), 新增 group_members 成员表.

背景: 原 department 无用户→部门映射数据源, 是死代码. 对齐企业级主流 (IdP SCIM Group):
  1. departments 表 → groups (保留 parent_id 嵌套递归, 新增 external_id 承载 IdP 组 ID)
  2. 新建 group_members (group_id, uid) — user↔group 映射, SCIM 同步的成员落库于此
  3. resource_permissions 存量 subject_type='department' → 'group'

幂等: 兼容 create_all 已建表 / 已跑过迁移的环境.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "v45_groups_model"
down_revision: Union[str, None] = "v44_tenant_api_key_rotation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return table_name in insp.get_table_names()


def _index_exists(table_name: str, index_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return any(ix["name"] == index_name for ix in insp.get_indexes(table_name))


def upgrade() -> None:
    # ── 1. departments → groups 重命名 ───────────────────────────
    if _table_exists("departments") and not _table_exists("groups"):
        op.rename_table("departments", "groups")

    if _table_exists("groups"):
        if _index_exists("groups", "ix_departments_tenant_deleted"):
            op.execute("ALTER INDEX ix_departments_tenant_deleted RENAME TO ix_groups_tenant_deleted")
        # 新增 external_id 列 (IdP SCIM 组的外部 ID)
        bind = op.get_bind()
        cols = [c["name"] for c in sa.inspect(bind).get_columns("groups")]
        if "external_id" not in cols:
            op.add_column("groups", sa.Column("external_id", sa.String(256), nullable=True))
            op.create_index("ix_groups_tenant_external", "groups", ["tenant_id", "external_id"])

    # ── 2. 新建 group_members ────────────────────────────────────
    if not _table_exists("group_members"):
        op.create_table(
            "group_members",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("group_id", sa.String(64), nullable=False),
            sa.Column("uid", sa.String(64), nullable=False),
            sa.Column("tenant_id", sa.String(64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.UniqueConstraint("group_id", "uid", name="uq_group_members_group_uid"),
        )
        op.create_index("ix_group_members_group_id", "group_members", ["group_id"])
        op.create_index("ix_group_members_uid", "group_members", ["uid"])
        op.create_index("ix_group_members_uid_tenant", "group_members", ["uid", "tenant_id"])

    # ── 3. 存量授权数据: subject_type department → group ──────────
    if _table_exists("resource_permissions"):
        op.execute(
            "UPDATE resource_permissions SET subject_type = 'group' "
            "WHERE subject_type = 'department'"
        )


def downgrade() -> None:
    if _table_exists("groups") and not _table_exists("departments"):
        op.rename_table("groups", "departments")
    if _table_exists("group_members"):
        op.drop_table("group_members")
    if _table_exists("resource_permissions"):
        op.execute(
            "UPDATE resource_permissions SET subject_type = 'department' "
            "WHERE subject_type = 'group'"
        )