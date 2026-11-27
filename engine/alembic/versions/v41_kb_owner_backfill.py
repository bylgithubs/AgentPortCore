"""v41_kb_owner_backfill — 回填知识库 owner 关系到 resource_permissions.

阶段一 (7.14): 移除 permission_adapter 中回查 KnowledgeBase.uid 的 owner 兜底分支后,
历史 KB 必须在 resource_permissions 中存在 owner tuple 才能被创建者访问.
本迁移把 knowledge_bases.uid 回填为 (resource_type='kb', role='owner') 关系,
与 create_kb 新建时自动 grant owner 的新行为对齐.

幂等: ON CONFLICT (resource_type, resource_id, subject_type, subject_id) DO NOTHING.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "v41_kb_owner_backfill"
down_revision: Union[str, None] = "v40_plans_tables"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    return table_name in insp.get_table_names()


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = [c["name"] for c in insp.get_columns(table_name)]
    return column_name in cols


def _new_id() -> str:
    import uuid

    return uuid.uuid4().hex


def upgrade() -> None:
    if not _table_exists("resource_permissions") or not _table_exists("knowledge_bases"):
        return
    if not _column_exists("knowledge_bases", "uid"):
        return

    bind = op.get_bind()
    tid_col = "tenant_id" if _column_exists("knowledge_bases", "tenant_id") else "'global'"
    rows = bind.execute(
        sa.text(
            f"SELECT id, uid, {tid_col} AS tid FROM knowledge_bases "
            "WHERE uid IS NOT NULL AND uid <> '' AND NOT is_deleted"
        )
    ).fetchall()

    for kb_id, uid, tid in rows:
        bind.execute(
            sa.text(
                "INSERT INTO resource_permissions "
                "(id, resource_type, resource_id, subject_type, subject_id, role, tenant_id) "
                "VALUES (:id, 'kb', :kb_id, 'user', :uid, 'owner', :tid) "
                "ON CONFLICT (resource_type, resource_id, subject_type, subject_id) DO NOTHING"
            ),
            {
                "id": _new_id(),
                "kb_id": str(kb_id),
                "uid": str(uid),
                "tid": str(tid or "global"),
            },
        )


def downgrade() -> None:
    # 保守不删除: 无法区分回填生成的 owner tuple 与显式授权的 owner tuple,
    # 误删会破坏既有授权; 回填数据为纯增量, 留待人工按需清理.
    return None