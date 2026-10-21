"""reindex tasks and rls key unified — no-op

Revision ID: j0k1l2m3n4o5
Revises: h4i5j6k7l8m9
Create Date: 2026-10-18 10:00:00.000000

ALTER DATABASE CURRENT 是 PostgreSQL 不支持的非标准语法 —— 此 revision 退化为空操作，
保留版本链完整性，但不执行任何 DDL。RLS 设置已在上一个 revision (h4i5j6k7l8m9) 完成。
"""

revision = "j0k1l2m3n4o5"
down_revision = "h4i5j6k7l8m9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
