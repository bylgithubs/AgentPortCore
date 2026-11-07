"""v32_plan_memory_plan_json — plan_memory_v20 增加 plan_json 列以支持计划复用.

为 plan_memory_v20 表添加 plan_json JSONB 列, 存储计划骨架, 使相似计划检索
能够直接复用历史计划结构, 而非仅提供元数据.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy.sql import text

revision: str = "v32_plan_memory_plan_json"
down_revision: Union[str, None] = "b8c9d0e1f2a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("""
        ALTER TABLE plan_memory_v20 ADD COLUMN IF NOT EXISTS plan_json JSONB
    """))
    conn.execute(text("DROP VIEW IF EXISTS plan_memory_v20_decrypted CASCADE"))
    conn.execute(text("""
        CREATE VIEW plan_memory_v20_decrypted AS
        SELECT id, tenant_id, user_input, embedding, plan_tsv, complexity,
               success_rate, feedback_count, plan_json, created_at, updated_at
        FROM plan_memory_v20
    """))


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("DROP VIEW IF EXISTS plan_memory_v20_decrypted CASCADE"))
    conn.execute(text("""
        CREATE VIEW plan_memory_v20_decrypted AS
        SELECT id, tenant_id, user_input, embedding, plan_tsv, complexity,
               success_rate, feedback_count, created_at, updated_at
        FROM plan_memory_v20
    """))
    conn.execute(text("""
        ALTER TABLE plan_memory_v20 DROP COLUMN IF EXISTS plan_json
    """))